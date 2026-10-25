"""Evidence-backed COD review through the gateway, with one deliberate fixed action.

The durable action claim prevents duplicate approval dispatches. Fresh Woo reads
are not a transaction with Woo's PUT; another store actor can still race this check.
"""

import asyncio
import hashlib
import json
import logging
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, StrictStr
from sqlalchemy import select, update

from app.gateway import mcp_client
from app.models import ApiKey, AuditCall, OrderReview, ReviewAction, Upstream, User, now, uid
from app.security import issue_key
from app.upstreams.merchant import OrderSummary
from app.upstreams.woocommerce import parse_aware_date

log = logging.getLogger("commerce.order_review")
MAX_ORDERS = 8
REVIEW_MINUTES = 15
COD_RULE = {
    "order_status": "processing", "payment_method": "cod", "target_status": "on-hold",
    "requires_admin": True, "requires_manual_verification": True, "allows_dispatch": False,
    "allows_refund": False, "fixture_stock_is_live": False,
}
REQUIRED_TOOLS = {
    "woo": {"woo__list_orders", "woo__get_order", "woo__update_order_status"},
    "handbook": {"handbook__get_policy"}, "fulfillment": {"fulfillment__check_fulfillment"},
}


def canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def evidence_digest(value: Any) -> str:
    return hashlib.sha256(canonical(value).encode()).hexdigest()


