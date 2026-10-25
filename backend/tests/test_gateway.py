import asyncio
import json
from contextlib import asynccontextmanager

import httpx
import httpx2
import pytest
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.types import CallToolResult, TextContent
from sqlalchemy import select

from app.config import Settings
from app.gateway import route_name
from app.main import create_app
from app.models import ApiKey, AuditCall, Upstream


SCHEMA = {"type": "object", "properties": {"order_id": {"type": "integer", "minimum": 1}}, "additionalProperties": False}
pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
async def platform(tmp_path, monkeypatch, anyio_backend):
    settings = Settings(app_database_url=f"sqlite+aiosqlite:///{tmp_path / 'test.db'}",
                        credential_directory=str(tmp_path / "credentials"), api_key_pepper="test-only-pepper-" * 3,
                        admin_email="admin@example.test", admin_password="long-test-password",
                        public_origin="http://localhost:8000", refresh_seconds=100)
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost:8000") as api:
            signed = await api.post("/api/auth/login", json={"email": settings.admin_email, "password": settings.admin_password})
            assert signed.status_code == 200, signed.text
            api.headers["X-CSRF-Token"] = signed.json()["csrf_token"]
            admin_id = signed.json()["id"]
            key = (await api.post("/api/keys", json={"label": "Admin test key"})).json()
            invite = (await api.post("/api/invitations", json={"email": "member@example.test", "role": "member"})).json()
            token = invite["url"].split("invite=")[1]
            assert (await api.post("/api/auth/accept", json={"token": token, "password": "long-member-password"})).status_code == 200
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost:8000") as member:
                signed_member = await member.post("/api/auth/login", json={"email": "member@example.test", "password": "long-member-password"})
                member.headers["X-CSRF-Token"] = signed_member.json()["csrf_token"]
                member_id = signed_member.json()["id"]
                member_key = (await member.post("/api/keys", json={"label": "Member test key"})).json()
                calls = []

                class UpstreamClient:
                    def __init__(self, url, headers):
                        self.url, self.headers = url, headers

                    async def call_tool(self, name, args):
                        # This assertion verifies durable logging precedes a dispatched call.
                        async with app.state.db.sessions() as db:
                            row = await db.scalar(select(AuditCall).where(AuditCall.outcome == "STARTED").order_by(AuditCall.started_at.desc()))
                            assert row is not None
                        calls.append((self.url, self.headers, name, args))
                        if ":8103" in self.url:
                            await asyncio.sleep(1)
                        return CallToolResult(content=[TextContent(type="text", text="read result")], structured_content={"source": self.url, "name": name})

                @asynccontextmanager
                async def fake_upstream(url, headers=None, timeout=8):
                    yield UpstreamClient(url, headers or {})

                monkeypatch.setattr("app.gateway.mcp_client", fake_upstream)
                async with app.state.db.sessions() as db:
                    for slug, port, names in [("woo", 8101, ["list_orders", "create_product"]),
                                              ("handbook", 8102, ["search", "has__delimiter"]),
                                              ("fulfillment", 8103, ["search"])]:
                        db.add(Upstream(name=slug.title(), slug=slug, url=f"http://localhost:{port}/mcp", member_allowed=True,
                                        status="Connected", tools=[{"name": name, "exposed_name": route_name(slug, name),
                                        "description": "Reviewed test tool", "input_schema": SCHEMA} for name in names]))
                    await db.commit()
                yield {"app": app, "api": api, "member": member, "admin_key": key, "member_key": member_key,
                       "calls": calls, "admin_id": admin_id, "member_id": member_id, "token": token}


@asynccontextmanager
async def external(platform, key, mode="auto"):
    async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=platform["app"]), base_url="http://localhost:8000",
                                 headers={"Authorization": "Bearer " + key}) as http:
        async with Client(streamable_http_client("http://localhost:8000/mcp", http_client=http), mode=mode, cache=None) as client:
            yield client


@pytest.mark.parametrize("mode", ["auto", "legacy"])
async def test_real_protocol_lists_policy_filters_routes_and_revokes_same_connection(platform, mode):
    async with external(platform, platform["member_key"]["key"], mode) as client:
        listed = await client.list_tools()
        names = {t.name for t in listed.tools}
        assert {"woo__list_orders", "handbook__search", "fulfillment__search"} <= names
        assert "woo__create_product" not in names
        called = await client.call_tool("handbook__has__delimiter", {})
        assert not called.is_error
        assert platform["calls"][-1][2] == "has__delimiter"
        rejected = await client.call_tool("woo__create_product", {})
        assert rejected.is_error
        assert len(platform["calls"]) == 1
        assert (await platform["api"].delete("/api/keys/" + platform["member_key"]["id"])).status_code == 200
        with pytest.raises(Exception):
            await client.call_tool("woo__list_orders", {})
    rows = (await platform["api"].get("/api/audit")).json()["items"]
    assert {r["outcome"] for r in rows} == {"SUCCESS", "DENIED"}
    assert all(r["user_id"] == platform["member_id"] for r in rows)
    async with platform["app"].state.db.sessions() as db:
        stored = await db.get(ApiKey, platform["member_key"]["id"])
        assert stored.digest != platform["member_key"]["key"]
        assert platform["member_key"]["key"] not in json.dumps({c.name: getattr(stored, c.name) for c in stored.__table__.columns})


