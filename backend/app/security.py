import asyncio
import hashlib
import hmac
import ipaddress
import json
import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import HTTPException, Request
from sqlalchemy import select

from app.models import ApiKey, Session, User, now

passwords = PasswordHasher()


def future(hours: float) -> str:
    return (datetime.now(timezone.utc) + timedelta(hours=hours)).isoformat()


def digest(value: str, pepper: str) -> str:
    return hmac.new(pepper.encode(), value.encode(), hashlib.sha256).hexdigest()


def email_address(value: str) -> str:
    value = value.strip().lower()
    if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", value) or len(value) > 254:
        raise HTTPException(422, "Enter a valid email address")
    return value


async def hash_password(value: str) -> str:
    if len(value) < 12 or len(value) > 256:
        raise HTTPException(422, "Password must contain 12–256 characters")
    return await asyncio.to_thread(passwords.hash, value)


async def verify_password(encoded: str, value: str) -> bool:
    try:
        return await asyncio.to_thread(passwords.verify, encoded, value)
    except (VerificationError, InvalidHashError):
        return False


@dataclass(frozen=True)
class Actor:
    user_id: str
    email: str
    role: str
    credential_id: str
    channel: str


async def issue_key(db, user: User, label: str, settings, kind="external"):
    raw = "ctg_" + secrets.token_urlsafe(32)
    key = ApiKey(user_id=user.id, label=label, digest=digest(raw, settings.api_key_pepper),
                 prefix=raw[:12], kind=kind, expires_at=future(0.05) if kind != "external" else None)
    db.add(key)
    await db.commit()
    return key, raw


async def authenticate_key(raw: str, database, settings) -> Actor:
    if not raw or len(raw) > 200:
        raise HTTPException(401, "A valid gateway API key is required")
    async with database.sessions() as db:
        key = await db.scalar(select(ApiKey).where(ApiKey.digest == digest(raw, settings.api_key_pepper)))
        if not key or key.revoked_at or (key.expires_at and key.expires_at <= now()):
            raise HTTPException(401, "Gateway key is invalid, expired or revoked")
        user = await db.get(User, key.user_id)
        if not user or not user.active:
            raise HTTPException(401, "Account is inactive")
        key.last_used = now()
        await db.commit()
        return Actor(user.id, user.email, user.role, key.id, key.kind)


async def revalidate_actor(actor: Actor, database) -> Actor:
    async with database.sessions() as db:
        key = await db.get(ApiKey, actor.credential_id)
        user = await db.get(User, actor.user_id)
        if (not key or key.revoked_at or (key.expires_at and key.expires_at <= now())
                or not user or not user.active):
            raise HTTPException(401, "Gateway key or account is no longer active")
        return Actor(user.id, user.email, user.role, key.id, key.kind)


async def current_user(request: Request) -> User:
    app = request.app
    raw = request.cookies.get("ctg_session", "")
    async with app.state.db.sessions() as db:
        session = await db.get(Session, digest(raw, app.state.settings.api_key_pepper)) if raw else None
        user = await db.get(User, session.user_id) if session and session.expires_at > now() else None
        if not user or not user.active:
            raise HTTPException(401, "Sign in to continue")
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            csrf = digest("csrf:" + raw, app.state.settings.api_key_pepper)
            supplied = request.headers.get("x-csrf-token", "")
            if not hmac.compare_digest(csrf, supplied):
                raise HTTPException(403, "CSRF token is missing or invalid")
            origin = request.headers.get("origin")
            if origin and origin.rstrip("/") != app.state.settings.public_origin.rstrip("/"):
                raise HTTPException(403, "Request origin is not permitted")
        return user


def require_admin(user: User):
    if user.role != "admin":
        raise HTTPException(403, "Admin access is required")


def validate_endpoint(url: str, settings) -> str:
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
        port = parts.port or (443 if parts.scheme == "https" else 80)
    except ValueError:
        raise HTTPException(422, "Invalid upstream URL") from None
    if (parts.scheme not in {"http", "https"} or not host or parts.username or parts.password
            or parts.query or parts.fragment or not parts.path.startswith("/")
            or "\\" in url or any(ord(c) < 33 for c in url)
            or any(segment in {".", ".."} for segment in parts.path.split("/"))):
        raise HTTPException(422, "Use an approved http(s) endpoint; credentials belong in the credential field")
    try:
        address = ipaddress.ip_address(host)
        if address.is_link_local or address.is_multicast or address.is_unspecified:
            raise HTTPException(422, "Metadata and special-purpose addresses are blocked")
    except ValueError:
        pass
    if settings.allowed_upstream_endpoints:
        try:
            approved = json.loads(settings.allowed_upstream_endpoints)
            if not isinstance(approved, list) or not all(isinstance(item, str) for item in approved):
                raise ValueError("Invalid approved endpoints")
            endpoints = set()
            for item in approved:
                target = urlsplit(item)
                if (target.scheme not in {"http", "https"} or not target.hostname or target.username or target.password
                        or target.query or target.fragment or not target.path.startswith("/") or "\\" in item
                        or any(ord(c) < 33 for c in item)
                        or any(segment in {".", ".."} for segment in target.path.split("/"))):
                    raise ValueError("Invalid approved endpoint")
                endpoints.add((target.scheme, (target.hostname or "").lower(),
                               target.port or (443 if target.scheme == "https" else 80), target.path))
        except (ValueError, TypeError):
            raise HTTPException(503, "Operator endpoint configuration is invalid") from None
        if (parts.scheme, host, port, parts.path) not in endpoints:
            raise HTTPException(422, "This exact upstream endpoint is not approved by the operator")
    else:
        # Compatibility for private development environments. Kubernetes uses exact endpoints.
        allowed = {v.strip().lower() for v in settings.allowed_upstream_hosts.split(",") if v.strip()}
        ports = {int(v) for v in settings.allowed_upstream_ports.split(",") if v.strip()}
        if host not in allowed or port not in ports or parts.path != "/mcp":
            raise HTTPException(422, "Use an operator-approved host, port and /mcp path")
    return url


def validate_credential(value: str | None, header: str):
    if header not in {"Authorization", "X-API-Key"}:
        raise HTTPException(422, "Supported credential headers are Authorization and X-API-Key")
    if value and (len(value) > 4096 or "\n" in value or "\r" in value):
        raise HTTPException(422, "Credential is invalid")