class Checked(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Policy(Checked):
    id: StrictStr
    title: StrictStr = Field(max_length=200)
    tags: list[StrictStr] = Field(max_length=20)
    text: StrictStr = Field(max_length=2000)
    requires_human_review: StrictBool
    rule: dict


class PolicyEvidence(Checked):
    version: StrictStr = Field(min_length=1, max_length=100)
    source: StrictStr = Field(max_length=200)
    demo_data: StrictBool
    policy: Policy


class StockCheck(Checked):
    sku: StrictStr = Field(max_length=100)
    requested: StrictInt = Field(ge=1)
    demo_available: StrictInt | None = Field(ge=0)
    sufficient: StrictBool


class FulfillmentEvidence(Checked):
    version: StrictStr = Field(min_length=1, max_length=100)
    source: StrictStr = Field(max_length=200)
    demo_data: StrictBool
    order_id: StrictInt = Field(ge=1)
    eligible_for_manual_review: StrictBool
    checks: list[StockCheck] = Field(max_length=100)
    blocking_reasons: list[StrictStr] = Field(max_length=100)
    next_steps: list[StrictStr] = Field(max_length=10)
    side_effects: StrictStr = Field(max_length=500)


class SourceFailure(Exception):
    def __init__(self, message="Source evidence could not be verified", audit_ids=None, uncertain=False):
        super().__init__(message)
        self.audit_ids = audit_ids or []
        self.uncertain = uncertain


def checked_policy(payload):
    evidence = PolicyEvidence.model_validate(payload).model_dump()
    policy = evidence["policy"]
    if (not evidence["demo_data"] or policy["id"] != "cod-review" or not policy["requires_human_review"]
            or canonical(policy["rule"]) != canonical(COD_RULE)):
        raise SourceFailure("Merchant policy does not authorize the reviewed fixed COD hold rule")
    return evidence


def checked_fulfillment(payload, order_id):
    evidence = FulfillmentEvidence.model_validate(payload).model_dump()
    if not evidence["demo_data"] or evidence["order_id"] != order_id:
        raise SourceFailure("Fulfillment evidence is not the expected demonstration order evidence")
    return evidence


def checked_order(payload):
    snapshot = OrderSummary.model_validate(payload).model_dump()
    if not snapshot["currency"] or not snapshot["total"]:
        raise SourceFailure("Order summary lacks currency or total")
    if snapshot["date_modified_gmt"]:
        datetime.fromisoformat(snapshot["date_modified_gmt"].replace("Z", "+00:00"))
    return snapshot


def gmt_timestamp(value):
    if not isinstance(value, str) or not value:
        raise SourceFailure("Order creation timestamp is missing")
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


class OrderReviewService:
    def __init__(self, database, settings):
        self.db, self.settings = database, settings
        self.order_locks = {}

    async def _user(self, user, *, admin=False):
        async with self.db.sessions() as db:
            current = await db.get(User, user.id)
            if not current or not current.active:
                raise HTTPException(401, "Account is no longer active")
            if admin and current.role != "admin":
                raise HTTPException(403, "Only a current administrator can approve a store action")
            return current

    @asynccontextmanager
    async def _client(self, user):
        current = await self._user(user)
        async with self.db.sessions() as db:
            key, raw = await issue_key(db, current, "Short-lived order review delegation", self.settings, kind="review")
            # Enforce the TTL here as well, independent of the shared key helper.
            key.expires_at = (datetime.now(UTC) + timedelta(minutes=3)).isoformat()
            await db.commit()
        try:
            async with mcp_client(self.settings.gateway_internal_url, {"Authorization": "Bearer " + raw}, self.settings.call_timeout) as client:
                yield client
        finally:
            try:
                async with self.db.sessions() as db:
                    await db.execute(update(ApiKey).where(ApiKey.id == key.id).values(revoked_at=now()))
                    await db.commit()
            except Exception:
                log.warning("Order review delegation cleanup deferred; bounded expiry remains enforced")

    async def _sources(self):
        async with self.db.sessions() as db:
            servers = (await db.scalars(select(Upstream).where(Upstream.slug.in_(REQUIRED_TOOLS)))).all()
            indexed = {server.slug: server for server in servers}
            sources = []
            for key in REQUIRED_TOOLS:
                server = indexed.get(key)
                valid = bool(server and server.enabled and not server.deleted)
                if valid:
                    names = {tool["exposed_name"] for tool in server.tools}
                    valid = REQUIRED_TOOLS[key] <= names
                sources.append({"key": key, "name": server.name if server else key, "status": "UNAVAILABLE",
                                "version": None, "checked_at": now(), "audit_ids": [],
                                "server_id": server.id if server else None,
                                "config_version": server.config_version if server else None,
                                "catalog_version": server.catalog_version if server else None,
                                "demo_data": key != "woo", "error": None if valid else "Source or required tools are missing or disabled"})
            return sources

    async def _bindings_match(self, original):
        fresh = await self._sources()
        old = {source["key"]: source for source in original}
        for source in fresh:
            previous = old.get(source["key"])
            if source["error"] or not previous or any(source[field] != previous.get(field) for field in ("server_id", "config_version", "catalog_version")):
                return False
        return True

    async def _call(self, client, name, args, user, sources):
        source = next(source for source in sources if source["key"] == name.split("__", 1)[0])
        if source["error"]:
            raise SourceFailure(source["error"])
        try:
            result = await client.call_tool(name, args)
        except Exception as exc:
            source.update(status="UNAVAILABLE", checked_at=now(), error="Gateway could not retrieve this source")
            raise SourceFailure(source["error"], uncertain=True) from exc
        audit_id = (result.meta or {}).get("commerce/audit_id")
        ids = [audit_id] if isinstance(audit_id, str) else []
        source["audit_ids"] = list(dict.fromkeys(source["audit_ids"] + ids))
        source["checked_at"] = now()
        if ids:
            async with self.db.sessions() as db:
                audit = await db.get(AuditCall, audit_id)
                durable = bool(audit and audit.user_id == user.id and audit.server_id == source["server_id"]
                               and audit.tool_name == name.split("__", 1)[1] and audit.finished_at and audit.outcome == "SUCCESS")
        else:
            durable = False
        if result.is_error or not durable or not isinstance(result.structured_content, dict):
            source.update(status="UNAVAILABLE", error="Tool failed or its execution evidence could not be verified")
            raise SourceFailure(source["error"], ids, uncertain=not durable or (result.meta or {}).get("commerce/outcome") in {"UNKNOWN", "UPSTREAM_TIMEOUT", "UPSTREAM_UNREACHABLE"})
        source.update(status="AVAILABLE", error=None)
        return result.structured_content, ids

    async def create(self, user):
        user = await self._user(user)
        sources = await self._sources()
        review = OrderReview(user_id=user.id, email=user.email, status="INCOMPLETE", sources=sources,
                             expires_at=(datetime.now(UTC) + timedelta(minutes=REVIEW_MINUTES)).isoformat())
        async with self.db.sessions() as db:
            db.add(review)
            await db.commit()
        warnings, actions, orders, policy, listing = [], [], [], None, None
        try:
            async with asyncio.timeout(60), self._client(user) as client:
                catalog = {tool.name for tool in (await client.list_tools()).tools}
                for source in sources:
                    reads = REQUIRED_TOOLS[source["key"]] - {"woo__update_order_status"}
                    if not reads <= catalog:
                        source.update(status="UNAVAILABLE", error="Current user cannot discover all required source read tools")
                try:
                    listing, _ = await self._call(client, "woo__list_orders", {"today": True, "page": 1, "per_page": MAX_ORDERS}, user, sources)
                    items = listing["items"]
                    if (not isinstance(items, list) or len(items) > MAX_ORDERS or listing["page"] != 1 or listing["per_page"] != MAX_ORDERS
                            or type(listing["page"]) is not int or type(listing["per_page"]) is not int
                            or type(listing["total"]) is not int or listing["total"] < 0
                            or type(listing["total_pages"]) is not int or listing["total_pages"] < 0 or type(listing["has_more"]) is not bool):
                        raise SourceFailure("WooCommerce returned an invalid bounded page")
                    orders = [checked_order(item) for item in items]
                    if len({order["id"] for order in orders}) != len(orders):
                        raise SourceFailure("WooCommerce returned duplicate order identities")
                    date_range = listing["date_range"]
                    if not all(isinstance(date_range.get(key), str) and date_range[key] for key in ("start_inclusive", "end_exclusive", "store_timezone")):
                        raise SourceFailure("Store-calendar range is missing")
                    ZoneInfo(date_range["store_timezone"])
                    range_start, range_end = parse_aware_date(date_range["start_inclusive"]), parse_aware_date(date_range["end_exclusive"])
                    if range_start >= range_end:
                        raise SourceFailure("Store-calendar window is invalid")
                    if any(not range_start <= gmt_timestamp(order["date_created_gmt"]) < range_end for order in orders):
                        raise SourceFailure("An order lies outside the reported half-open store-calendar range")
                    sources[0]["version"] = "wc/v3"
                except Exception:
                    orders = []
                    sources[0].update(status="UNAVAILABLE", error="Live bounded order page or date window could not be verified")
                try:
                    payload, _ = await self._call(client, "handbook__get_policy", {"policy_id": "cod-review"}, user, sources)
                    policy = checked_policy(payload)
                    sources[1]["version"] = policy["version"]
                except Exception:
                    sources[1].update(status="UNAVAILABLE", error="Reviewed merchant COD policy could not be verified")
                slots = asyncio.Semaphore(4)

                async def prepare(snapshot):
                    if snapshot["payment_method"] != "cod" or snapshot["status"] != "processing":
                        return {**snapshot, "review_reason": "Outside this workflow: only processing cash-on-delivery orders are candidates", "action_id": None}
                    blockers, fulfillment, ids = [], None, []
                    if not snapshot["date_modified_gmt"]:
                        blockers.append("Store revision timestamp is missing")
                    if policy is None:
                        blockers.append("Reviewed merchant policy is unavailable")
                    try:
                        async with slots:
                            payload, ids = await self._call(client, "fulfillment__check_fulfillment", {"order_summary": snapshot}, user, sources)
                        fulfillment = checked_fulfillment(payload, snapshot["id"])
                        sources[2]["version"] = fulfillment["version"]
                    except Exception:
                        sources[2].update(status="UNAVAILABLE", error="Independent demonstration fulfillment evidence could not be verified")
                        blockers.append("Fulfillment evidence is unavailable or malformed")
                    reason = "Verify cash-on-delivery acceptance, live stock and the delivery address before dispatch. An administrator may deliberately place this order on hold pending verification."
                    action = ReviewAction(id=uid(), review_id=review.id, order_id=snapshot["id"], snapshot=snapshot,
                                          fingerprint=evidence_digest(snapshot), policy_digest=evidence_digest(policy) if policy else "",
                                          fulfillment_digest=evidence_digest(fulfillment) if fulfillment else "",
                                          status="BLOCKED" if blockers else "PROPOSED", reason=reason, blockers=blockers,
                                          evidence={"policy": policy, "fulfillment": fulfillment, "demo_data": True,
                                                    "stock_conclusion": "Live stock has not been verified; fixture availability is not live stock"},
                                          audit_ids=list(dict.fromkeys(sources[0]["audit_ids"] + sources[1]["audit_ids"] + ids)))
                    actions.append(action)
                    return {**snapshot, "review_reason": reason, "action_id": action.id}

                cards = await asyncio.gather(*(prepare(snapshot) for snapshot in orders))
                unavailable = [source["key"] for source in sources if source["status"] != "AVAILABLE" and source["key"] != "fulfillment"]
                if actions and sources[2]["status"] != "AVAILABLE":
                    unavailable.append("fulfillment")
                if unavailable:
                    for action in actions:
                        action.status = "BLOCKED"
                        action.blockers = list(dict.fromkeys(action.blockers + ["Required source evidence is unavailable: " + ", ".join(unavailable)]))
                if not await self._bindings_match(sources):
                    warnings.append("Source bindings changed while the review was being prepared")
                    for action in actions:
                        action.status = "BLOCKED"
                        action.blockers = action.blockers + ["Source bindings changed during review"]
                review.scope = {"orders": cards, "store_timezone": (listing or {}).get("date_range", {}).get("store_timezone"),
                                "start_inclusive": (listing or {}).get("date_range", {}).get("start_inclusive"),
                                "end_exclusive": (listing or {}).get("date_range", {}).get("end_exclusive"),
                                "reported_total": (listing or {}).get("total"), "total_pages": (listing or {}).get("total_pages"),
                                "has_more": (listing or {}).get("has_more", False), "page": 1, "per_page": MAX_ORDERS,
                                "orders_scanned": len(orders), "coverage": "LATEST_PAGE"}
        except Exception:
            warnings.append("Review deadline or gateway availability prevented complete evidence collection")
            for action in actions:
                action.status = "BLOCKED"
                action.blockers = action.blockers + ["Evidence collection did not complete"]
        if review.scope.get("has_more"):
            warnings.append("Only the latest eight-order page was reviewed; more orders exist")
        warnings.append("Fulfillment stock and merchant policy are versioned demonstration fixtures; customer address and payment acceptance require manual verification")
        if sources[2]["status"] == "UNAVAILABLE" and not any(order["payment_method"] == "cod" and order["status"] == "processing" for order in orders):
            sources[2].update(status="NOT_NEEDED", error=None, version=None, checked_at=now())
        review.sources, review.warnings, review.updated_at = sources, warnings, now()
        review.status = "READY" if all(source["status"] in {"AVAILABLE", "NOT_NEEDED"} for source in sources) and all(action.status == "PROPOSED" for action in actions) else "INCOMPLETE"
        async with self.db.sessions() as db:
            persisted = await db.get(OrderReview, review.id)
            persisted.scope, persisted.sources, persisted.warnings = review.scope, sources, warnings
            persisted.status, persisted.updated_at = review.status, review.updated_at
            db.add_all(actions)
            await db.commit()
        return review.id

    async def _finish(self, action_id, status, *, reason=None, blockers=None, result=None, audit_ids=None, expected_status=None):
        async with self.db.sessions() as db:
            action = await db.get(ReviewAction, action_id)
            values = {"status": status, "finished_at": now()}
            if reason:
                values["reason"] = reason
            if blockers is not None:
                values["blockers"] = blockers
            if result is not None:
                values["result"] = result
            if audit_ids:
                values["audit_ids"] = list(dict.fromkeys(action.audit_ids + audit_ids))
            query = update(ReviewAction).where(ReviewAction.id == action_id)
            if expected_status:
                query = query.where(ReviewAction.status == expected_status)
            changed = await db.execute(query.values(**values))
            if changed.rowcount:
                await db.execute(update(OrderReview).where(OrderReview.id == action.review_id).values(updated_at=now()))
            await db.commit()
            return changed.rowcount == 1

    async def approve(self, user, review_id, action_id):
        await self._user(user, admin=True)
        async with self.db.sessions() as db:
            action = await db.get(ReviewAction, action_id)
            if not action or action.review_id != review_id:
                raise HTTPException(404, "Review action not found")
            order_id = action.order_id
        lock = self.order_locks.setdefault(order_id, asyncio.Lock())
        if lock.locked():
            raise HTTPException(409, "Another approval for this store order is in flight")
        async with lock:
            return await self._approve_locked(user, review_id, action_id)

    async def _approve_locked(self, user, review_id, action_id):
        user = await self._user(user, admin=True)
        async with self.db.sessions() as db:
            review, action = await db.get(OrderReview, review_id), await db.get(ReviewAction, action_id)
            if not review or not action or action.review_id != review.id:
                raise HTTPException(404, "Review action not found")
            if action.status == "APPLIED":
                return action.id
            if action.status in {"APPLYING", "UNKNOWN"}:
                raise HTTPException(409, "Execution may already be in flight; inspect the store and audit before retrying")
            if action.status != "PROPOSED":
                raise HTTPException(409, "This action cannot be approved; create a fresh review")
            original_complete = (review.status == "READY" and {s.get("key") for s in review.sources} == set(REQUIRED_TOOLS)
                                 and all(s.get("status") == "AVAILABLE" for s in review.sources))
            uncertain = await db.scalar(select(ReviewAction.id).where(ReviewAction.order_id == action.order_id,
                                                                     ReviewAction.id != action.id,
                                                                     ReviewAction.status.in_(("APPLYING", "UNKNOWN"))).limit(1))
        if not original_complete:
            await self._finish(action.id, "BLOCKED", blockers=["The saved review has incomplete source evidence; prepare a fresh review"],
                               expected_status="PROPOSED")
            raise HTTPException(409, "Saved evidence is incomplete; create a fresh review")
        if uncertain:
            await self._finish(action.id, "BLOCKED", blockers=["Another review has an in-flight or uncertain action for this order; an operator must inspect it"], expected_status="PROPOSED")
            raise HTTPException(409, "Another execution for this order is uncertain; inspect the store and audit first")
        if review.expires_at <= now() or review.created_at < (datetime.now(UTC) - timedelta(minutes=REVIEW_MINUTES)).isoformat():
            await self._finish(action.id, "EXPIRED", blockers=["The fifteen-minute review window expired"], expected_status="PROPOSED")
            raise HTTPException(409, "Review expired; create a fresh review")
        if action.target_status != "on-hold" or action.snapshot.get("id") != action.order_id:
            await self._finish(action.id, "BLOCKED", blockers=["Stored action does not match the fixed reviewed operation"], expected_status="PROPOSED")
            raise HTTPException(409, "Stored action could not be verified")
        if not await self._bindings_match(review.sources):
            await self._finish(action.id, "STALE", blockers=["Source configuration, catalog or enabled state changed"], expected_status="PROPOSED")
            raise HTTPException(409, "Source changed; create a fresh review")
        sources, ids, claimed = await self._sources(), [], False
        try:
            async with asyncio.timeout(60), self._client(user) as client:
                names = {tool.name for tool in (await client.list_tools()).tools}
                if not set.union(*REQUIRED_TOOLS.values()) <= names:
                    raise SourceFailure("Current administrator cannot discover every required read/write tool")
                payload, call_ids = await self._call(client, "woo__get_order", {"order_id": action.order_id}, user, sources)
                ids += call_ids
                snapshot = checked_order(payload)
                payload, call_ids = await self._call(client, "handbook__get_policy", {"policy_id": "cod-review"}, user, sources)
                ids += call_ids
                policy = checked_policy(payload)
                payload, call_ids = await self._call(client, "fulfillment__check_fulfillment", {"order_summary": snapshot}, user, sources)
                ids += call_ids
                fulfillment = checked_fulfillment(payload, action.order_id)
                changes = []
                if snapshot["id"] != action.order_id or evidence_digest(snapshot) != action.fingerprint:
                    changes.append("WooCommerce order changed after this review")
                if snapshot["status"] != "processing" or snapshot["payment_method"] != "cod":
                    changes.append("Order no longer matches the processing COD rule")
                if evidence_digest(policy) != action.policy_digest:
                    changes.append("Merchant policy content changed after this review")
                if evidence_digest(fulfillment) != action.fulfillment_digest:
                    changes.append("Fulfillment evidence changed after this review")
                if not await self._bindings_match(review.sources):
                    changes.append("Required source configuration or catalog changed")
                if changes:
                    await self._finish(action.id, "STALE", blockers=changes, result={"verification": {"checked_at": now(), "changes": changes}},
                                       audit_ids=ids, expected_status="PROPOSED")
                    raise HTTPException(409, "Evidence changed; create a fresh review")
                user = await self._user(user, admin=True)
                async with self.db.sessions() as db:
                    current_review = await db.get(OrderReview, review.id)
                    expired = (not current_review or current_review.expires_at <= now()
                               or current_review.created_at < (datetime.now(UTC) - timedelta(minutes=REVIEW_MINUTES)).isoformat())
                if expired:
                    await self._finish(action.id, "EXPIRED", blockers=["Review expired during fresh verification"], audit_ids=ids, expected_status="PROPOSED")
                    raise HTTPException(409, "Review expired; create a fresh review")
                async with self.db.sessions() as db:
                    live_review = select(OrderReview.id).where(OrderReview.id == review.id, OrderReview.expires_at > now(),
                                                              OrderReview.created_at >= (datetime.now(UTC) - timedelta(minutes=REVIEW_MINUTES)).isoformat()).exists()
                    claim = await db.execute(update(ReviewAction).where(ReviewAction.id == action.id, ReviewAction.status == "PROPOSED", live_review)
                                             .values(status="APPLYING", approved_by=user.id, approved_email=user.email, approved_at=now(),
                                                     audit_ids=list(dict.fromkeys(action.audit_ids + ids))))
                    await db.commit()
                    claimed = claim.rowcount == 1
                if not claimed:
                    raise HTTPException(409, "Another approval already claimed this action")
                if not await self._bindings_match(review.sources):
                    await self._finish(action.id, "STALE", blockers=["Source bindings changed after the action claim"], audit_ids=ids, expected_status="APPLYING")
                    raise HTTPException(409, "Source changed before dispatch; create a fresh review")
                # Never take target/order/tool from the approval request or source prose.
                payload, call_ids = await self._call(client, "woo__update_order_status", {"order_id": action.order_id, "status": "on-hold"}, user, sources)
                ids += call_ids
                written = checked_order(payload)
                if written["id"] != action.order_id or written["status"] != "on-hold":
                    raise SourceFailure("Store returned an unexpected write result", uncertain=True)
                finalized = await self._finish(action.id, "APPLIED", result=written, audit_ids=ids, expected_status="APPLYING")
                if not finalized:
                    raise SourceFailure("Write result could not finalize its durable action claim", uncertain=True)
                return action.id
        except HTTPException:
            raise
        except asyncio.CancelledError:
            if claimed:
                try:
                    await asyncio.shield(self._finish(action.id, "UNKNOWN", reason="Approval interrupted; inspect store and audit before retrying", audit_ids=ids, expected_status="APPLYING"))
                except Exception:
                    pass
            raise
        except Exception as exc:
            ids += getattr(exc, "audit_ids", [])
            status = "UNKNOWN" if claimed else "BLOCKED"
            failures = [f"{source['name']}: {source['error']}" for source in sources if source.get("error")]
            if not failures:
                failures = [str(exc) if isinstance(exc, SourceFailure) else "Fresh verification could not complete"]
            try:
                await self._finish(action.id, status, reason="Write outcome is uncertain; inspect store and audit before retrying" if claimed else
                                   "Fresh source evidence could not be verified; no write was dispatched", blockers=failures,
                                   result={"verification": {"checked_at": now(), "failures": failures, "write_admitted": claimed}}, audit_ids=ids,
                                   expected_status="APPLYING" if claimed else "PROPOSED")
            except Exception:
                # APPLYING survives and startup reconciles it to UNKNOWN.
                pass
            raise HTTPException(409, "Execution outcome is uncertain; inspect the store" if claimed else "Evidence unavailable; create a fresh review") from None
