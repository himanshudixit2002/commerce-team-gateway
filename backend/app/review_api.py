import asyncio

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, StrictBool
from sqlalchemy import func, select

from app.models import OrderReview, ReviewAction, now
from app.security import current_user, require_admin

router = APIRouter(prefix="/api/order-reviews", tags=["Order review"])


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CreateReview(Input):
    pass


class Approval(Input):
    acknowledge: StrictBool


class Simulation(Input):
    action_id: str
    role: str = "member"
    order_changed: StrictBool = False
    source_unavailable: StrictBool = False
    expired: StrictBool = False


async def visible_review(database, review_id, user):
    async with database.sessions() as db:
        review = await db.get(OrderReview, review_id)
        if not review or (user.role != "admin" and review.user_id != user.id):
            raise HTTPException(404, "Order review not found")
        return review


async def detail(database, review_id, user):
    review = await visible_review(database, review_id, user)
    async with database.sessions() as db:
        actions = (await db.scalars(select(ReviewAction).where(ReviewAction.review_id == review_id).order_by(ReviewAction.order_id.desc()))).all()
    result = {c.name: getattr(review, c.name) for c in review.__table__.columns}
    result["actions"] = [{c.name: getattr(a, c.name) for c in a.__table__.columns} for a in actions]
    return result


def rehearsal_checks(review, action, role, *, order_changed=False, source_unavailable=False, expired=False):
    """Explain recorded constraints without dispatching or changing authoritative evidence."""
    complete = (review.status == "READY" and {s.get("key") for s in review.sources} == {"woo", "handbook", "fulfillment"}
                and all(s.get("status") == "AVAILABLE" for s in review.sources))
    fresh = not expired and review.expires_at > now()
    fixed_transition = (action.snapshot.get("payment_method") == "cod" and action.snapshot.get("status") == "processing"
                        and action.target_status == "on-hold")
    checks = [
        {"key": "role", "label": "Administrator approval", "passed": role == "admin",
         "reason": "Only a currently active administrator may approve a hold."},
        {"key": "evidence", "label": "Three available evidence sources", "passed": complete and not source_unavailable,
         "reason": "Order facts, reviewed policy and fulfillment evidence must all be available."},
        {"key": "unchanged", "label": "Order and evidence remain unchanged", "passed": not order_changed,
         "reason": "Approval re-reads order, policy and fulfillment evidence and compares their fingerprints."},
        {"key": "freshness", "label": "Review is within its freshness window", "passed": fresh,
         "reason": "Expired reviews require a new read-only review."},
        {"key": "transition", "label": "Exact reviewed status change", "passed": fixed_transition,
         "reason": "This workflow permits only processing COD → on-hold; it cannot dispatch, cancel or refund."},
        {"key": "claim", "label": "Action has not already been admitted", "passed": action.status == "PROPOSED",
         "reason": "Applied, stale, blocked and uncertain actions cannot be retried from this proposal."},
    ]
    return {"can_apply": all(c["passed"] for c in checks), "checks": checks,
            "notice": "Simulation only. No tool calls or store changes.",
            "limitations": "A passing rehearsal does not authorize a write. Approval checks live facts and current permissions again."}


def service(request):
    from app.order_review import OrderReviewService
    if not hasattr(request.app.state, "order_review_service"):
        request.app.state.order_review_service = OrderReviewService(request.app.state.db, request.app.state.settings)
    return request.app.state.order_review_service


@router.get("")
async def list_reviews(request: Request, limit: int = 30, offset: int = 0, user=Depends(current_user)):
    stmt = select(OrderReview)
    if user.role != "admin":
        stmt = stmt.where(OrderReview.user_id == user.id)
    async with request.app.state.db.sessions() as db:
        total = await db.scalar(select(func.count()).select_from(stmt.subquery()))
        reviews = (await db.scalars(stmt.order_by(OrderReview.created_at.desc(), OrderReview.id.desc())
                                   .offset(max(0, offset)).limit(max(1, min(limit, 50))))).all()
    return {"items": [await detail(request.app.state.db, r.id, user) for r in reviews], "total": total}


@router.post("")
async def create_review(body: CreateReview, request: Request, user=Depends(current_user)):
    lock = request.app.state.review_locks.setdefault(user.id, asyncio.Lock())
    if lock.locked():
        raise HTTPException(409, "A review is already running for your account")
    async with lock:
        review_id = await service(request).create(user)
    return await detail(request.app.state.db, review_id, user)


@router.get("/{review_id}")
async def get_review(review_id: str, request: Request, user=Depends(current_user)):
    return await detail(request.app.state.db, review_id, user)


@router.post("/{review_id}/actions/{action_id}/approve")
async def approve_action(review_id: str, action_id: str, body: Approval, request: Request, user=Depends(current_user)):
    require_admin(user)
    if not body.acknowledge:
        raise HTTPException(400, "Explicitly acknowledge the exact order hold before approval")
    await visible_review(request.app.state.db, review_id, user)
    await service(request).approve(user, review_id, action_id)
    return await detail(request.app.state.db, review_id, user)


@router.post("/{review_id}/simulate")
async def simulate(review_id: str, body: Simulation, request: Request, user=Depends(current_user)):
    if body.role not in {"admin", "member"}:
        raise HTTPException(422, "Preview role must be admin or member")
    review = await visible_review(request.app.state.db, review_id, user)
    async with request.app.state.db.sessions() as db:
        action = await db.get(ReviewAction, body.action_id)
        if not action or action.review_id != review_id:
            raise HTTPException(404, "Review action not found")
    return rehearsal_checks(review, action, body.role, order_changed=body.order_changed,
                            source_unavailable=body.source_unavailable, expired=body.expired)
