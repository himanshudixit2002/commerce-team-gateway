"""Coordinated opt-in outage checks for the isolated review cluster.

This script has no Kubernetes access. The deployment agent scales only the review
handbook workload, restores it in a bounded finally, and separately replaces one
known handbook pod. Only a member-owned read-only-permitted API key is issued;
the administrator session performs GET status/audit requests only.
"""

import argparse
import asyncio
import json
import logging
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx

from live_acceptance import LiveAcceptance, require, safe_failure, save_private


class LiveFault(LiveAcceptance):
    async def server_status(self):
        servers = await self.api(self.admin, "GET", "/api/servers")
        return next(source for source in servers if source["slug"] == "handbook")

    async def wait_status(self, status, timeout):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            source = await self.server_status()
            require(source["enabled"], "Handbook was disabled rather than left enabled during the outage")
            if source["status"] == status:
                return source
            await asyncio.sleep(0.5)
        require(False, f"Handbook did not reach {status} within the coordinated deadline")

    async def run(self):
        paths = [Path(self.args.credentials), Path(self.args.member_credentials)]
        for path in paths:
            require(path.stat().st_mode & 0o077 == 0, "Credential files must remain private (0600)")
        admin_credentials = json.loads(paths[0].read_text())
        member_credentials = json.loads(paths[1].read_text())
        if self.args.recovery_only and Path(self.args.evidence).exists():
            self.evidence = json.loads(Path(self.args.evidence).read_text())
        self.evidence["scenario"] = "Deployment-agent-coordinated review-cluster handbook outage; no LLM request"
        async with httpx.AsyncClient(base_url=self.args.origin, headers={"Host": self.args.host}, timeout=20,
                                     trust_env=False, follow_redirects=False) as admin, \
                httpx.AsyncClient(base_url=self.args.origin, headers={"Host": self.args.host}, timeout=20,
                                  trust_env=False, follow_redirects=False) as member:
            self.admin, self.member = admin, member
            self.stage = "read-only administrator session and member key setup"
            admin_user = await self.api(admin, "POST", "/api/auth/login", body={"email": admin_credentials["admin_email"], "password": admin_credentials["admin_password"]})
            require(admin_user["role"] == "admin", "Status/audit reader must be an administrator")
            member_user = await self.api(member, "POST", "/api/auth/login", body={"email": member_credentials["email"], "password": member_credentials["password"]})
            require(member_user["role"] == "member", "Fault runner refuses to issue a key for an administrator")
            member_key = await self.api(member, "POST", "/api/keys", body={"label": "Bounded live fault read checks"}, csrf=member_user["csrf_token"])
            require(member_key["user_id"] == member_user["id"], "Issued key is not owned by the member")
            try:
                async with self.mcp(member_key["key"]) as client:
                    initial = {tool.name for tool in (await client.list_tools()).tools}
                    require("woo__create_product" not in initial and "woo__update_order_status" not in initial,
                            "Member fault key unexpectedly lists write tools")
                    if not self.args.recovery_only:
                        print("READY member read key and administrator GET-only status/audit session", flush=True)
                        self.stage = "coordinated handbook sustained outage"
                        source = await self.wait_status("Unreachable", self.args.wait_seconds)
                        self.passed("enabled handbook became Unreachable during coordinated outage", source_enabled=source["enabled"], source_status=source["status"])
                        names = {tool.name for tool in (await client.list_tools()).tools}
                        require("handbook__search" in names and "handbook__get_policy" in names, "Enabled unavailable source lost its last known catalog")
                        self.passed("enabled unavailable catalog remains listed without blocking discovery")
                        orders, orders_audit = await self.call(client, "woo__list_orders", {"today": True}, actor=member_user)
                        stock, stock_audit = await self.call(client, "fulfillment__search", {"query": "CTG-MUG"}, actor=member_user)
                        require(isinstance(orders.structured_content["items"], list), "Healthy WooCommerce read returned invalid data")
                        require(stock.structured_content["items"][0]["sku"] == "CTG-MUG", "Healthy fulfillment source returned invalid data")
                        self.passed("WooCommerce and fulfillment calls succeed during handbook outage", audit_ids=[orders_audit, stock_audit])
                        failure, failed_audit = await self.call(client, "handbook__search", {"query": "dispatch"}, should_error=True, actor=member_user)
                        outcome = (failure.meta or {}).get("commerce/outcome")
                        require(outcome in {"UPSTREAM_UNREACHABLE", "UPSTREAM_TIMEOUT"}, "Failed source did not return a clear upstream transport outcome")
                        require(any("Upstream" in content.text or "deadline" in content.text for content in failure.content if hasattr(content, "text")),
                                "Failed source did not return a readable tool error")
                        self.passed("failed handbook call returns clear error and durable member audit", audit_id=failed_audit, outcome=outcome)
                        overview = await self.api(admin, "GET", "/api/overview")
                        require(overview["servers_connected"] >= 2, "Healthy sources did not remain connected")
                        self.passed("gateway API and application database remain available during upstream outage")
                        print("OUTAGE_CHECKS_DONE restore handbook now", flush=True)
                    self.stage = "handbook recovery"
                    await self.wait_status("Connected", self.args.wait_seconds)
                    policy, audit_id = await self.call(client, "handbook__get_policy", {"policy_id": "dispatch"}, actor=member_user)
                    require(policy.structured_content["policy"]["id"] == "dispatch", "Recovered handbook did not return its policy")
                    label = "known handbook pod replacement recovered with a real audited call" if self.args.recovery_only else "handbook restored Connected and real calls recovered"
                    self.passed(label, audit_id=audit_id, protocol_version=client.protocol_version)
            finally:
                await self.api(member, "DELETE", "/api/keys/" + member_key["id"], csrf=member_user["csrf_token"])
        self.evidence.update(passed=True, finished_at=datetime.now(UTC).isoformat())
        save_private(self.args.evidence, self.evidence)


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--credentials", required=True, help="Private admin login JSON file")
    parser.add_argument("--member-credentials", required=True, help="Private member login JSON file")
    parser.add_argument("--origin", default="http://127.0.0.1:8080")
    parser.add_argument("--host", default="app.gateway.test:8080")
    parser.add_argument("--store-host", default="store.gateway.test:8080")
    parser.add_argument("--evidence", default=".local/evidence/fault.json")
    parser.add_argument("--wait-seconds", type=float, default=55)
    parser.add_argument("--recovery-only", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.CRITICAL)
    runner = LiveFault(args)
    try:
        await runner.run()
        print("Fault evidence: " + args.evidence, flush=True)
        return 0
    except Exception as exc:
        detail = safe_failure(exc)
        runner.evidence.update(passed=False, failed_stage=runner.stage, error=detail)
        save_private(args.evidence, runner.evidence)
        print(f"FAIL {runner.stage}: {detail}", flush=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
