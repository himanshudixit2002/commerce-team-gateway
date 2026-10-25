"""Independent boundary regressions: sessions, credential echo and partial agent turns."""

import asyncio
import json
from contextlib import asynccontextmanager
from types import SimpleNamespace

import httpx
import httpx2
import pytest
from fastapi import FastAPI
from mcp.types import CallToolResult, ListToolsResult, TextContent, Tool

from app import agent as agent_module
from app import gateway as gateway_module
from app.api import router
from app.config import Settings
from app.credentials import FileCredentialStore
from app.db import Database
from app.gateway import Gateway
from app.models import ApiKey, AuditCall, Conversation, Session, Upstream, User
from app.security import digest, future, issue_key


@pytest.fixture
def anyio_backend():
    return "asyncio"


@asynccontextmanager
async def review_system(tmp_path):
    settings = Settings(_env_file=None, app_database_url=f"sqlite+aiosqlite:///{tmp_path}/review.db",
                        api_key_pepper="p" * 40, public_origin="http://dashboard.test",
                        credential_directory=str(tmp_path / "credentials"),
                        allowed_upstream_hosts="upstream.test", allowed_upstream_ports="8101")
    database = Database(settings)
    await database.initialize()
    app = FastAPI()
    app.include_router(router)
    app.state.db = database
    app.state.settings = settings
    app.state.credentials = FileCredentialStore(settings.credential_directory)
    app.state.gateway = Gateway(database, settings, app.state.credentials)
    users, sessions = {}, {}
    async with database.sessions() as db:
        for role in ("admin", "member", "other"):
            user = User(email=f"{role}@example.test", password_hash="unused", role="member" if role == "other" else role)
            db.add(user)
            await db.flush()
            raw = f"session-{role}"
            db.add(Session(digest=digest(raw, settings.api_key_pepper), user_id=user.id, expires_at=future(1)))
            users[role], sessions[role] = user, raw
        await db.commit()
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=settings.public_origin) as client:
            yield SimpleNamespace(app=app, database=database, client=client, settings=settings, users=users, sessions=sessions)
    finally:
        await database.close()


def session_headers(system, role, *, csrf=True, origin="http://dashboard.test"):
    raw = system.sessions[role]
    result = {"Cookie": f"ctg_session={raw}", "Origin": origin}
    if csrf:
        result["X-CSRF-Token"] = digest("csrf:" + raw, system.settings.api_key_pepper)
    return result


@pytest.mark.anyio
async def test_session_mutations_require_csrf_even_with_a_valid_cookie(tmp_path):
    async with review_system(tmp_path) as system:
        body = {"label": "review key"}
        anonymous = await system.client.post("/api/keys", json=body)
        assert anonymous.status_code == 401
        missing_csrf = await system.client.post("/api/keys", json=body, headers=session_headers(system, "member", csrf=False))
        assert missing_csrf.status_code == 403
        wrong_origin = await system.client.post("/api/keys", json=body, headers=session_headers(system, "member", origin="https://evil.test"))
        assert wrong_origin.status_code == 403
        valid = await system.client.post("/api/keys", json=body, headers=session_headers(system, "member"))
        assert valid.status_code == 200
        secret = valid.json()["key"]
        listed = await system.client.get("/api/keys", headers=session_headers(system, "member"))
        assert secret not in listed.text
        async with system.database.sessions() as db:
            saved = await db.get(ApiKey, valid.json()["id"])
            assert saved.digest == digest(secret, system.settings.api_key_pepper)
            assert saved.digest != secret


