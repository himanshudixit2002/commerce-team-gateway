"""Opt-in real-cluster feature evaluation; no model request or Kubernetes mutation.

Creates one synthetic COD checkout using the seeded product, prepares reviews as
the existing member/admin, verifies refusal and recovery, and puts only that new
order on hold once. Temporarily disables handbook with restoration in finally.
Never collected by pytest. Run only after the feature image/migration is ready.
"""
import argparse
import asyncio
import json
import logging
from datetime import UTC, datetime
from pathlib import Path

import httpx

from live_acceptance import LiveAcceptance, require, safe_failure, save_private


class LiveOrderReview(LiveAcceptance):
    async def review(self, client, user, *, require_three=True):
        result = await self.api(client, 'POST', '/api/order-reviews', body={}, csrf=user['csrf_token'])
        require(result['user_id'] == user['id'], 'Review owner is not the logged-in actor')
        require(result['status'] == 'READY', 'Live three-source review is incomplete')
        require({source['key'] for source in result['sources']} == {'woo', 'handbook', 'fulfillment'}, 'Review has wrong source identities')
        if require_three:
            require(all(source['status'] == 'AVAILABLE' and source['audit_ids'] for source in result['sources']), 'Review lacks live source evidence')
        else:
            require(all(source['status'] == 'AVAILABLE' or (source['key'] == 'fulfillment' and source['status'] == 'NOT_NEEDED')
                        for source in result['sources']), 'Final order observation has unavailable evidence')
        require(result['scope']['orders_scanned'] <= 8 and result['scope']['per_page'] == 8, 'Review exceeded its bounded page')
        require(result['scope']['store_timezone'] and result['scope']['start_inclusive'] and result['scope']['end_exclusive'], 'Review omitted its calendar scope')
        if result['scope']['has_more']:
            require(any('eight-order' in warning for warning in result['warnings']), 'Partial page omitted its coverage warning')
        for source in result['sources']:
            for audit_id in source['audit_ids']:
                audit = await self.api(self.admin, 'GET', '/api/audit/' + audit_id)
                require(audit['user_id'] == user['id'] and audit['outcome'] == 'SUCCESS', 'Source evidence has wrong actor or outcome')
        return result

    def action(self, review):
        match = next((action for action in review['actions'] if action['order_id'] == self.order_id), None)
        require(bool(match), 'Fresh synthetic order is absent from the reviewed latest page')
        return match

    async def audits(self):
        return (await self.api(self.admin, 'GET', '/api/audit?limit=100'))['items']

    async def assert_no_new_write(self, before, label):
        old = {audit['id'] for audit in before}
        fresh = [audit for audit in await self.audits() if audit['id'] not in old and audit['tool_name'] == 'update_order_status']
        require(not fresh, label + ' unexpectedly dispatched a store status write')

    async def synthetic_checkout(self):
        async with httpx.AsyncClient(base_url=self.args.origin, headers={'Host': self.args.store_host},
                                     timeout=20, trust_env=False, follow_redirects=False) as shopper:
            products = await shopper.get('/wp-json/wc/store/v1/products', params={'search': 'Commerce Demo Product', 'per_page': 20})
            require(products.status_code == 200, 'Seeded public product lookup failed')
            product = next((item for item in products.json() if item.get('slug') == 'commerce-demo-product'), None)
            require(bool(product), 'Seeded demo product not found; refusing to use an unrelated product')
            cart = await shopper.get('/wp-json/wc/store/v1/cart')
            require(cart.status_code == 200, 'Synthetic customer cart failed')
            token, nonce = cart.headers.get('Cart-Token'), cart.headers.get('Nonce')
            require(bool(token or nonce), 'Customer cart did not issue a token')
            headers = {'Cart-Token': token} if token else {'Nonce': nonce}
            added = await shopper.post('/wp-json/wc/store/v1/cart/add-item', headers=headers, json={'id': product['id'], 'quantity': 1})
            require(added.status_code in (200, 201), 'Synthetic cart add failed')
            address = {'first_name': 'Review', 'last_name': 'Demonstration', 'address_1': 'Demo Address 1', 'address_2': '',
                       'city': 'New Delhi', 'state': 'DL', 'postcode': '110001', 'country': 'IN'}
            response = await shopper.post('/wp-json/wc/store/v1/checkout', headers=headers,
                                          json={'billing_address': {**address, 'email': 'order-review@example.test', 'phone': '9999999999'},
                                                'shipping_address': address, 'payment_method': 'cod', 'payment_data': [],
                                                'customer_note': 'Synthetic feature review demonstration. Do not fulfill.', 'create_account': False})
            require(response.status_code in (200, 201), 'Synthetic COD checkout failed')
            order = response.json()
            require(order['payment_method'] == 'cod' and order['status'] == 'processing', 'Synthetic order did not become COD processing')
            self.order_id = order['order_id']
            self.evidence['synthetic_order_id'] = self.order_id
            self.passed('new synthetic COD order created through public customer checkout', order_id=self.order_id)

    async def run(self):
        paths = [Path(self.args.credentials), Path(self.args.member_credentials)]
        for path in paths:
            require(path.stat().st_mode & 0o077 == 0, 'Credential files must be private')
        admin_credentials, member_credentials = [json.loads(path.read_text()) for path in paths]
        self.evidence['scenario'] = 'Real deterministic three-source order review; no LLM request; one new synthetic order held'
        async with httpx.AsyncClient(base_url=self.args.origin, headers={'Host': self.args.host}, timeout=75, trust_env=False) as admin, \
                httpx.AsyncClient(base_url=self.args.origin, headers={'Host': self.args.host}, timeout=75, trust_env=False) as member:
            self.admin, self.member = admin, member
            admin_user = await self.api(admin, 'POST', '/api/auth/login', body={'email': admin_credentials['admin_email'], 'password': admin_credentials['admin_password']})
            member_user = await self.api(member, 'POST', '/api/auth/login', body={'email': member_credentials['email'], 'password': member_credentials['password']})
            require(admin_user['role'] == 'admin' and member_user['role'] == 'member', 'Expected separate admin/member identities')
            if self.args.resume_evidence:
                self.stage = 'saved review persistence after gateway restart'
                prior = json.loads(Path(self.args.resume_evidence).read_text())
                self.order_id = prior['synthetic_order_id']
                saved = await self.api(member, 'GET', '/api/order-reviews/' + prior['review_id'])
                action = next(item for item in saved['actions'] if item['id'] == prior['action_id'])
                require(saved['user_id'] == member_user['id'] and action['status'] == 'APPLIED', 'Persisted reviewer or action state changed')
                require(action['approved_by'] == admin_user['id'] and prior['write_audit_id'] in action['audit_ids'], 'Persisted approving actor or audit reference changed')
                self.passed('saved review, applied action and separate actors survived gateway restart', review_id=saved['id'], order_id=self.order_id)
                before = await self.api(admin, 'GET', '/api/audit?limit=1')
                await self.api(admin, 'POST', f"/api/order-reviews/{saved['id']}/actions/{action['id']}/approve",
                               body={'acknowledge': True}, csrf=admin_user['csrf_token'])
                after = await self.api(admin, 'GET', '/api/audit?limit=1')
                require(before['total'] == after['total'], 'Applied action replay after restart dispatched more calls')
                observed = await self.review(member, member_user, require_three=False)
                actual = next(order for order in observed['scope']['orders'] if order['id'] == self.order_id)
                require(actual['status'] == 'on-hold' and actual['action_id'] is None, 'Persisted store state changed after restart')
                self.passed('post-restart replay is inert and real store remains on hold', review_id=saved['id'], order_id=self.order_id)
                self.evidence.update(passed=True, finished_at=datetime.now(UTC).isoformat())
                save_private(self.args.evidence, self.evidence)
                return
            self.stage = 'fresh synthetic checkout'
            await self.synthetic_checkout()
            self.stage = 'member evidence preparation'
            first = await self.review(member, member_user)
            first_action = self.action(first)
            require(first_action['status'] == 'PROPOSED' and first_action['target_status'] == 'on-hold', 'Fresh order did not produce the fixed proposal')
            self.passed('member review joins three real MCP sources with member audit references', review_id=first['id'], order_id=self.order_id,
                        source_audit_ids={source['key']: source['audit_ids'] for source in first['sources']})
            self.stage = 'side-effect-free simulation'
            before = await self.api(admin, 'GET', '/api/audit?limit=1')
            for flags, expected in [({'role': 'admin'}, True), ({'role': 'member'}, False),
                                    ({'role': 'admin', 'order_changed': True}, False), ({'role': 'admin', 'source_unavailable': True}, False),
                                    ({'role': 'admin', 'expired': True}, False)]:
                simulated = await self.api(member, 'POST', f"/api/order-reviews/{first['id']}/simulate",
                                           body={'action_id': first_action['id'], **flags}, csrf=member_user['csrf_token'])
                require(simulated['can_apply'] is expected, 'Simulation guard returned the wrong decision')
            after = await self.api(admin, 'GET', '/api/audit?limit=1')
            require(before['total'] == after['total'], 'Simulation made MCP tool calls')
            self.passed('role, stale-order, unavailable-source and expiry rehearsals make no MCP calls')
            self.stage = 'member forged approval'
            before = await self.audits()
            await self.api(member, 'POST', f"/api/order-reviews/{first['id']}/actions/{first_action['id']}/approve",
                           body={'acknowledge': True}, csrf=member_user['csrf_token'], status=403)
            await self.assert_no_new_write(before, 'Member approval')
            self.passed('direct member approval denied without dispatching a Woo write')
            self.stage = 'review privacy and source disable barrier'
            private = await self.review(admin, admin_user)
            private_action = self.action(private)
            await self.api(member, 'GET', '/api/order-reviews/' + private['id'], status=404)
            own = await self.api(member, 'GET', '/api/order-reviews')
            require(all(item['user_id'] == member_user['id'] for item in own['items']), 'Member list exposed another reviewer')
            self.passed('members cannot read another owner review; administrator can inspect member evidence')
            servers = await self.api(admin, 'GET', '/api/servers')
            handbook = next(source for source in servers if source['slug'] == 'handbook')
            require(handbook['enabled'], 'Handbook was already disabled; refusing to modify an unrelated outage')
            before = await self.audits()
            try:
                await self.api(admin, 'PATCH', '/api/servers/' + handbook['id'], body={'enabled': False}, csrf=admin_user['csrf_token'])
                await self.api(admin, 'POST', f"/api/order-reviews/{private['id']}/actions/{private_action['id']}/approve",
                               body={'acknowledge': True}, csrf=admin_user['csrf_token'], status=409)
                blocked = await self.api(admin, 'GET', '/api/order-reviews/' + private['id'])
                require(self.action(blocked)['status'] == 'STALE', 'Changed source binding did not stale the proposal')
                await self.assert_no_new_write(before, 'Disabled-source approval')
                self.passed('disabled required source blocks saved approval before any store write', review_id=private['id'])
            finally:
                await self.api(admin, 'PATCH', '/api/servers/' + handbook['id'], body={'enabled': True}, csrf=admin_user['csrf_token'])
                await self.api(admin, 'POST', '/api/servers/' + handbook['id'] + '/refresh', body={}, csrf=admin_user['csrf_token'])
            self.stage = 'fresh source recovery and explicit admin hold'
            fresh = await self.review(member, member_user)
            fresh_action = self.action(fresh)
            stale = await self.review(admin, admin_user)
            stale_action = self.action(stale)
            self.evidence['review_id'], self.evidence['action_id'] = fresh['id'], fresh_action['id']
            before = await self.audits()
            await self.api(admin, 'POST', f"/api/order-reviews/{fresh['id']}/actions/{fresh_action['id']}/approve",
                           body={'acknowledge': False}, csrf=admin_user['csrf_token'], status=400)
            await self.assert_no_new_write(before, 'Unacknowledged approval')
            applied = await self.api(admin, 'POST', f"/api/order-reviews/{fresh['id']}/actions/{fresh_action['id']}/approve",
                                     body={'acknowledge': True}, csrf=admin_user['csrf_token'])
            held = self.action(applied)
            require(held['status'] == 'APPLIED' and held['result']['id'] == self.order_id and held['result']['status'] == 'on-hold', 'Explicit hold did not reach the real expected store state')
            require(held['approved_by'] == admin_user['id'] and applied['user_id'] == member_user['id'], 'Reviewer/approver identities were conflated')
            written = []
            for audit_id in held['audit_ids']:
                audit = await self.api(admin, 'GET', '/api/audit/' + audit_id)
                if audit['tool_name'] == 'update_order_status':
                    written.append(audit)
            require(len(written) == 1 and written[0]['user_id'] == admin_user['id'] and written[0]['outcome'] == 'SUCCESS', 'Hold lacks its unique administrator write audit')
            self.evidence['write_audit_id'] = written[0]['id']
            self.passed('restored sources produce fresh member evidence and explicit administrator hold', review_id=fresh['id'], order_id=self.order_id, write_audit_id=written[0]['id'])
            self.stage = 'applied action replay and actual stale-order barrier'
            before = await self.api(admin, 'GET', '/api/audit?limit=1')
            await self.api(admin, 'POST', f"/api/order-reviews/{fresh['id']}/actions/{fresh_action['id']}/approve",
                           body={'acknowledge': True}, csrf=admin_user['csrf_token'])
            after = await self.api(admin, 'GET', '/api/audit?limit=1')
            require(before['total'] == after['total'], 'Applied action replay dispatched extra MCP calls')
            self.passed('applied acknowledgement replay returns the saved result without another write')
            before = await self.audits()
            await self.api(admin, 'POST', f"/api/order-reviews/{stale['id']}/actions/{stale_action['id']}/approve",
                           body={'acknowledge': True}, csrf=admin_user['csrf_token'], status=409)
            stale_result = await self.api(admin, 'GET', '/api/order-reviews/' + stale['id'])
            require(self.action(stale_result)['status'] == 'STALE', 'Changed real order did not stale its older proposal')
            await self.assert_no_new_write(before, 'Changed-order approval')
            observed = await self.review(member, member_user, require_three=False)
            order = next(item for item in observed['scope']['orders'] if item['id'] == self.order_id)
            require(order['status'] == 'on-hold' and order['action_id'] is None, 'Latest real store read did not preserve the completed hold')
            self.passed('actual order change blocks an older proposal and preserves on-hold state', review_id=stale['id'])
        self.evidence.update(passed=True, finished_at=datetime.now(UTC).isoformat())
        save_private(self.args.evidence, self.evidence)


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--credentials', required=True, help='Private admin login JSON file')
    parser.add_argument('--member-credentials', required=True, help='Private member login JSON file')
    parser.add_argument('--origin', default='http://127.0.0.1:8080')
    parser.add_argument('--host', default='app.gateway.test:8080')
    parser.add_argument('--store-host', default='store.gateway.test:8080')
    parser.add_argument('--evidence', default='.local/evidence/order-review.json')
    parser.add_argument('--resume-evidence', help='Verify a saved applied review after restart, without creating another order or write')
    args = parser.parse_args()
    logging.basicConfig(level=logging.CRITICAL)
    runner = LiveOrderReview(args)
    try:
        await runner.run()
        print('Feature evidence: ' + args.evidence)
        return 0
    except Exception as exc:
        runner.evidence.update(passed=False, failed_stage=runner.stage, error=safe_failure(exc))
        save_private(args.evidence, runner.evidence)
        print('FAIL ' + runner.stage + ': ' + safe_failure(exc))
        return 1


if __name__ == '__main__':
    raise SystemExit(asyncio.run(main()))
