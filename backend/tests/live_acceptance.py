"""Opt-in live acceptance runner; never collected by pytest and never mocks a store/LLM.

Run with the repository .venv. Credentials are read from a private JSON file, and
only non-sensitive evidence is written. --checkout uses the public Woo Store API
customer cart/COD flow; it is explicitly not evidence of manual browser checkout.
--resume-evidence verifies previously created store objects after pod replacement.
The runner only uses the configured HTTP ingress; it never changes Kubernetes state.
"""

import argparse
import asyncio
import json
import logging
import os
import secrets
import sys
import time
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client


class AcceptanceError(Exception):
    pass


def require(condition, message):
    if not condition:
        raise AcceptanceError(message)


def safe_failure(exc):
    if isinstance(exc, AcceptanceError):
        return str(exc)
    if isinstance(exc, BaseExceptionGroup):
        return "; ".join(safe_failure(child) for child in exc.exceptions[:5])
    return type(exc).__name__


def save_private(path, payload):
    Path(path).parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(path, os.O_CREAT | os.O_TRUNC | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "w") as destination:
        json.dump(payload, destination, indent=2)


class LiveAcceptance:
    def __init__(self, args):
        self.args = args
        self.evidence = {"started_at": datetime.now(UTC).isoformat(), "ingress_host": args.host,
                         "checks": [], "limitations": ["No live LLM/provider claim", "Guest Store API checkout is not a manual browser checkout"]}
        self.stage = "startup"
        self.admin_csrf = self.member_csrf = ""
        self.admin_key_id = None

    def passed(self, name, **details):
        self.evidence["checks"].append({"name": name, "passed": True, **details})
        print("PASS " + name, flush=True)
        save_private(self.args.evidence, self.evidence)

    async def api(self, client, method, path, *, body=None, csrf=None, status=200):
        response = await client.request(method, path, json=body,
                                        headers={"X-CSRF-Token": csrf} if csrf else {})
        require(response.status_code == status, f"{method} {path} returned HTTP {response.status_code}, expected {status}")
        return response.json()

    @asynccontextmanager
    async def mcp(self, key, mode="auto"):
        async with httpx2.AsyncClient(headers={"Host": self.args.host, "Authorization": "Bearer " + key},
                                     timeout=httpx2.Timeout(12, connect=3), trust_env=False, follow_redirects=False) as wire:
            async with Client(streamable_http_client(self.args.origin.rstrip("/") + "/mcp", http_client=wire),
                              mode=mode, cache=None, read_timeout_seconds=12) as client:
                yield client

    async def call(self, client, name, arguments, *, should_error=False, actor=None):
        result = await client.call_tool(name, arguments)
        require(result.is_error == should_error, f"Unexpected tool outcome for {name}")
        audit_id = (result.meta or {}).get("commerce/audit_id")
        require(bool(audit_id), f"Missing execution audit reference for {name}")
        if actor:
            audit = await self.api(self.admin, "GET", "/api/audit/" + audit_id)
            require(audit["user_id"] == actor["id"], f"Wrong audit attribution for {name}")
            require(audit["outcome"] != "STARTED" and audit["finished_at"], f"Audit was not finalized for {name}")
        return result, audit_id

    async def await_ready(self):
        deadline = time.monotonic() + self.args.wait_seconds
        while time.monotonic() < deadline:
            try:
                # Ingress exposes /api and /mcp; /health is a pod-only route.
                # A deliberate anonymous /api/me must reach the real backend.
                response = await self.admin.get("/api/me")
                if response.status_code == 401 and isinstance(response.json().get("detail"), str):
                    return
            except httpx.HTTPError:
                pass
            await asyncio.sleep(2)
        raise AcceptanceError("Gateway readiness deadline exceeded")

    async def await_catalog(self):
        deadline = time.monotonic() + self.args.wait_seconds
        while time.monotonic() < deadline:
            servers = await self.api(self.admin, "GET", "/api/servers")
            if len(servers) >= 3 and all(server["status"] == "Connected" and server["tools"] for server in servers):
                return servers
            await asyncio.sleep(2)
        raise AcceptanceError("Three upstreams did not reach Connected with discovered tools")

    async def checkout(self, product_id):
        async with httpx.AsyncClient(base_url=self.args.origin, headers={"Host": self.args.store_host},
                                     timeout=20, follow_redirects=False, trust_env=False) as shopper:
            cart = await shopper.get("/wp-json/wc/store/v1/cart")
            require(cart.status_code == 200, "Public customer cart could not be opened")
            cart_token = cart.headers.get("Cart-Token")
            nonce = cart.headers.get("Nonce")
            require(bool(cart_token or nonce), "Public cart did not issue its cart/nonce token")
            auth = {"Cart-Token": cart_token} if cart_token else {"Nonce": nonce}
            add = await shopper.post("/wp-json/wc/store/v1/cart/add-item", headers=auth, json={"id": product_id, "quantity": 1})
            require(add.status_code in (200, 201), f"Public cart failed to add the created product with HTTP {add.status_code}")
            require(any(item["id"] == product_id for item in add.json()["items"]), "Created product is absent from customer cart")
            address = {"first_name": "Acceptance", "last_name": "Shopper", "address_1": "Demo Address 1", "address_2": "",
                       "city": "New Delhi", "state": "DL", "postcode": "110001", "country": "IN"}
            billing = {**address, "email": "acceptance-shopper@example.test", "phone": "9999999999"}
            checkout = await shopper.post("/wp-json/wc/store/v1/checkout", headers=auth,
                                          json={"billing_address": billing, "shipping_address": address,
                                                "payment_method": "cod", "payment_data": [], "create_account": False})
            require(checkout.status_code in (200, 201), f"Public guest COD checkout failed with HTTP {checkout.status_code}")
            payload = checkout.json()
            require(payload["payment_method"] == "cod" and payload["payment_result"]["payment_status"] == "success", "COD order did not complete")
            self.passed("real guest COD customer checkout through public Store API", order_id=payload["order_id"], order_status=payload["status"])
            return payload["order_id"]

    async def run_persistence(self, raw_admin_key):
        prior = json.loads(Path(self.args.resume_evidence).read_text())
        product_id, order_id = prior.get("product_id"), prior.get("order_id")
        require(bool(product_id and order_id), "Prior evidence must contain product_id and order_id")
        prior_audits = set()
        for check in prior["checks"]:
            if check.get("audit_id"):
                prior_audits.add(check["audit_id"])
            prior_audits.update(check.get("audit_ids", []))
        for audit_id in prior_audits:
            audit = await self.api(self.admin, "GET", "/api/audit/" + audit_id)
            require(audit["id"] == audit_id and audit["finished_at"] and audit["outcome"] != "STARTED",
                    "A prior durable execution record did not survive pod replacement")
        require(bool(prior_audits), "Prior evidence did not record any durable audit IDs")
        prior_member = next((check["member_id"] for check in prior["checks"] if check.get("member_id")), None)
        if prior_member:
            members = await self.api(self.admin, "GET", "/api/members")
            require(any(member["id"] == prior_member for member in members), "Prior team member did not survive application database pod replacement")
        self.passed("prior team member and durable audit records survived database pod replacement", audit_records=len(prior_audits))
        async with self.mcp(raw_admin_key) as client:
            products, _ = await self.call(client, "woo__list_products", {"search": prior["product_name"], "per_page": 100}, actor=self.admin_user)
            require(any(product["id"] == product_id for product in products.structured_content["items"]), "Created product did not survive pod replacement")
            order, _ = await self.call(client, "woo__get_order", {"order_id": order_id}, actor=self.admin_user)
            require(order.structured_content["id"] == order_id, "Created order did not survive pod replacement")
            require(any(line["product_id"] == product_id for line in order.structured_content["line_items"]), "Persisted order lost the product line")
            self.passed("product and real COD order survived pod replacement", product_id=product_id, order_id=order_id,
                        protocol_version=client.protocol_version)
            self.evidence.update(product_id=product_id, product_name=prior["product_name"], order_id=order_id)

    async def run(self):
        credential_path = Path(self.args.credentials)
        require(credential_path.stat().st_mode & 0o077 == 0, "Credential file must be private (0600)")
        credentials = json.loads(credential_path.read_text())
        async with httpx.AsyncClient(base_url=self.args.origin, headers={"Host": self.args.host}, timeout=20,
                                     trust_env=False, follow_redirects=False) as admin, \
                httpx.AsyncClient(base_url=self.args.origin, headers={"Host": self.args.host}, timeout=20,
                                  trust_env=False, follow_redirects=False) as member:
            self.admin, self.member = admin, member
            self.stage = "gateway readiness and admin login"
            await self.await_ready()
            self.admin_user = await self.api(admin, "POST", "/api/auth/login", body={"email": credentials["admin_email"], "password": credentials["admin_password"]})
            self.admin_csrf = self.admin_user["csrf_token"]
            servers = await self.await_catalog()
            self.passed("three upstreams connected and discovered", servers=[{"slug": s["slug"], "tool_count": len(s["tools"])} for s in servers])
            admin_key = await self.api(admin, "POST", "/api/keys", body={"label": "Live acceptance admin"}, csrf=self.admin_csrf)
            self.admin_key_id = admin_key["id"]
            try:
                if self.args.resume_evidence:
                    await self.run_persistence(admin_key["key"])
                    self.evidence.update(passed=True, finished_at=datetime.now(UTC).isoformat())
                    save_private(self.args.evidence, self.evidence)
                    return
                suffix = datetime.now(UTC).strftime("%Y%m%d%H%M%S") + secrets.token_hex(2)
                self.stage = "invite/member key isolation"
                member_email, member_password = f"acceptance-{suffix}@example.test", secrets.token_urlsafe(32)
                invitation = await self.api(admin, "POST", "/api/invitations", body={"email": member_email, "role": "member"}, csrf=self.admin_csrf)
                invite_token = parse_qs(urlsplit(invitation["url"]).query)["invite"][0]
                await self.api(member, "POST", "/api/auth/accept", body={"token": invite_token, "password": member_password})
                member_user = await self.api(member, "POST", "/api/auth/login", body={"email": member_email, "password": member_password})
                self.member_csrf = member_user["csrf_token"]
                member_key = await self.api(member, "POST", "/api/keys", body={"label": "Live acceptance member"}, csrf=self.member_csrf)
                self.passed("real invitation accepted and member issued own hashed key", member_id=member_user["id"])
                self.stage = "external protocol modern and legacy"
                async with self.mcp(member_key["key"]) as member_mcp, self.mcp(admin_key["key"]) as admin_mcp:
                    names = {tool.name for tool in (await member_mcp.list_tools()).tools}
                    require({"handbook__search", "fulfillment__search", "woo__list_orders"} <= names, "Three-source member catalog is incomplete")
                    require("woo__create_product" not in names and "woo__update_order_status" not in names, "Member catalog contains forbidden writes")
                    self.passed("modern MCP member listing and namespaced collisions", protocol_version=member_mcp.protocol_version,
                                tool_names=sorted(names))
                    async with self.mcp(member_key["key"], "legacy") as legacy:
                        legacy_tools = {tool.name for tool in (await legacy.list_tools()).tools}
                        require(names == legacy_tools, "Legacy and modern catalogs differ")
                        _, audit_id = await self.call(legacy, "handbook__search", {"query": "dispatch"}, actor=member_user)
                        self.passed("legacy MCP initialization/list/call", protocol_version=legacy.protocol_version, audit_id=audit_id)
                    self.stage = "admin live product and member forged write"
                    product_name = "Live Acceptance Mug " + suffix
                    created, created_audit = await self.call(admin_mcp, "woo__create_product", {"name": product_name, "price": "199.95", "sku": "LIVE-" + suffix}, actor=self.admin_user)
                    product_id = created.structured_content["id"]
                    self.evidence.update(product_id=product_id, product_name=product_name)
                    self.passed("admin created live WooCommerce product through gateway", product_id=product_id, audit_id=created_audit)
                    denied, denied_audit = await self.call(member_mcp, "woo__create_product", {"name": "Forbidden member product " + suffix, "price": "1.00"}, should_error=True, actor=member_user)
                    require((denied.meta or {}).get("commerce/outcome") == "DENIED", "Member forged write was not authoritatively denied")
                    self.passed("forged member write denied and audited", audit_id=denied_audit)
                    order_id = self.args.order_id
                    if self.args.checkout:
                        self.stage = "real customer checkout"
                        order_id = await self.checkout(product_id)
                    self.evidence["order_id"] = order_id
                    self.stage = "cross-source workflow"
                    orders, order_audit = await self.call(member_mcp, "woo__list_orders", {"today": True, "per_page": 100}, actor=member_user)
                    items = orders.structured_content["items"]
                    require(bool(items), "Today's real order list is empty; perform checkout or supply --order-id")
                    chosen = next((order for order in items if order["id"] == order_id), items[0] if not order_id else None)
                    require(chosen is not None, "Expected COD order is absent from today's order list")
                    desk, desk_audit = await self.call(member_mcp, "fulfillment__check_fulfillment", {"order_summary": chosen}, actor=member_user)
                    handbook, handbook_audit = await self.call(member_mcp, "handbook__get_policy", {"policy_id": "dispatch"}, actor=member_user)
                    require(desk.structured_content["demo_data"] is True and handbook.structured_content["demo_data"] is True, "Demo source labels are missing")
                    self.passed("live orders to independent fulfillment to handbook policy chain", order_id=chosen["id"],
                                audit_ids=[order_audit, desk_audit, handbook_audit], eligible_for_manual_review=desk.structured_content["eligible_for_manual_review"])
                    self.stage = "disable stale route and fresh catalog"
                    handbook_server = next(server for server in servers if server["slug"] == "handbook")
                    await self.api(admin, "PATCH", "/api/servers/" + handbook_server["id"], body={"enabled": False}, csrf=self.admin_csrf)
                    try:
                        disabled_names = {tool.name for tool in (await member_mcp.list_tools()).tools}
                        require(not any(name.startswith("handbook__") for name in disabled_names), "Disabled tools remained discoverable")
                        _, audit_id = await self.call(member_mcp, "handbook__search", {"query": "dispatch"}, should_error=True, actor=member_user)
                        await self.call(member_mcp, "fulfillment__search", {"query": "CTG-MUG"}, actor=member_user)
                        self.passed("disable removes fresh tools and rejects stale calls while another source works", audit_id=audit_id)
                    finally:
                        await self.api(admin, "PATCH", "/api/servers/" + handbook_server["id"], body={"enabled": True}, csrf=self.admin_csrf)
                    self.stage = "same client key revocation"
                    await self.api(member, "DELETE", "/api/keys/" + member_key["id"], csrf=self.member_csrf)
                    rejected = False
                    try:
                        await member_mcp.call_tool("woo__list_orders", {"today": True})
                    except Exception:
                        rejected = True
                    require(rejected, "Revoked key remained usable on the existing MCP client")
                    boundary = await admin.get("/mcp", headers={"Authorization": "Bearer " + member_key["key"]})
                    require(boundary.status_code == 401, "Revoked key did not receive an authoritative HTTP 401")
                    self.passed("revoked member key rejected on next call with existing Client")
                    if self.args.require_revoked_audit:
                        records = await self.api(admin, "GET", f"/api/audit?user_id={member_user['id']}&limit=100")
                        rejected_calls = [call for call in records["items"] if call["credential_id"] == member_key["id"]
                                          and call["tool_name"] == "list_orders" and call["outcome"] == "DENIED"]
                        require(bool(rejected_calls), "Recognizable revoked-key call was not attributed in the durable audit")
                        self.passed("revoked-key tool request retains actor attribution in audit", audit_id=rejected_calls[0]["id"])
            finally:
                if self.admin_key_id:
                    await self.api(admin, "DELETE", "/api/keys/" + self.admin_key_id, csrf=self.admin_csrf)
        self.evidence["finished_at"] = datetime.now(UTC).isoformat()
        self.evidence["passed"] = True
        save_private(self.args.evidence, self.evidence)


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--credentials", required=True, help="Private JSON file containing admin_email and admin_password")
    parser.add_argument("--origin", default="http://127.0.0.1:8080")
    parser.add_argument("--host", default="app.gateway.test:8080")
    parser.add_argument("--store-host", default="store.gateway.test:8080")
    parser.add_argument("--evidence", default=".local/evidence/live-acceptance.json")
    parser.add_argument("--wait-seconds", type=float, default=180)
    parser.add_argument("--checkout", action="store_true")
    parser.add_argument("--order-id", type=int)
    parser.add_argument("--require-revoked-audit", action="store_true", help="Also verify the authentication-boundary denied-call audit on the final gateway image")
    parser.add_argument("--resume-evidence", help="Verify the prior evidence's product/order through genuine MCP after pod replacement")
    args = parser.parse_args()
    logging.basicConfig(level=logging.CRITICAL)
    runner = LiveAcceptance(args)
    try:
        await runner.run()
        print("Live evidence: " + args.evidence, flush=True)
        return 0
    except Exception as exc:
        # Never echo library exceptions or HTTP bodies that can contain credentials.
        detail = safe_failure(exc)
        runner.evidence.update(passed=False, failed_stage=runner.stage, error=detail)
        save_private(args.evidence, runner.evidence)
        print(f"FAIL {runner.stage}: {detail}", flush=True)
        return 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
