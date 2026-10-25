import asyncio
import re
import secrets
import time
from collections import defaultdict, deque

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select, update

from app.agent import run_agent
from app.gateway import allowed
from app.models import ApiKey, AuditCall, Conversation, Invitation, Session, Upstream, User, now, uid
from app.security import (Actor, current_user, digest, email_address, future, hash_password,
                          issue_key, require_admin, validate_credential, validate_endpoint, verify_password)

router = APIRouter(prefix="/api")
login_attempts = defaultdict(deque)


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Login(Input):
    email: str = Field(max_length=254)
    password: str = Field(max_length=256)


class Accept(Input):
    token: str = Field(max_length=200)
    password: str = Field(min_length=12, max_length=256)


class Invite(Input):
    email: str = Field(max_length=254)
    role: str = "member"


class KeyInput(Input):
    label: str = Field(min_length=1, max_length=100)
    user_id: str | None = None


class MemberEdit(Input):
    role: str | None = None
    active: bool | None = None


class ServerInput(Input):
    name: str = Field(min_length=1, max_length=100)
    url: str = Field(max_length=1024)
    credential: str | None = Field(default=None, max_length=4096)
    credential_header: str = "Authorization"
    member_allowed: bool = False


class ServerEdit(Input):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    url: str | None = Field(default=None, max_length=1024)
    enabled: bool | None = None
    credential: str | None = Field(default=None, max_length=4096)
    credential_header: str | None = None
    clear_credential: bool = False
    member_allowed: bool | None = None


class ChatInput(Input):
    message: str = Field(min_length=1, max_length=8000)
    conversation_id: str | None = None


def user_dict(user):
    return {"id": user.id, "email": user.email, "role": user.role, "active": user.active, "created_at": user.created_at}


def server_dict(server, user):
    actor = Actor(user.id, user.email, user.role, "", "")
    return {"id": server.id, "name": server.name, "slug": server.slug,
            "url": server.url if user.role == "admin" else None,
            "enabled": server.enabled, "status": server.status if server.enabled else "Disabled",
            "error": server.error, "last_checked": server.last_checked, "last_success": server.last_success,
            "credential_present": bool(server.secret_name), "member_allowed": server.member_allowed,
            "catalog_version": server.catalog_version,
            "tools": [{**t, "member_allowed": server.member_allowed and t["name"] not in {"create_product", "update_order_status"}}
                      for t in server.tools if allowed(actor, server, t)]}


def audit_dict(call):
    return {column.name: getattr(call, column.name) for column in call.__table__.columns}


@router.post("/auth/login")
async def login(body: Login, request: Request, response: Response):
    settings = request.app.state.settings
    email = email_address(body.email)
    bucket = login_attempts[(request.client.host if request.client else "unknown", email)]
    cutoff = time.monotonic() - 300
    while bucket and bucket[0] < cutoff:
        bucket.popleft()
    if len(bucket) >= 10:
        raise HTTPException(429, "Too many sign-in attempts; retry after five minutes")
    bucket.append(time.monotonic())
    origin = request.headers.get("origin")
    if origin and origin.rstrip("/") != settings.public_origin.rstrip("/"):
        raise HTTPException(403, "Request origin is not permitted")
    async with request.app.state.db.sessions() as db:
        user = await db.scalar(select(User).where(User.email == email))
        if not user or not user.active or not await verify_password(user.password_hash, body.password):
            raise HTTPException(401, "Email or password is incorrect")
        raw = secrets.token_urlsafe(32)
        db.add(Session(digest=digest(raw, settings.api_key_pepper), user_id=user.id, expires_at=future(settings.session_hours)))
        await db.commit()
        bucket.clear()
    response.set_cookie("ctg_session", raw, httponly=True, secure=settings.cookie_secure, samesite="strict",
                        max_age=settings.session_hours * 3600, path="/")
    return {**user_dict(user), "csrf_token": digest("csrf:" + raw, settings.api_key_pepper)}


