import asyncio
import hashlib
import json
import logging
import re
import time
from contextlib import asynccontextmanager

import httpx2
from fastapi import HTTPException
from jsonschema import Draft202012Validator, ValidationError
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.types import CallToolResult, TextContent, Tool
from sqlalchemy import select

from app.models import AuditCall, Upstream, now
from app.security import Actor, revalidate_actor, validate_endpoint

log = logging.getLogger("commerce.gateway")
MAX_RESULT_BYTES = 256 * 1024
WRITE_TOOLS = {"create_product", "update_order_status"}


def route_name(slug: str, original: str) -> str:
    prefix = slug[:24] + "__"
    clean = re.sub(r"[^a-zA-Z0-9_-]", "_", original)
    if clean != original or len(prefix + clean) > 64:
        suffix = hashlib.sha256(original.encode()).hexdigest()[:12]
        clean = clean[:64 - len(prefix) - 13] + "_" + suffix
    return prefix + clean


def allowed(actor: Actor, server: Upstream, tool: dict) -> bool:
    return actor.role == "admin" or (server.member_allowed and tool["name"] not in WRITE_TOOLS)


def safe_arguments(args: dict) -> dict:
    """Audit shape and reviewed identifiers; customer/prompt/token strings never persisted."""
    summary = {}
    for name, value in list(args.items())[:30]:
        if not re.fullmatch(r"[a-zA-Z0-9_]{1,50}", name):
            continue
        if name in {"order_id", "page", "per_page", "limit"} and isinstance(value, int):
            summary[name] = value
        elif name == "status" and isinstance(value, str) and value in {"pending", "processing", "on-hold", "completed", "cancelled", "refunded", "failed"}:
            summary[name] = value
        else:
            summary[name] = {"type": type(value).__name__, "size": len(value) if isinstance(value, (str, list, dict)) else None}
    return summary


def validate_schema(schema):
    if not isinstance(schema, dict) or schema.get("type") != "object":
        raise ValueError("Tool schema must describe an object")
    if len(json.dumps(schema).encode()) > 16384:
        raise ValueError("Tool schema exceeds limit")
    def local_refs(value):
        if isinstance(value, dict):
            for key, item in value.items():
                if key in {"$ref", "$dynamicRef"} and (not isinstance(item, str) or not item.startswith("#")):
                    raise ValueError("Remote schema references are blocked")
                if key == "$id":
                    raise ValueError("Schema identifiers are blocked to keep references local")
                local_refs(item)
        elif isinstance(value, list):
            for item in value:
                local_refs(item)
    local_refs(schema)
    Draft202012Validator.check_schema(schema)


def redact(value, secret_values):
    if isinstance(value, str):
        for secret in secret_values:
            if secret:
                value = value.replace(secret, "[REDACTED]")
        return value
    if isinstance(value, dict):
        return {redact(k, secret_values): redact(v, secret_values) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v, secret_values) for v in value]
    return value


def header_secrets(headers):
    values = list(headers.values())
    return values + [v[7:] for v in values if v.lower().startswith("bearer ")]


class BoundedStream(httpx2.AsyncByteStream):
    def __init__(self, stream):
        self.stream = stream

    async def __aiter__(self):
        total = 0
        async for chunk in self.stream:
            total += len(chunk)
            if total > MAX_RESULT_BYTES:
                raise ValueError("Upstream response exceeds limit")
            yield chunk

    async def aclose(self):
        await self.stream.aclose()


@asynccontextmanager
async def mcp_client(url: str, headers: dict | None = None, timeout: float = 8):
    async def response_guard(response):
        if response.is_redirect:
            raise ValueError("Upstream redirects are blocked")
        if response.headers.get("content-encoding", "identity").lower() != "identity":
            raise ValueError("Compressed upstream responses are blocked")
        size = response.headers.get("content-length")
        if size and int(size) > MAX_RESULT_BYTES:
            raise ValueError("Upstream response exceeds limit")
        response.stream = BoundedStream(response.stream)
    async with httpx2.AsyncClient(headers={"Accept-Encoding": "identity", **(headers or {})}, timeout=httpx2.Timeout(timeout, connect=2),
                                 follow_redirects=False, trust_env=False,
                                 event_hooks={"response": [response_guard]}) as http:
        transport = streamable_http_client(url, http_client=http, max_sse_event_size=MAX_RESULT_BYTES)
        async with Client(transport, cache=None, read_timeout_seconds=timeout) as client:
            yield client


