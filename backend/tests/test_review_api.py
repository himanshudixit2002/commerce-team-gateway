from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select

from app.config import Settings
from app.db import Database
from app.models import OrderReview, ReviewAction, Session, User
from app.review_api import router
from app.security import digest, future

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
async def review_api(tmp_path, anyio_backend):
    settings = Settings(_env_file=None, app_database_url=f"sqlite+aiosqlite:///{tmp_path / 'api.db'}",
                        api_key_pepper="review-api-test-pepper" * 3, public_origin="http://review.test")
    database = Database(settings)
    await database.initialize()
    app = FastAPI()
    app.include_router(router)
    app.state.db, app.state.settings, app.state.review_locks = database, settings, {}
    users = {}
    async with database.sessions() as db:
        for role in ("admin", "member", "other"):
            user = User(email=f"{role}@example.test", role="member" if role == "other" else role, password_hash="unused")
            db.add(user)
            await db.flush()
            users[role] = user
            db.add(Session(digest=digest(f"opaque-{role}", settings.api_key_pepper), user_id=user.id, expires_at=future(1)))
        review = OrderReview(user_id=users["member"].id, email=users["member"].email, status="READY", expires_at=future(0.25),
                             scope={"orders_scanned": 1, "has_more": True, "coverage": "LATEST_PAGE"},
                             sources=[{"key": key, "status": "AVAILABLE"} for key in ("woo", "handbook", "fulfillment")])
        db.add(review)
        await db.flush()
        action = ReviewAction(review_id=review.id, order_id=42, snapshot={"id": 42, "status": "processing", "payment_method": "cod"},
                              fingerprint="a" * 64, policy_digest="b" * 64, fulfillment_digest="c" * 64,
                              reason="Manual verification needed", status="PROPOSED")
        db.add(action)
        await db.commit()
    approved = []

    class Service:
        async def approve(self, user, review_id, action_id):
            approved.append((user.id, review_id, action_id))
            return action_id

    app.state.order_review_service = Service()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=settings.public_origin) as client:
        yield SimpleNamespace(client=client, database=database, settings=settings, users=users,
                              review=review, action=action, approved=approved)
    await database.close()


def headers(system, role, *, csrf=True):
    raw = "opaque-" + role
    output = {"Cookie": "ctg_session=" + raw, "Origin": system.settings.public_origin}
    if csrf:
        output["X-CSRF-Token"] = digest("csrf:" + raw, system.settings.api_key_pepper)
    return output


async def test_review_owner_and_admin_can_read_but_other_member_cannot(review_api):
    system = review_api
    route = "/api/order-reviews/" + system.review.id
    assert (await system.client.get(route, headers=headers(system, "member"))).status_code == 200
    assert (await system.client.get(route, headers=headers(system, "admin"))).status_code == 200
    assert (await system.client.get(route, headers=headers(system, "other"))).status_code == 404
    assert (await system.client.get("/api/order-reviews", headers=headers(system, "other"))).json()["items"] == []
    assert (await system.client.get("/api/order-reviews", headers=headers(system, "admin"))).json()["total"] == 1


async def test_simulating_admin_as_member_never_grants_approval_or_dispatches(review_api):
    system = review_api
    base = "/api/order-reviews/" + system.review.id
    response = await system.client.post(base + "/simulate", json={"action_id": system.action.id, "role": "admin"}, headers=headers(system, "member"))
    assert response.status_code == 200
    assert response.json()["can_apply"] is True
    assert "No tool calls" in response.json()["notice"]
    denied = await system.client.post(base + "/actions/" + system.action.id + "/approve", json={"acknowledge": True}, headers=headers(system, "member"))
    assert denied.status_code == 403
    assert system.approved == []
    async with system.database.sessions() as db:
        assert (await db.get(ReviewAction, system.action.id)).status == "PROPOSED"


@pytest.mark.parametrize("scenario", [
    {"role": "member"}, {"role": "admin", "order_changed": True},
    {"role": "admin", "source_unavailable": True}, {"role": "admin", "expired": True},
])
async def test_rehearsal_explains_each_block_without_modifying_any_record(review_api, scenario):
    system = review_api
    body = {"action_id": system.action.id, **scenario}
    response = await system.client.post("/api/order-reviews/" + system.review.id + "/simulate", json=body, headers=headers(system, "member"))
    assert response.status_code == 200
    result = response.json()
    assert not result["can_apply"]
    assert any(not c["passed"] for c in result["checks"])
    assert system.approved == []
    async with system.database.sessions() as db:
        assert (await db.scalar(select(ReviewAction))).fingerprint == "a" * 64


async def test_approval_requires_csrf_acknowledgement_and_rejects_arbitrary_targets(review_api):
    system = review_api
    route = "/api/order-reviews/" + system.review.id + "/actions/" + system.action.id + "/approve"
    assert (await system.client.post(route, json={"acknowledge": True}, headers=headers(system, "admin", csrf=False))).status_code == 403
    assert (await system.client.post(route, json={"acknowledge": False}, headers=headers(system, "admin"))).status_code == 400
    for body in ({"acknowledge": True, "order_id": 999}, {"acknowledge": True, "target_status": "completed"},
                 {"acknowledge": True, "role": "admin"}, {"acknowledge": "true"}):
        assert (await system.client.post(route, json=body, headers=headers(system, "admin"))).status_code == 422
    assert system.approved == []
    assert (await system.client.post(route, json={"acknowledge": True}, headers=headers(system, "admin"))).status_code == 200
    assert system.approved == [(system.users["admin"].id, system.review.id, system.action.id)]


async def test_expired_record_blocks_even_a_favorable_rehearsal(review_api):
    system = review_api
    async with system.database.sessions() as db:
        review = await db.get(OrderReview, system.review.id)
        review.expires_at = future(-1)
        await db.commit()
    response = await system.client.post("/api/order-reviews/" + system.review.id + "/simulate",
                                        json={"action_id": system.action.id, "role": "admin"}, headers=headers(system, "admin"))
    assert not response.json()["can_apply"]
    assert not next(c for c in response.json()["checks"] if c["key"] == "freshness")["passed"]