@router.get("/me")
async def me(request: Request, user=Depends(current_user)):
    return {**user_dict(user), "csrf_token": digest("csrf:" + request.cookies["ctg_session"], request.app.state.settings.api_key_pepper)}


@router.post("/auth/logout")
async def logout(request: Request, response: Response, user=Depends(current_user)):
    async with request.app.state.db.sessions() as db:
        session = await db.get(Session, digest(request.cookies["ctg_session"], request.app.state.settings.api_key_pepper))
        if session:
            await db.delete(session)
            await db.commit()
    response.delete_cookie("ctg_session", path="/")
    return {"ok": True}


@router.post("/invitations")
async def invitation(body: Invite, request: Request, user=Depends(current_user)):
    require_admin(user)
    if body.role not in {"admin", "member"}:
        raise HTTPException(422, "Role must be admin or member")
    email = email_address(body.email)
    raw, expires = secrets.token_urlsafe(32), future(48)
    async with request.app.state.db.sessions() as db:
        if await db.scalar(select(User).where(User.email == email)):
            raise HTTPException(409, "This email already belongs to a team member")
        db.add(Invitation(digest=digest(raw, request.app.state.settings.api_key_pepper), email=email, role=body.role, expires_at=expires))
        await db.commit()
    return {"url": request.app.state.settings.public_origin + "/?invite=" + raw, "expires_at": expires}


@router.post("/auth/accept")
async def accept(body: Accept, request: Request):
    settings = request.app.state.settings
    origin = request.headers.get("origin")
    if origin and origin.rstrip("/") != settings.public_origin.rstrip("/"):
        raise HTTPException(403, "Request origin is not permitted")
    password = await hash_password(body.password)
    async with request.app.state.db.sessions() as db:
        invite = await db.scalar(select(Invitation).where(Invitation.digest == digest(body.token, settings.api_key_pepper)).with_for_update())
        if not invite or invite.accepted_at or invite.expires_at <= now():
            raise HTTPException(400, "Invitation is expired, invalid or already accepted")
        if await db.scalar(select(User).where(User.email == invite.email)):
            raise HTTPException(409, "This email is already registered")
        claimed = await db.execute(update(Invitation).where(Invitation.id == invite.id, Invitation.accepted_at.is_(None)).values(accepted_at=now()))
        if claimed.rowcount != 1:
            raise HTTPException(409, "Invitation was already accepted")
        user = User(email=invite.email, password_hash=password, role=invite.role)
        db.add(user)
        await db.commit()
        return {"email": user.email, "role": user.role}


@router.get("/members")
async def members(request: Request, user=Depends(current_user)):
    require_admin(user)
    async with request.app.state.db.sessions() as db:
        return [user_dict(u) for u in (await db.scalars(select(User).order_by(User.created_at))).all()]


@router.patch("/members/{user_id}")
async def edit_member(user_id: str, body: MemberEdit, request: Request, user=Depends(current_user)):
    require_admin(user)
    if body.role is not None and body.role not in {"admin", "member"}:
        raise HTTPException(422, "Role must be admin or member")
    if user_id == user.id and (body.active is False or body.role == "member"):
        raise HTTPException(400, "Another admin must change your admin access")
    async with request.app.state.db.sessions() as db:
        target = await db.get(User, user_id)
        if not target:
            raise HTTPException(404, "Member not found")
        for field in ("role", "active"):
            if getattr(body, field) is not None:
                setattr(target, field, getattr(body, field))
        await db.commit()
        return user_dict(target)


@router.get("/keys")
async def keys(request: Request, user=Depends(current_user)):
    async with request.app.state.db.sessions() as db:
        stmt = select(ApiKey, User.email).join(User).where(ApiKey.kind == "external")
        if user.role != "admin":
            stmt = stmt.where(ApiKey.user_id == user.id)
        return [{"id": k.id, "user_id": k.user_id, "email": email, "label": k.label, "prefix": k.prefix,
                 "created_at": k.created_at, "last_used": k.last_used, "revoked_at": k.revoked_at}
                for k, email in (await db.execute(stmt.order_by(ApiKey.created_at.desc()))).all()]