class Gateway:
    def __init__(self, database, settings, credentials):
        self.db = database
        self.settings = settings
        self.credentials = credentials
        self.server_slots = {}
        self.user_slots = {}
        self.refresh_locks = {}
        self.failures = {}
        self.notification_hook = None

    async def headers(self, server):
        if not server.secret_name:
            return {}
        credential = await self.credentials.get(server.secret_name)
        value = credential if server.credential_header != "Authorization" or credential.lower().startswith("bearer ") else "Bearer " + credential
        return {server.credential_header: value}

    async def refresh(self, server_id: str):
        lock = self.refresh_locks.setdefault(server_id, asyncio.Lock())
        if lock.locked():
            return
        async with lock:
            async with self.db.sessions() as db:
                server = await db.get(Upstream, server_id)
                if not server or not server.enabled or server.deleted:
                    return
                version = server.config_version
            tools, error = None, None
            try:
                validate_endpoint(server.url, self.settings)
                async with asyncio.timeout(self.settings.discovery_timeout):
                    headers = await self.headers(server)
                    async with mcp_client(server.url, headers, self.settings.discovery_timeout) as client:
                        tools, seen = [], set()
                        cursor = None
                        for _ in range(20):
                            result = await client.list_tools(cursor=cursor)
                            for tool in result.tools:
                                if not tool.name or len(tool.name) > 256 or tool.name in seen:
                                    raise ValueError("Invalid or duplicate upstream tool name")
                                seen.add(tool.name)
                                secret_values = header_secrets(headers)
                                schema = redact(tool.input_schema, secret_values)
                                # Reject secret-bearing schemas rather than changing a contract silently.
                                if schema != tool.input_schema or redact(tool.name, secret_values) != tool.name:
                                    raise ValueError("Catalog exposes credential material")
                                validate_schema(schema)
                                tools.append({"name": tool.name, "exposed_name": route_name(server.slug, tool.name),
                                              "description": redact(tool.description or "", secret_values)[:2000], "input_schema": schema})
                            if len(tools) > 100:
                                raise ValueError("Upstream tool count exceeds limit")
                            cursor = result.next_cursor
                            if not cursor:
                                break
                        else:
                            raise ValueError("Upstream pagination exceeds limit")
                        if len({t["exposed_name"] for t in tools}) != len(tools):
                            raise ValueError("Tool name collision after normalization")
            except TimeoutError:
                error = "Discovery timed out; last successful catalog retained"
            except Exception:
                error = "Discovery failed: check endpoint, authentication and schema compatibility"
            changed = False
            async with self.db.sessions() as db:
                current = await db.get(Upstream, server_id)
                if not current or current.config_version != version or current.deleted or not current.enabled:
                    return
                current.last_checked = now()
                current.error = error
                current.status = "Unreachable" if error else "Connected"
                if not error:
                    changed = current.tools != tools
                    current.tools = tools
                    current.last_success = now()
                    if changed:
                        current.catalog_version += 1
                    self.failures.pop(server_id, None)
                await db.commit()
            if changed:
                await self.notify()

    async def notify(self):
        if self.notification_hook:
            try:
                await self.notification_hook()
            except Exception:
                log.warning("Catalog notification failed; fresh listings remain authoritative")

    async def refresh_loop(self):
        while True:
            try:
                async with self.db.sessions() as db:
                    ids = list((await db.scalars(select(Upstream.id).where(Upstream.enabled.is_(True), Upstream.deleted.is_(False)))).all())
                semaphore = asyncio.Semaphore(4)
                async def refresh_one(server_id):
                    async with semaphore:
                        await self.refresh(server_id)
                await asyncio.gather(*(refresh_one(server_id) for server_id in ids))
            except asyncio.CancelledError:
                raise
            except Exception:
                log.warning("Catalog refresh deferred; database or credential store unavailable")
            await asyncio.sleep(self.settings.refresh_seconds)

    async def list_tools(self, actor: Actor) -> list[Tool]:
        actor = await revalidate_actor(actor, self.db)
        async with self.db.sessions() as db:
            servers = (await db.scalars(select(Upstream).where(Upstream.enabled.is_(True), Upstream.deleted.is_(False)))).all()
            tools = [Tool(name=tool["exposed_name"], description=f"{server.name}: {tool['description']}", input_schema=tool["input_schema"])
                     for server in servers for tool in server.tools if allowed(actor, server, tool)]
            return sorted(tools, key=lambda t: t.name)

    async def resolve(self, name):
        async with self.db.sessions() as db:
            for server in (await db.scalars(select(Upstream))).all():
                for tool in server.tools:
                    if tool["exposed_name"] == name:
                        return server, tool
        return None, None

    async def call(self, actor: Actor, name: str, args: dict) -> CallToolResult:
        started = time.monotonic()
        actor = await revalidate_actor(actor, self.db)
        server, tool = await self.resolve(name)
        decision = "Allowed by admin role" if actor.role == "admin" else "Allowed by reviewed member policy"
        outcome, error, result = "STARTED", None, None
        if not server or not server.enabled or server.deleted:
            outcome, error, decision = "DENIED", "Tool is unknown, removed or disabled", "Route is not enabled"
        elif not allowed(actor, server, tool):
            outcome, error, decision = "DENIED", "Your role is not permitted to call this tool", "Member policy denied this tool"
        else:
            try:
                if len(json.dumps(args).encode()) > 32768:
                    raise ValueError("Arguments too large")
                Draft202012Validator(tool["input_schema"]).validate(args)
            except (ValidationError, ValueError):
                outcome, error = "INVALID_INPUT", "Arguments do not satisfy the tool's input schema"
        audit = AuditCall(user_id=actor.user_id, email=actor.email, credential_id=actor.credential_id,
                          channel=actor.channel, server_id=server.id if server else None,
                          server_name=server.name if server else "Unknown route", tool_name=tool["name"] if tool else name[:256],
                          exposed_name=name[:64], argument_summary=safe_arguments(args), policy_decision=decision,
                          catalog_version=server.catalog_version if server else 0)
        # Fail closed: a durable attempted-call record is committed BEFORE upstream dispatch.
        async with self.db.sessions() as db:
            db.add(audit)
            await db.commit()
        if outcome == "STARTED":
            user_slot = self.user_slots.setdefault(actor.user_id, asyncio.Semaphore(4))
            server_slot = self.server_slots.setdefault(server.id, asyncio.Semaphore(4))
            try:
                async with asyncio.timeout(self.settings.call_timeout):
                    async with user_slot, server_slot:
                        actor = await revalidate_actor(actor, self.db)
                        current, current_tool = await self.resolve(name)
                        if (not current or not current_tool or current.deleted or not current.enabled or current.config_version != server.config_version
                                or not allowed(actor, current, current_tool)):
                            raise HTTPException(403, "Route or permission changed before dispatch")
                        failures, until = self.failures.get(server.id, (0, 0))
                        if time.monotonic() < until:
                            raise ConnectionError("Circuit temporarily open")
                        headers = await self.headers(current)
                        async with mcp_client(current.url, headers, self.settings.call_timeout) as client:
                            result = await client.call_tool(tool["name"], args)
                        encoded = result.model_dump_json(by_alias=True)
                        if len(encoded.encode()) > MAX_RESULT_BYTES:
                            raise ValueError("Result exceeds limit")
                        # Redact before serialization so quotes and backslashes cannot bypass matching.
                        result = CallToolResult.model_validate(redact(result.model_dump(by_alias=True), header_secrets(headers)))
                        outcome = "UPSTREAM_ERROR" if result.is_error else "SUCCESS"
                        error = "Upstream reported a tool error" if result.is_error else None
                        self.failures.pop(server.id, None)
            except HTTPException:
                outcome, error, decision = "DENIED", "Authentication, route or permissions changed before dispatch", "Admission was revoked"
            except TimeoutError:
                outcome = "UPSTREAM_TIMEOUT"
                error = "Upstream deadline exceeded. A write may have completed; inspect the store before retrying."
            except ValueError:
                outcome, error = "UPSTREAM_ERROR", "Upstream returned an invalid or oversized response"
            except asyncio.CancelledError:
                await self.finalize(audit.id, "UNKNOWN", "Caller disconnected; upstream outcome may be uncertain", started, decision)
                raise
            except Exception:
                outcome, error = "UPSTREAM_UNREACHABLE", "Upstream unavailable; other integrations remain usable"
            if outcome in {"UPSTREAM_TIMEOUT", "UPSTREAM_UNREACHABLE"}:
                count = self.failures.get(server.id, (0, 0))[0] + 1
                self.failures[server.id] = (count, time.monotonic() + 15 if count >= 3 else 0)
                async with self.db.sessions() as db:
                    current = await db.get(Upstream, server.id)
                    current.status, current.error = "Unreachable", error
                    await db.commit()
        try:
            await self.finalize(audit.id, outcome, error, started, decision)
        except Exception:
            # The STARTED record survives. Never report a mutation as safely retryable.
            return self.error_result("Audit finalization unavailable; execution outcome is uncertain", audit.id, "UNKNOWN")
        log.info("tool_call request_id=%s actor=%s server=%s outcome=%s", audit.id, actor.user_id, audit.server_id, outcome)
        if result is None or outcome not in {"SUCCESS", "UPSTREAM_ERROR"}:
            return self.error_result(error or "Tool failed", audit.id, outcome)
        meta = dict(result.meta or {})
        meta["commerce/audit_id"] = audit.id
        meta["commerce/outcome"] = outcome
        return result.model_copy(update={"meta": meta})

    async def finalize(self, audit_id, outcome, error, started, decision):
        async with self.db.sessions() as db:
            audit = await db.get(AuditCall, audit_id)
            audit.outcome, audit.error, audit.policy_decision = outcome, error, decision
            audit.finished_at = now()
            audit.duration_ms = round((time.monotonic() - started) * 1000, 2)
            await db.commit()

    @staticmethod
    def error_result(message, audit_id, outcome="UNKNOWN"):
        return CallToolResult(content=[TextContent(type="text", text=f"{message} (execution {audit_id})")],
                              is_error=True, meta={"commerce/audit_id": audit_id, "commerce/outcome": outcome})