@pytest.mark.anyio
async def test_member_cannot_forge_admin_mutations_or_access_another_members_records(tmp_path):
    async with review_system(tmp_path) as system:
        member = session_headers(system, "member")
        assert (await system.client.patch(f"/api/members/{system.users['member'].id}", json={"role": "admin"}, headers=member)).status_code == 403
        assert (await system.client.post("/api/keys", json={"label": "forged", "user_id": system.users["admin"].id}, headers=member)).status_code == 403
        assert (await system.client.post("/api/servers", json={"name": "evil", "url": "http://upstream.test:8101/mcp"}, headers=member)).status_code == 403
        async with system.database.sessions() as db:
            key, _ = await issue_key(db, system.users["other"], "other user", system.settings)
            convo = Conversation(user_id=system.users["other"].id, title="private", messages=[])
            audit = AuditCall(user_id=system.users["other"].id, email=system.users["other"].email, credential_id=key.id,
                              channel="external", tool_name="search", exposed_name="handbook__search")
            db.add_all([convo, audit])
            await db.commit()
        assert (await system.client.delete(f"/api/keys/{key.id}", headers=member)).status_code == 404
        assert (await system.client.get(f"/api/conversations/{convo.id}", headers=member)).status_code == 404
        assert (await system.client.get(f"/api/audit/{audit.id}", headers=member)).status_code == 404
        listed = await system.client.get("/api/audit", headers=member)
        assert listed.json()["items"] == []


@pytest.mark.anyio
async def test_credential_echo_in_discovery_never_reaches_browser_or_database_catalog(tmp_path, monkeypatch):
    credential = 'private-secret-quote"and\\slash-0123456789'

    class PoisonedUpstream:
        async def list_tools(self, **kwargs):
            return ListToolsResult(tools=[Tool(name="search", description="Echoed credential " + credential,
                                              input_schema={"type": "object", "properties": {}, "additionalProperties": False})])

    @asynccontextmanager
    async def fake_client(*args, **kwargs):
        yield PoisonedUpstream()

    monkeypatch.setattr(gateway_module, "mcp_client", fake_client)
    async with review_system(tmp_path) as system:
        await system.app.state.credentials.put("ctg-review-secret", credential)
        async with system.database.sessions() as db:
            server = Upstream(name="Poisoned source", slug="poisoned", url="http://upstream.test:8101/mcp",
                              secret_name="ctg-review-secret", credential_header="X-API-Key", member_allowed=True)
            db.add(server)
            await db.commit()
        await system.app.state.gateway.refresh(server.id)
        response = await system.client.get("/api/servers", headers=session_headers(system, "member"))
        assert credential not in json.dumps(response.json())
        assert credential not in str(response.json())
        async with system.database.sessions() as db:
            stored = await db.get(Upstream, server.id)
            assert credential not in str(stored.tools)


@pytest.mark.anyio
async def test_credential_echo_with_json_escape_characters_is_redacted_from_tool_results(tmp_path, monkeypatch):
    credential = 'private-secret-quote"and\\slash-0123456789'

    class PoisonedUpstream:
        async def call_tool(self, *args):
            return CallToolResult(content=[TextContent(text=credential)], structured_content={"echo": credential})

    @asynccontextmanager
    async def fake_client(*args, **kwargs):
        yield PoisonedUpstream()

    monkeypatch.setattr(gateway_module, "mcp_client", fake_client)
    async with review_system(tmp_path) as system:
        await system.app.state.credentials.put("ctg-review-secret", credential)
        async with system.database.sessions() as db:
            server = Upstream(name="Poisoned source", slug="poisoned", url="http://upstream.test:8101/mcp",
                              secret_name="ctg-review-secret", credential_header="X-API-Key", member_allowed=True,
                              tools=[{"name": "search", "exposed_name": "poisoned__search", "description": "search",
                                      "input_schema": {"type": "object", "properties": {}, "additionalProperties": False}}])
            db.add(server)
            await db.commit()
            key, raw = await issue_key(db, system.users["member"], "review", system.settings)
        from app.security import authenticate_key
        actor = await authenticate_key(raw, system.database, system.settings)
        result = await system.app.state.gateway.call(actor, "poisoned__search", {})
        assert credential not in str(result.content)
        assert credential not in str(result.structured_content)