async def test_disabled_source_disappears_and_stale_call_is_audited_without_dispatch(platform):
    servers = (await platform["api"].get("/api/servers")).json()
    server = next(s for s in servers if s["slug"] == "handbook")
    changed = await platform["api"].patch("/api/servers/" + server["id"], json={"enabled": False})
    assert changed.status_code == 200
    async with external(platform, platform["admin_key"]["key"]) as client:
        assert all(not t.name.startswith("handbook__") for t in (await client.list_tools()).tools)
        assert (await client.call_tool("handbook__search", {})).is_error
        assert not (await client.call_tool("woo__list_orders", {})).is_error
    assert len(platform["calls"]) == 1
    assert platform["calls"][0][2] == "list_orders"


async def test_slow_source_does_not_delay_healthy_source_and_failure_status_is_visible(platform):
    platform["app"].state.settings.call_timeout = 0.15
    async with external(platform, platform["admin_key"]["key"]) as client:
        slow = asyncio.create_task(client.call_tool("fulfillment__search", {}))
        healthy = await client.call_tool("handbook__search", {})
        assert not healthy.is_error
        assert (await slow).is_error
    rows = (await platform["api"].get("/api/audit")).json()["items"]
    assert {r["outcome"] for r in rows} == {"SUCCESS", "UPSTREAM_TIMEOUT"}
    servers = (await platform["api"].get("/api/servers")).json()
    assert next(s for s in servers if s["slug"] == "fulfillment")["status"] == "Unreachable"
    assert (await platform["api"].get("/health/ready")).status_code == 200


async def test_invalid_input_fails_before_dispatch_and_private_values_never_enter_audit(platform):
    async with external(platform, platform["admin_key"]["key"]) as client:
        result = await client.call_tool("woo__list_orders", {"order_id": "private@example.test"})
        assert result.is_error
    assert not platform["calls"]
    row = (await platform["api"].get("/api/audit")).json()["items"][0]
    assert row["outcome"] == "INVALID_INPUT"
    assert "private@example.test" not in json.dumps(row)


async def test_member_cannot_manage_or_inspect_others_and_csrf_is_required(platform):
    member, admin = platform["member"], platform["api"]
    assert (await member.get("/api/members")).status_code == 403
    assert (await member.post("/api/invitations", json={"email": "x@example.test"})).status_code == 403
    assert (await member.post("/api/keys", json={"label": "Forged", "user_id": platform["admin_id"]})).status_code == 403
    assert (await member.delete("/api/keys/" + platform["admin_key"]["id"])).status_code == 404
    csrf = admin.headers.pop("X-CSRF-Token")
    assert (await admin.post("/api/keys", json={"label": "No CSRF"})).status_code == 403
    admin.headers["X-CSRF-Token"] = csrf
    admin.headers["Origin"] = "https://evil.test"
    assert (await admin.post("/api/keys", json={"label": "Foreign Origin"})).status_code == 403
    admin.headers.pop("Origin")
    assert (await admin.post("/api/auth/accept", json={"token": platform["token"], "password": "long-test-password"})).status_code == 400


async def test_upstream_credentials_are_replaced_not_client_tokens_and_never_serialized(platform):
    app = platform["app"]
    await app.state.credentials.put("ctg-test-upstream", "private-upstream-secret")
    async with app.state.db.sessions() as db:
        server = await db.scalar(select(Upstream).where(Upstream.slug == "woo"))
        server.secret_name = "ctg-test-upstream"
        await db.commit()
    async with external(platform, platform["admin_key"]["key"]) as client:
        result = await client.call_tool("woo__list_orders", {})
        assert not result.is_error
    headers = platform["calls"][-1][1]
    assert headers == {"Authorization": "Bearer private-upstream-secret"}
    assert platform["admin_key"]["key"] not in json.dumps(headers)
    response = await platform["api"].get("/api/servers")
    assert "private-upstream-secret" not in response.text
    assert "ctg-test-upstream" not in response.text


async def test_deleted_server_keeps_execution_history_and_renaming_keeps_routes(platform):
    async with external(platform, platform["admin_key"]["key"]) as client:
        await client.call_tool("handbook__search", {})
    server = next(s for s in (await platform["api"].get("/api/servers")).json() if s["slug"] == "handbook")
    # Name-only edit must preserve slug; fake discovery is unavailable but old catalog remains.
    renamed = await platform["api"].patch("/api/servers/" + server["id"], json={"name": "Renamed handbook"})
    assert renamed.json()["slug"] == "handbook"
    assert (await platform["api"].delete("/api/servers/" + server["id"])).status_code == 200
    rows = (await platform["api"].get("/api/audit")).json()["items"]
    assert rows[0]["server_name"] == "Handbook"
    assert rows[0]["outcome"] == "SUCCESS"


def test_names_are_stable_bounded_and_distinguish_normalization():
    assert route_name("a", "has__delimiter") == "a__has__delimiter"
    assert route_name("a", "two words") != route_name("a", "two_words")
    assert len(route_name("long-slug", "x" * 200)) <= 64
    assert route_name("a", "search") != route_name("b", "search")
