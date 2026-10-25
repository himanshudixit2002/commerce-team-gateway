import httpx
import pytest

from app.config import Settings
from app.db import Database
from app.main import create_app
from app.models import AuditCall, OrderReview, ReviewAction, User
from app.security import future

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


async def test_real_app_startup_preserves_interrupted_review_as_unknown(tmp_path):
    settings = Settings(_env_file=None, app_database_url=f"sqlite+aiosqlite:///{tmp_path / 'recovery.db'}",
                        api_key_pepper="recovery-test-pepper" * 3, credential_directory=str(tmp_path / "credentials"),
                        refresh_seconds=100)
    database = Database(settings)
    await database.initialize()
    async with database.sessions() as db:
        user = User(email="recovery@example.test", password_hash="not-used", role="admin")
        db.add(user)
        await db.flush()
        review = OrderReview(user_id=user.id, email=user.email, status="READY", expires_at=future(0.25))
        db.add(review)
        await db.flush()
        action = ReviewAction(review_id=review.id, order_id=42, snapshot={"id": 42, "status": "processing", "payment_method": "cod"},
                              fingerprint="a" * 64, policy_digest="b" * 64, fulfillment_digest="c" * 64,
                              reason="Admitted before simulated process loss", status="APPLYING", approved_by=user.id)
        audit = AuditCall(user_id=user.id, email=user.email, credential_id="opaque-id", channel="review",
                          tool_name="update_order_status", exposed_name="woo__update_order_status", outcome="STARTED")
        db.add_all([action, audit])
        await db.commit()
    await database.close()
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as client:
            assert (await client.get("/health/ready")).status_code == 200
        async with app.state.db.sessions() as db:
            recovered_action = await db.get(ReviewAction, action.id)
            recovered_audit = await db.get(AuditCall, audit.id)
            assert recovered_action.status == "UNKNOWN"
            assert recovered_action.approved_by == user.id
            assert recovered_action.finished_at and recovered_action.blockers
            assert recovered_audit.outcome == "UNKNOWN" and recovered_audit.finished_at
            assert "uncertain" in recovered_audit.error
