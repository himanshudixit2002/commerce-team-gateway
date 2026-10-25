# Focused differentiators

These are implemented capabilities, with live verification separated in `verification.md`:

- **Evidence before a precise action.** Order review preserves live order facts, the explicit versioned COD policy, fixture fulfillment evidence and the original reviewer's audit links. A different approving admin must acknowledge one fixed processing COD → on-hold action. Whole-content fingerprints detect changed evidence even without a version bump; expired or unavailable evidence blocks dispatch.
- **Rehearse the boundary without side effects.** The Safety rehearsal shows how role, source availability, changed order and review expiry affect admission. It uses recorded evidence and hypotheses, makes no MCP calls and grants no write permission. Real approval repeats the authoritative checks.
- **Prevent duplicate and blind retry.** Conditional action claims, single-worker per-order locks and persisted UNKNOWN/APPLYING barriers cover repeated clicks, concurrent different reviews and recovery. A successful write is attributed to the approving admin, separate from the member who prepared it. Standard Woo GET→PUT remains non-atomic with external store actors.

- **Execution detail.** The dashboard's Audit view follows an individual user → exposed tool → upstream route → safe arguments → duration → outcome → audit ID. Backend audit begins before dispatch and preserves UNKNOWN for interrupted/uncertain execution.
- **Permission enforcement.** Members receive a filtered tool catalog and cannot forge the built-in store writes; current user/key/source state is rechecked at dispatch. Personal API keys are independently issued/revoked.
- **Useful three-source workflow.** WooCommerce's real orders combine with versioned fulfillment rules and merchant policy. Both auxiliary services expose `search` so name collision handling is demonstrated directly.
- **Inspectable isolation.** Private services, default-deny NetworkPolicies, separate credential namespace, minimal Secret RBAC, verified private REST TLS and `scripts/check-isolation.py` make the boundary testable.
- **Failure handling.** A dead source has independently bounded discovery/calls; healthy sources remain usable. There are no blind retries of uncertain writes. The UI distinguishes disabled/unreachable sources and shows safe diagnostics.
- **Reproducibility.** Locked application packages, pinned store plugin ZIP checksum, local/prod Helm values, idempotent Secret/store bootstrap, and CI checks make a clean install and future review practical.

The [runbook](demo-runbook.md) demonstrates the workflow and its boundaries. [debugging-log.md](debugging-log.md) records a real store-midnight failure that passed mocked HTTP tests and was found during cluster verification.

The project does not claim OAuth, multi-store provisioning, HA, a completed VPS deployment, automated private-PKI rotation or a recorded live LLM demo without corresponding evidence.