@router.post("/keys")
async def create_key(body: KeyInput, request: Request, user=Depends(current_user)):
    target_id = body.user_id or user.id
    if target_id != user.id:
        require_admin(user)
    async with request.app.state.db.sessions() as db:
        target = await db.get(User, target_id)
        if not target or not target.active:
            raise HTTPException(404, "Active member not found")
        key, raw = await issue_key(db, target, body.label, request.app.state.settings)
        return {"id": key.id, "key": raw, "prefix": key.prefix, "label": key.label, "user_id": key.user_id}


@router.delete("/keys/{key_id}")
async def revoke_key(key_id: str, request: Request, user=Depends(current_user)):
    async with request.app.state.db.sessions() as db:
        key = await db.get(ApiKey, key_id)
        if not key or (key.user_id != user.id and user.role != "admin"):
            raise HTTPException(404, "Key not found")
        key.revoked_at = now()
        await db.commit()
    return {"ok": True}


@router.get("/servers")
async def servers(request: Request, user=Depends(current_user)):
    async with request.app.state.db.sessions() as db:
        return [server_dict(s, user) for s in (await db.scalars(select(Upstream).where(Upstream.deleted.is_(False)).order_by(Upstream.slug))).all()]


@router.post("/servers")
async def add_server(body: ServerInput, request: Request, user=Depends(current_user)):
    require_admin(user)
    settings, gateway = request.app.state.settings, request.app.state.gateway
    validate_endpoint(body.url, settings)
    validate_credential(body.credential, body.credential_header)
    identity = uid()
    slug = re.sub(r"[^a-z0-9]", "-", body.name.lower()).strip("-")[:15] or "source"
    server = Upstream(id=identity, name=body.name, slug=slug + "-" + identity.replace("-", "")[:8], url=body.url,
                      credential_header=body.credential_header, member_allowed=body.member_allowed)
    async with request.app.state.db.sessions() as db:
        db.add(server)
        await db.commit()
        if body.credential:
            name = "ctg-" + uid()
            try:
                await request.app.state.credentials.put(name, body.credential)
                server.secret_name = name
                await db.commit()
            except Exception:
                server.enabled, server.status, server.error = False, "Disabled", "Credential storage failed; replace credential before enabling"
                await db.commit()
                raise HTTPException(503, "Credential storage unavailable; registration remains disabled") from None
    await gateway.refresh(server.id)
    async with request.app.state.db.sessions() as db:
        return server_dict(await db.get(Upstream, server.id), user)


@router.patch("/servers/{server_id}")
async def edit_server(server_id: str, body: ServerEdit, request: Request, user=Depends(current_user)):
    require_admin(user)
    settings, gateway = request.app.state.settings, request.app.state.gateway
    if body.url:
        validate_endpoint(body.url, settings)
    if body.credential and body.clear_credential:
        raise HTTPException(422, "Replace or clear the credential, not both")
    async with request.app.state.db.sessions() as db:
        server = await db.get(Upstream, server_id)
        if not server or server.deleted:
            raise HTTPException(404, "Integration not found")
        header = body.credential_header or server.credential_header
        validate_credential(body.credential, header)
        old_secret = server.secret_name
        if body.credential:
            new_secret = "ctg-" + uid()
            try:
                await request.app.state.credentials.put(new_secret, body.credential)
            except Exception:
                raise HTTPException(503, "Credential storage unavailable; existing configuration retained") from None
            server.secret_name = new_secret
        elif body.clear_credential:
            server.secret_name = None
        connection_changed = bool(body.url or body.credential or body.clear_credential or body.credential_header)
        for field in ("name", "url", "enabled", "member_allowed", "credential_header"):
            if getattr(body, field) is not None:
                setattr(server, field, getattr(body, field))
        server.config_version += 1
        if connection_changed:
            server.tools, server.status, server.error = [], "Unreachable", "Configuration changed; awaiting discovery"
        if not server.enabled:
            server.status = "Disabled"
        await db.commit()
        if old_secret and old_secret != server.secret_name:
            try:
                await request.app.state.credentials.delete(old_secret)
            except Exception:
                # Reference is already removed; deletion can be retried by an operator.
                pass
    await gateway.notify()
    if server.enabled:
        await gateway.refresh(server.id)
    async with request.app.state.db.sessions() as db:
        return server_dict(await db.get(Upstream, server.id), user)