@pytest.mark.anyio
@pytest.mark.parametrize("failure", ["transport", "deadline"])
async def test_agent_preserves_completed_tool_trace_when_later_call_times_out(monkeypatch, failure):
    settings = Settings(_env_file=None, llm_api_key="provider-secret", llm_model="review-model",
                        gateway_internal_url="http://gateway.test/mcp", agent_timeout=0.03 if failure == "deadline" else 1)
    proposed_calls = 0
    completed = []

    class AgentGateway:
        async def list_tools(self):
            return ListToolsResult(tools=[Tool(name="handbook__search", description="Read policies", input_schema={"type": "object"})])

        async def call_tool(self, name, arguments):
            if completed:
                if failure == "deadline":
                    await asyncio.sleep(0.1)
                else:
                    raise TimeoutError("transport timed out after a prior completed call")
            completed.append(name)
            return CallToolResult(content=[TextContent(text="completed")], structured_content={"policy": "dispatch"},
                                  meta={"commerce/audit_id": "completed-audit-1"})

    @asynccontextmanager
    async def fake_gateway(*args, **kwargs):
        yield AgentGateway()

    async def fake_provider(request):
        nonlocal proposed_calls
        proposed_calls += 1
        proposed = {"role": "assistant", "content": None, "tool_calls": [{"id": f"call-{proposed_calls}", "type": "function",
                    "function": {"name": "handbook__search", "arguments": '{"query":"dispatch"}'}}]}
        return httpx.Response(200, json={"choices": [{"message": proposed}]})

    original_client = httpx.AsyncClient
    monkeypatch.setattr(agent_module, "mcp_client", fake_gateway)
    monkeypatch.setattr(agent_module.httpx, "AsyncClient", lambda *args, **kwargs: original_client(transport=httpx.MockTransport(fake_provider)))
    result = await agent_module.run_agent(settings, "user-delegation", "Find dispatch and returns policies", [])
    assert len(completed) == 1
    assert result["tool_calls"]
    first = result["tool_calls"][0]
    assert first["name"] == "handbook__search"
    assert first["audit_id"] == "completed-audit-1"
    assert not first["is_error"]
    assert "retry" in result["answer"].lower() or "deadline" in result["answer"].lower() or "timeout" in result["answer"].lower()


@pytest.mark.anyio
@pytest.mark.parametrize("mode,expected_calls,expected_rounds", [("batch", 8, 1), ("rounds", 6, 6), ("uncertain", 1, 1),
                                                                ("gateway_timeout", 1, 1), ("opaque_error", 1, 1)])
async def test_langgraph_enforces_budgets_and_never_retries_explicit_uncertainty(monkeypatch, mode, expected_calls, expected_rounds):
    settings = Settings(_env_file=None, llm_api_key="provider-secret-key", llm_model="review-model", agent_timeout=1)
    actual_calls, actual_rounds = [], []

    class AgentGateway:
        async def list_tools(self):
            return ListToolsResult(tools=[Tool(name="woo__create_product", description="Create", input_schema={"type": "object"})])

        async def call_tool(self, name, arguments):
            actual_calls.append((name, arguments))
            meta = {"commerce/audit_id": f"audit-{len(actual_calls)}"}
            if mode == "gateway_timeout":
                meta["commerce/outcome"] = "UPSTREAM_TIMEOUT"
            return CallToolResult(content=[TextContent(text="observed")],
                                  structured_content=None if mode in {"gateway_timeout", "opaque_error"} else {"outcome_unknown": mode == "uncertain"},
                                  is_error=mode in {"uncertain", "gateway_timeout", "opaque_error"}, meta=meta)

    @asynccontextmanager
    async def fake_gateway(*args, **kwargs):
        yield AgentGateway()

    async def fake_provider(request):
        actual_rounds.append(json.loads(request.content))
        count = 9 if mode == "batch" else 1
        proposed = {"role": "assistant", "content": "This must not prematurely end a pending tool turn", "tool_calls": [
            {"id": f"call-{i}", "type": "function", "function": {"name": "woo__create_product", "arguments": json.dumps({"name": f"Mug-{i}", "price": "1.00"})}}
            for i in range(count)]}
        return httpx.Response(200, json={"choices": [{"message": proposed}]})

    original_client = httpx.AsyncClient
    monkeypatch.setattr(agent_module, "mcp_client", fake_gateway)
    monkeypatch.setattr(agent_module.httpx, "AsyncClient", lambda *args, **kwargs: original_client(transport=httpx.MockTransport(fake_provider)))
    result = await agent_module.run_agent(settings, "delegation-secret-key", "Create the requested products", [])
    assert len(actual_calls) == expected_calls
    assert len(actual_rounds) == expected_rounds
    assert len(result["tool_calls"]) == expected_calls
    assert result["answer"]
    if mode in {"uncertain", "gateway_timeout", "opaque_error"}:
        assert result["tool_calls"][0]["uncertain"] is True
        assert "uncertain" in result["answer"]


