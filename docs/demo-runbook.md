# Two-user live demo runbook

Prepare two separate browser profiles, admin A and member B. Keep their keys/passwords out of view. Enable a real provider in advance and rehearse against the final commit. This script describes evidence to capture; it is not a claim that a demo has been recorded.

1. **Architecture, 1 minute.** Explain the merchant workflow and the public dashboard/store ingress. Show three private upstream Services, namespace boundaries, both store PVCs, probes/resources and gateway Secret RBAC. Explain why ClusterIP alone is insufficient.
2. **A creates a product, 2 minutes.** In A's Chat, explicitly request a named product and price. Show the executed `woo__create_product`, its audit ID and the real storefront product. Perform COD checkout by hand and match the order in WooCommerce admin.
3. **A reviews actual orders, 1 minute.** Ask today's-orders and match the checkout ID. Show the timezone/window and pagination. Run the merchant policy prompt, following orders → fulfillment → handbook. Explain fixture provenance and policy version.
4. **B uses one external endpoint, 2 minutes.** Show the client configuration with the key hidden. List three sources' permitted tools, the two namespaced `search` tools, today's orders and one prompt requiring multiple upstreams. Use a model-capable client for the natural-language prompt.
5. **Access and execution record, 2 minutes.** Compare A/B audit ownership. Show B lacks write tools and direct calls are denied. Revoke B's key as A; show the next request on B's existing client is rejected. Disable one source, refresh both catalogs, and show removal/stale-call rejection.
6. **Failure, 1–2 minutes.** Replace a known project upstream pod. Show observed Unreachable/recovery. A Deployment may recover too quickly for a stable screenshot, so use a labeled sustained scale-to-zero rehearsal if necessary. Call a healthy source while the other is down and inspect the failed call's outcome.
7. **Internals and limits, 2 minutes.** Trace inbound actor verification, stored route lookup, current policy admission, Secret lookup, upstream credential injection, private REST and durable audit finalization. Explain uncertain writes: a timeout cannot prove the store did not commit.
8. **Chat and production story, 1–2 minutes.** Show the LangGraph model/tool loop and user delegation through `/mcp`. Compare local/prod values, DNS/TLS/storage/Secrets and explain backups plus schema-aware rollback. Show a VPS only if actually deployed.
9. **Order review, 3 minutes.** As a member, gather the latest eight-order page and show live order facts, the versioned COD policy, labeled fixture stock and reviewer audit links. Run Safety rehearsal and distinguish hypotheses from live checks. As admin, acknowledge one synthetic processing COD → on-hold change; show the separate approving actor and inert replay. Change a required source or use an older order snapshot and show refusal before a write. Explain the remaining non-atomic Woo GET→PUT race.
10. **Implementation choices.** Explain credential separation, current permission checks, uncertainty handling and the real midnight integration failure documented in `debugging-log.md`. State the use of AI assistance.

Before recording, ensure all required operations are covered, restore test failure changes, and verify no secrets are visible in terminals/tool cards. Record exact versions of the external client and negotiated MCP revision. A screen recording should preserve real behavior, including clear error states and remaining limitations.

## Reproducible live checks

Use isolated synthetic data and private mode-0600 JSON login files. The admin file contains `admin_email`/`admin_password`; the member file contains `email`/`password`. No login files are supplied.

```bash
uv run python backend/tests/live_acceptance.py --credentials path/to/admin.json --checkout --require-revoked-audit
uv run python backend/tests/live_order_review.py --credentials path/to/admin.json --member-credentials path/to/member.json
kubectl --context k3d-commerce-gateway-review rollout restart deployment/gateway -n commerce-app
kubectl --context k3d-commerce-gateway-review rollout status deployment/gateway -n commerce-app --timeout=120s
uv run python backend/tests/live_order_review.py --credentials path/to/admin.json --member-credentials path/to/member.json --resume-evidence .local/evidence/order-review.json --evidence .local/evidence/review-persistence.json
```

For the explicitly named local `k3d-commerce-gateway-review` context, `scripts/review-handbook-outage.py` temporarily scales only handbook and restores it in `finally`. `backend/tests/live_fault.py` observes general containment; `backend/tests/live_review_outage.py --synthetic-order-id ID` checks approval refusal. Both require explicit `--credentials` and `--member-credentials` paths. These scripts are opt-in and may alter only the selected synthetic test scenario; they are not normal test collection.
