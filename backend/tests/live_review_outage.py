"""Opt-in bounded handbook outage proof for Order review in the isolated test cluster.

Does not create orders or issue an external API key. Refuses to dispatch a write
to the known synthetic order during the outage and restores handbook in finally.
"""
import argparse
import asyncio
import json
import logging
from datetime import UTC, datetime
from pathlib import Path

import httpx

from live_acceptance import LiveAcceptance, require, safe_failure, save_private


class ReviewOutage(LiveAcceptance):
    async def scale(self, replicas):
        process = await asyncio.create_subprocess_exec(
            'kubectl', '--context', 'k3d-commerce-gateway-review', '-n', 'commerce-integrations',
            'scale', 'deployment/handbook-mcp', f'--replicas={replicas}',
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        await asyncio.wait_for(process.communicate(), 8)
        require(process.returncode == 0, 'Isolated handbook scale operation failed')

    async def run(self):
        credentials = json.loads(Path(self.args.credentials).read_text())
        member_credentials = json.loads(Path(self.args.member_credentials).read_text())
        self.evidence['scenario'] = 'Enabled-but-unreachable source refuses review approval before Woo write; bounded restoration'
        async with httpx.AsyncClient(base_url=self.args.origin, headers={'Host': self.args.host}, timeout=70, trust_env=False) as admin, \
                httpx.AsyncClient(base_url=self.args.origin, headers={'Host': self.args.host}, timeout=70, trust_env=False) as member:
            self.admin = admin
            user_a = await self.api(admin, 'POST', '/api/auth/login', body={'email': credentials['admin_email'], 'password': credentials['admin_password']})
            user_b = await self.api(member, 'POST', '/api/auth/login', body=member_credentials)
            review = await self.api(member, 'POST', '/api/order-reviews', body={}, csrf=user_b['csrf_token'])
            action = next((a for a in review['actions'] if a['order_id'] == self.args.synthetic_order_id and a['status'] == 'PROPOSED'), None)
            require(review['status'] == 'READY' and action is not None, 'Known synthetic order needs a fresh proposed review')
            self.passed('fresh member evidence prepared before source outage', review_id=review['id'], order_id=self.args.synthetic_order_id)
            before = await self.api(admin, 'GET', '/api/audit?limit=100')
            old_ids = {a['id'] for a in before['items']}
            try:
                await self.scale(0)
                async with asyncio.timeout(40):
                    for _ in range(20):
                        sources = await self.api(admin, 'GET', '/api/servers')
                        handbook = next(s for s in sources if s['slug'] == 'handbook')
                        if handbook['enabled'] and handbook['status'] == 'Unreachable':
                            break
                        await asyncio.sleep(0.5)
                    else:
                        require(False, 'Enabled handbook did not become Unreachable')
                    await self.api(admin, 'POST', f"/api/order-reviews/{review['id']}/actions/{action['id']}/approve",
                                   body={'acknowledge': True}, csrf=user_a['csrf_token'], status=409)
                    saved = await self.api(admin, 'GET', '/api/order-reviews/' + review['id'])
                    blocked = next(a for a in saved['actions'] if a['id'] == action['id'])
                    require(blocked['status'] == 'BLOCKED', 'Unavailable evidence did not block the proposal')
                    after = await self.api(admin, 'GET', '/api/audit?limit=100')
                    fresh = [a for a in after['items'] if a['id'] not in old_ids]
                    require(not any(a['tool_name'] == 'update_order_status' for a in fresh), 'Outage approval dispatched a store write')
                    failure = next((a for a in fresh if a['server_id'] == handbook['id'] and a['outcome'] == 'UPSTREAM_UNREACHABLE'), None)
                    require(failure and failure['user_id'] == user_a['id'], 'Unavailable source lacks the approving actor failure audit')
                    self.passed('enabled unavailable source blocks approval with attributed failure and no Woo write', review_id=review['id'], failed_audit_id=failure['id'])
            finally:
                await self.scale(1)
            for _ in range(70):
                sources = await self.api(admin, 'GET', '/api/servers')
                if next(s for s in sources if s['slug'] == 'handbook')['status'] == 'Connected':
                    break
                await asyncio.sleep(0.5)
            else:
                require(False, 'Handbook did not recover')
            recovered = await self.api(member, 'POST', '/api/order-reviews', body={}, csrf=user_b['csrf_token'])
            require(recovered['status'] == 'READY', 'Fresh review did not recover')
            order = next(o for o in recovered['scope']['orders'] if o['id'] == self.args.synthetic_order_id)
            require(order['status'] == 'processing', 'Outage changed the synthetic store order')
            self.passed('restored source recovers fresh evidence and original processing order', review_id=recovered['id'], order_id=self.args.synthetic_order_id)
        self.evidence.update(passed=True, finished_at=datetime.now(UTC).isoformat())
        save_private(self.args.evidence, self.evidence)


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--credentials', required=True, help='Private admin login JSON file')
    parser.add_argument('--member-credentials', required=True, help='Private member login JSON file')
    parser.add_argument('--origin', default='http://127.0.0.1:8080')
    parser.add_argument('--host', default='app.gateway.test:8080')
    parser.add_argument('--evidence', default='.local/evidence/review-outage.json')
    parser.add_argument('--synthetic-order-id', type=int, required=True)
    args = parser.parse_args()
    logging.basicConfig(level=logging.CRITICAL)
    runner = ReviewOutage(args)
    try:
        await runner.run()
        print('Review outage evidence: ' + args.evidence)
        return 0
    except Exception as exc:
        runner.evidence.update(passed=False, error=safe_failure(exc))
        save_private(args.evidence, runner.evidence)
        print('FAIL: ' + safe_failure(exc))
        return 1


if __name__ == '__main__':
    raise SystemExit(asyncio.run(main()))
