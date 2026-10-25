import asyncio
import json
import logging
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, PlainTextResponse
from mcp.server import Server
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ListToolsResult
from sqlalchemy import select, text, update

from app.api import router
from app.config import Settings, get_settings
from app.credentials import credential_store
from app.db import Database
from app.gateway import Gateway
from app.models import ApiKey, AuditCall, ReviewAction, Upstream, User, now
from app.review_api import router as review_router
from app.security import authenticate_key, digest, email_address, hash_password

log = logging.getLogger("commerce")


class MCPAuthentication:
    """Per-request database authorization; upstreams never receive inbound headers."""

    def __init__(self, app, database, settings):
        self.app, self.database, self.settings = app, database, settings

    async def audit_rejected_call(self, raw, receive):
        """Recognizable revoked keys retain attribution without authorizing a dispatch."""
        if not raw or len(raw) > 200:
            return
        async with self.database.sessions() as db:
            key = await db.scalar(select(ApiKey).where(ApiKey.digest == digest(raw, self.settings.api_key_pepper)))
            user = await db.get(User, key.user_id) if key else None
            if not key or not user:
                return
            data = bytearray()
            while True:
                event = await receive()
                if event["type"] != "http.request":
                    return
                data.extend(event.get("body", b""))
                if len(data) > 64 * 1024:
                    return
                if not event.get("more_body"):
                    break
            try:
                payload = json.loads(data)
                if payload.get("method") != "tools/call":
                    return
                name = payload.get("params", {}).get("name")
                if not isinstance(name, str):
                    return
            except (ValueError, AttributeError):
                return
            source, original = None, None
            for server in (await db.scalars(select(Upstream))).all():
                for tool in server.tools:
                    if tool["exposed_name"] == name:
                        source, original = server, tool["name"]
            db.add(AuditCall(user_id=user.id, email=user.email, credential_id=key.id, channel=key.kind,
                             server_id=source.id if source else None, server_name=source.name if source else "Unknown route",
                             tool_name=(original or name)[:256], exposed_name=name[:64], finished_at=now(), duration_ms=0,
                             outcome="DENIED", error="Credential expired, revoked or account inactive",
                             policy_decision="Rejected at authentication boundary; upstream was not contacted"))
            await db.commit()

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["path"].rstrip("/") == "/mcp":
            headers = dict(scope["headers"])
            authorization = headers.get(b"authorization", b"").decode("latin-1")
            raw = authorization[7:] if authorization.startswith("Bearer ") else ""
            try:
                actor = await authenticate_key(raw, self.database, self.settings)
            except HTTPException as exc:
                try:
                    async with asyncio.timeout(2):
                        await self.audit_rejected_call(raw, receive)
                except Exception:
                    log.warning("Rejected credential event could not be persisted")
                await JSONResponse({"detail": exc.detail}, status_code=exc.status_code)(scope, receive, send)
                return
            except Exception:
                await JSONResponse({"detail": "Authentication storage unavailable"}, status_code=503)(scope, receive, send)
                return
            scope.setdefault("state", {})["actor"] = actor
        await self.app(scope, receive, send)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    database = Database(settings)

    async def list_tools(ctx, params):
        actor = ctx.request.state.actor
        return ListToolsResult(tools=await app.state.gateway.list_tools(actor))

    async def call_tool(ctx, params):
        actor = ctx.request.state.actor
        return await app.state.gateway.call(actor, params.name, params.arguments or {})

    mcp = Server("Commerce Team Gateway", version="0.1.0", on_list_tools=list_tools, on_call_tool=call_tool)
    # Stateless legacy transport avoids owner/session confusion; modern requests are stateless by spec.
    mcp_app = mcp.streamable_http_app(stateless_http=True, json_response=True,
                                    max_request_body_size=64 * 1024,
                                    transport_security=TransportSecuritySettings(
                                        allowed_hosts=[v.strip() for v in settings.mcp_allowed_hosts.split(",") if v.strip()],
                                        allowed_origins=[settings.public_origin, "http://localhost:*", "http://127.0.0.1:*"]))

    @asynccontextmanager
    async def lifespan(app):
        if len(settings.api_key_pepper) < 32:
            raise RuntimeError("API_KEY_PEPPER must contain at least 32 random characters; run scripts/setup-secrets.py")
        await database.initialize()
        credentials = credential_store(settings)
        gateway = Gateway(database, settings, credentials)
        app.state.credentials, app.state.gateway = credentials, gateway
        app.state.chat_locks = {}
        app.state.review_locks = {}
        async with database.sessions() as db:
            if not await db.scalar(select(User.id).limit(1)):
                if not settings.admin_email or not settings.admin_password:
                    raise RuntimeError("First startup requires ADMIN_EMAIL and ADMIN_PASSWORD from a Secret")
                db.add(User(email=email_address(settings.admin_email), password_hash=await hash_password(settings.admin_password), role="admin"))
            await db.execute(update(AuditCall).where(AuditCall.outcome == "STARTED").values(
                outcome="UNKNOWN", finished_at=now(), error="Gateway restarted before execution finalization; outcome is uncertain"))
            await db.execute(update(ReviewAction).where(ReviewAction.status == "APPLYING").values(
                status="UNKNOWN", finished_at=now(), blockers=["Gateway restarted after action admission; inspect the store before creating another proposal."]))
            for source in json.loads(settings.default_servers):
                if not await db.scalar(select(Upstream.id).where(Upstream.slug == source["slug"])):
                    db.add(Upstream(name=source["name"], slug=source["slug"], url=source["url"],
                                    secret_name=source.get("secret_name"), member_allowed=source.get("member_allowed", False)))
            await db.commit()
        async with mcp.session_manager.run():
            refresh_task = asyncio.create_task(gateway.refresh_loop())
            try:
                yield
            finally:
                refresh_task.cancel()
                with suppress(asyncio.CancelledError):
                    await refresh_task
                await database.close()

    app = FastAPI(title="Commerce Team Gateway", version="0.1.0", lifespan=lifespan,
                  docs_url=None, redoc_url=None)
    app.state.db, app.state.settings = database, settings
    app.include_router(router)
    app.include_router(review_router)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request, exc):
        # FastAPI's default input echo could reveal submitted credential/password fields.
        return JSONResponse({"detail": "Request validation failed; check required fields and length limits"}, status_code=422)

    @app.get("/health/live")
    async def live():
        return {"status": "alive"}

    @app.get("/health/ready")
    async def ready():
        try:
            async with asyncio.timeout(2):
                async with database.sessions() as db:
                    await db.execute(text("SELECT 1"))
            return {"status": "ready"}
        except Exception:
            return JSONResponse({"status": "database unavailable"}, status_code=503)

    @app.get("/metrics")
    async def metrics():
        from sqlalchemy import func
        async with database.sessions() as db:
            rows = (await db.execute(select(AuditCall.outcome, func.count()).group_by(AuditCall.outcome))).all()
        output = ["# HELP commerce_tool_calls_total Persisted tool calls by outcome", "# TYPE commerce_tool_calls_total counter"]
        output.extend(f'commerce_tool_calls_total{{outcome="{outcome}"}} {count}' for outcome, count in rows)
        return PlainTextResponse("\n".join(output) + "\n", media_type="text/plain; version=0.0.4")

    app.mount("/", mcp_app)
    app.add_middleware(MCPAuthentication, database=database, settings=settings)
    return app


app = create_app()