@router.delete("/servers/{server_id}")
async def remove_server(server_id: str, request: Request, user=Depends(current_user)):
    require_admin(user)
    async with request.app.state.db.sessions() as db:
        server = await db.get(Upstream, server_id)
        if not server or server.deleted:
            raise HTTPException(404, "Integration not found")
        secret = server.secret_name
        server.deleted, server.enabled, server.status, server.secret_name = True, False, "Disabled", None
        server.config_version += 1
        await db.commit()
    await request.app.state.gateway.notify()
    if secret:
        try:
            await request.app.state.credentials.delete(secret)
        except Exception:
            pass
    return {"ok": True}


@router.post("/servers/{server_id}/refresh")
async def refresh_server(server_id: str, request: Request, user=Depends(current_user)):
    require_admin(user)
    await request.app.state.gateway.refresh(server_id)
    async with request.app.state.db.sessions() as db:
        server = await db.get(Upstream, server_id)
        if not server or server.deleted:
            raise HTTPException(404, "Integration not found")
        return server_dict(server, user)


@router.get("/tools")
async def tools(request: Request, user=Depends(current_user)):
    async with request.app.state.db.sessions() as db:
        actor = Actor(user.id, user.email, user.role, "", "")
        return [{**tool, "server_id": server.id, "server_name": server.name} for server in
                (await db.scalars(select(Upstream).where(Upstream.enabled.is_(True), Upstream.deleted.is_(False)))).all()
                for tool in server.tools if allowed(actor, server, tool)]


@router.get("/audit")
async def audit(request: Request, limit: int = 50, offset: int = 0, outcome: str | None = None,
                user_id: str | None = None, server_id: str | None = None, user=Depends(current_user)):
    stmt = select(AuditCall)
    if user.role != "admin":
        stmt = stmt.where(AuditCall.user_id == user.id)
    elif user_id:
        stmt = stmt.where(AuditCall.user_id == user_id)
    if server_id:
        stmt = stmt.where(AuditCall.server_id == server_id)
    if outcome:
        stmt = stmt.where(AuditCall.outcome == outcome)
    async with request.app.state.db.sessions() as db:
        total = await db.scalar(select(func.count()).select_from(stmt.subquery()))
        items = (await db.scalars(stmt.order_by(AuditCall.started_at.desc(), AuditCall.id.desc()).offset(max(0, offset)).limit(max(1, min(limit, 100))))).all()
        return {"items": [audit_dict(c) for c in items], "total": total}


@router.get("/audit/{call_id}")
async def audit_detail(call_id: str, request: Request, user=Depends(current_user)):
    async with request.app.state.db.sessions() as db:
        call = await db.get(AuditCall, call_id)
        if not call or (user.role != "admin" and call.user_id != user.id):
            raise HTTPException(404, "Execution not found")
        return audit_dict(call)