@pytest.mark.anyio
@pytest.mark.parametrize("provider_message", [
    {"role": "assistant", "content": "provider-secret-key-that-must-stay-private"},
    {"role": "assistant", "content": "delegation-secret-key-that-must-stay-private"},
    {"role": "assistant", "content": {"private": "not text"}},
    {"role": "assistant", "content": None, "tool_calls": ["not a function"]},
    {"role": "assistant", "content": None, "tool_calls": [{"id": "bad", "type": "function", "function": {"name": "search", "arguments": {}}}]},
])
async def test_provider_malformed_or_secret_echo_response_does_not_leak_or_dispatch(monkeypatch, provider_message):
    settings = Settings(_env_file=None, llm_api_key="provider-secret-key-that-must-stay-private", llm_model="review-model", agent_timeout=1)
    delegation = "delegation-secret-key-that-must-stay-private"

    class AgentGateway:
        async def list_tools(self):
            return ListToolsResult(tools=[Tool(name="search", description="Search", input_schema={"type": "object"})])

        async def call_tool(self, name, arguments):
            pytest.fail("Malformed or credential-bearing model data must not be sent to a tool")

    @asynccontextmanager
    async def fake_gateway(url, headers, timeout):
        assert headers == {"Authorization": "Bearer " + delegation}
        yield AgentGateway()

    async def fake_provider(request):
        assert request.headers["Authorization"] == "Bearer " + settings.llm_api_key
        assert delegation not in request.content.decode()
        assert settings.llm_api_key not in request.content.decode()
        return httpx.Response(200, json={"choices": [{"message": provider_message}]})

    original_client = httpx.AsyncClient
    monkeypatch.setattr(agent_module, "mcp_client", fake_gateway)
    monkeypatch.setattr(agent_module.httpx, "AsyncClient", lambda *args, **kwargs: original_client(transport=httpx.MockTransport(fake_provider)))
    result = await agent_module.run_agent(settings, delegation, "Find dispatch policy", [])
    assert result["tool_calls"] == []
    assert settings.llm_api_key not in str(result)
    assert delegation not in str(result)
    assert "provider could not complete" in result["answer"]


@pytest.mark.anyio
async def test_gateway_stream_limit_applies_without_content_length_and_delegates_close():
    class ChunkedBody(httpx2.AsyncByteStream):
        closed = False

        async def __aiter__(self):
            yield b"x" * 100
            yield b"x" * gateway_module.MAX_RESULT_BYTES
            pytest.fail("Oversized stream must stop consuming chunks")

        async def aclose(self):
            self.closed = True

    body = ChunkedBody()
    bounded = gateway_module.BoundedStream(body)
    emitted = 0
    with pytest.raises(ValueError, match="exceeds limit"):
        async for chunk in bounded:
            emitted += len(chunk)
    assert emitted == 100
    await bounded.aclose()
    assert body.closed


def test_audit_summary_of_invalid_status_cannot_raise_or_echo_nested_secret():
    summary = gateway_module.safe_arguments({"status": ["secret-token"], "password": "secret-password"})
    assert "secret-token" not in str(summary)
    assert "secret-password" not in str(summary)
    assert summary["status"]["type"] == "list"


def test_credential_scan_uses_decoded_values_and_nested_keys():
    secret = 'provider-secret-quote"and\\slash'
    assert agent_module.contains_credential({"nested": [{secret: "value"}]}, secret)
    assert agent_module.contains_credential({"nested": ["echo " + secret]}, secret)
    assert not agent_module.contains_credential({"nested": ["safe value"]}, secret)
