"""Two independent merchant sources with explicitly labeled versioned demo data."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pydantic import Field, StrictInt, StrictStr

from .woocommerce import AdapterError, ToolInput

DATA_DIR = Path(__file__).parent / "data"


class SearchInput(ToolInput):
    query: StrictStr = Field(min_length=1, max_length=200)
    limit: StrictInt = Field(default=5, ge=1, le=20)


class PolicyInput(ToolInput):
    policy_id: StrictStr = Field(min_length=1, max_length=100)


class OrderLine(ToolInput):
    product_id: StrictInt = Field(default=0, ge=0)
    name: StrictStr = Field(default="", max_length=300)
    sku: StrictStr = Field(max_length=100)
    quantity: StrictInt = Field(ge=1, le=10_000)
    total: StrictStr = Field(default="", max_length=30)


class OrderSummary(ToolInput):
    id: StrictInt = Field(ge=1)
    status: StrictStr = Field(max_length=30)
    currency: StrictStr = Field(default="", max_length=3)
    total: StrictStr = Field(default="", max_length=30)
    payment_method: StrictStr = Field(default="", max_length=50)
    date_created: StrictStr = Field(default="", max_length=40)
    date_created_gmt: StrictStr = Field(default="", max_length=40)
    date_modified_gmt: StrictStr = Field(default="", max_length=40)
    line_items: list[OrderLine] = Field(min_length=1, max_length=100)


class FulfillmentInput(ToolInput):
    order_summary: OrderSummary = Field(description="Minimal summary from WooCommerce get_order/list_orders; omit all customer addresses and contact details.")


def _read_fixture(name: str) -> dict[str, Any]:
    with (DATA_DIR / name).open(encoding="utf-8") as fixture:
        return json.load(fixture)


def _matches(query: str, parts: list[str]) -> bool:
    terms = query.casefold().split()
    text = " ".join(parts).casefold()
    return bool(terms) and all(term in text for term in terms)


class HandbookAdapter:
    def __init__(self) -> None:
        self.data = _read_fixture("handbook.v1.json")

    def _metadata(self) -> dict[str, Any]:
        return {key: self.data[key] for key in ("version", "source", "demo_data")}

    async def search(self, args: SearchInput) -> dict[str, Any]:
        matches = [policy for policy in self.data["policies"]
                   if _matches(args.query, [policy["title"], policy["text"], *policy["tags"]])]
        matches.sort(key=lambda policy: policy["id"] != args.query.casefold().strip())
        return {**self._metadata(), "items": matches[:args.limit], "total_matches": len(matches)}

    async def get_policy(self, args: PolicyInput) -> dict[str, Any]:
        policy = next((policy for policy in self.data["policies"] if policy["id"] == args.policy_id), None)
        if policy is None:
            raise AdapterError("not_found", "Handbook policy was not found")
        return {**self._metadata(), "policy": policy}

    async def ready(self) -> bool:
        return bool(self.data["policies"])

    async def close(self) -> None:
        pass


class FulfillmentAdapter:
    def __init__(self) -> None:
        self.data = _read_fixture("fulfillment.v1.json")
        self.inventory = {item["sku"]: item for item in self.data["inventory"]}

    def _metadata(self) -> dict[str, Any]:
        return {key: self.data[key] for key in ("version", "source", "demo_data")}

    async def search(self, args: SearchInput) -> dict[str, Any]:
        matches = [item for item in self.data["inventory"] if _matches(args.query, [item["name"], item["sku"], item["location"]])]
        return {**self._metadata(), "items": matches[:args.limit], "total_matches": len(matches), "dispatch_rule": self.data["dispatch_rule"]}

    async def check_fulfillment(self, args: FulfillmentInput) -> dict[str, Any]:
        order = args.order_summary
        # Combine duplicate SKU lines so splitting a quantity cannot bypass stock checks.
        requested: dict[str, int] = {}
        for line in order.line_items:
            requested[line.sku] = requested.get(line.sku, 0) + line.quantity
        checks = []
        reasons = []
        for sku, quantity in requested.items():
            stock = self.inventory.get(sku)
            available = stock["available"] if stock else None
            enough = available is not None and quantity <= available
            checks.append({"sku": sku, "requested": quantity, "demo_available": available, "sufficient": enough})
            if stock is None:
                reasons.append(f"SKU {sku or '(empty)'} is absent from demonstration inventory; verify live stock manually")
            elif not enough:
                reasons.append(f"Insufficient demonstration inventory for SKU {sku}")
        if order.status != "processing":
            reasons.append("Only processing orders pass the demonstration dispatch-state check")
        return {
            **self._metadata(), "order_id": order.id, "eligible_for_manual_review": not reasons,
            "checks": checks, "blocking_reasons": reasons,
            "next_steps": ["Verify live stock", "Verify payment or cash-on-delivery acceptance", "Verify the shipping address in WooCommerce admin"],
            "side_effects": "None: stock was not reserved and the order was not dispatched or modified.",
        }

    async def ready(self) -> bool:
        return bool(self.inventory)

    async def close(self) -> None:
        pass