@router.get("/overview")
async def overview(request: Request, user=Depends(current_user)):
    async with request.app.state.db.sessions() as db:
        servers = (await db.scalars(select(Upstream).where(Upstream.deleted.is_(False)))).all()
        stmt = select(AuditCall)
        if user.role != "admin":
            stmt = stmt.where(AuditCall.user_id == user.id)
        query = stmt.subquery()
        total = await db.scalar(select(func.count()).select_from(query))
        successes = await db.scalar(select(func.count()).select_from(query).where(query.c.outcome == "SUCCESS"))
        duration = await db.scalar(select(func.avg(query.c.duration_ms)))
        recent = (await db.scalars(stmt.order_by(AuditCall.started_at.desc()).limit(8))).all()
        actor = Actor(user.id, user.email, user.role, "", "")
        return {"servers_total": len(servers), "servers_connected": sum(s.enabled and s.status == "Connected" for s in servers),
                "tools_total": sum(allowed(actor, s, t) for s in servers if s.enabled for t in s.tools),
                "calls_total": total, "success_rate": round(100 * successes / total, 1) if total else None,
                "average_duration_ms": round(duration, 1) if duration is not None else None,
                "recent_calls": [audit_dict(c) for c in recent],
                "chat_configured": bool(request.app.state.settings.llm_model and request.app.state.settings.llm_api_key)}


@router.get("/conversations")
async def conversations(request: Request, user=Depends(current_user)):
    async with request.app.state.db.sessions() as db:
        return [{"id": c.id, "title": c.title, "updated_at": c.updated_at} for c in
                (await db.scalars(select(Conversation).where(Conversation.user_id == user.id).order_by(Conversation.updated_at.desc()).limit(50))).all()]


@router.get("/conversations/{conversation_id}")
async def conversation_detail(conversation_id: str, request: Request, user=Depends(current_user)):
    async with request.app.state.db.sessions() as db:
        convo = await db.get(Conversation, conversation_id)
        if not convo or convo.user_id != user.id:
            raise HTTPException(404, "Conversation not found")
        return {"id": convo.id, "title": convo.title, "messages": convo.messages}


@router.post("/chat")
async def chat(body: ChatInput, request: Request, user=Depends(current_user)):
    settings = request.app.state.settings
    if not settings.llm_model or not settings.llm_api_key:
        raise HTTPException(503, "Configure LLM_MODEL and LLM_API_KEY in the backend Secret to enable chat")
    lock = request.app.state.chat_locks.setdefault(user.id, asyncio.Lock())
    if lock.locked():
        raise HTTPException(409, "Another chat turn is running for your account")
    async with lock:
        async with request.app.state.db.sessions() as db:
            convo = await db.get(Conversation, body.conversation_id) if body.conversation_id else None
            if body.conversation_id and (not convo or convo.user_id != user.id):
                raise HTTPException(404, "Conversation not found")
            if not convo:
                convo = Conversation(user_id=user.id, title=body.message[:100])
                db.add(convo)
                await db.commit()
            history = [{"role": m["role"], "content": m["content"]} for m in convo.messages[-20:] if m["role"] in {"user", "assistant"}]
            key, raw = await issue_key(db, user, "Ephemeral chat delegation", settings, kind="chat")
        try:
            result = await run_agent(settings, raw, body.message, history)
        except TimeoutError:
            result = {"answer": "This turn exceeded its deadline. Inspect execution history before retrying any write.", "tool_calls": [], "error": "AGENT_TIMEOUT"}
        except Exception:
            result = {"answer": "The gateway could not complete this turn. Check execution history before retrying any write.", "tool_calls": [], "error": "GATEWAY_UNAVAILABLE"}
        finally:
            async with request.app.state.db.sessions() as db:
                delegated = await db.get(ApiKey, key.id)
                delegated.revoked_at = now()
                await db.commit()
        async with request.app.state.db.sessions() as db:
            convo = await db.get(Conversation, convo.id)
            convo.messages = (convo.messages + [{"role": "user", "content": body.message},
                               {"role": "assistant", "content": result["answer"], "tool_calls": result["tool_calls"]}])[-100:]
            convo.updated_at = now()
            await db.commit()
        return {"conversation_id": convo.id, **result}
