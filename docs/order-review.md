# Evidence-linked order review

This feature implements a focused merchant workflow. Its live verification is recorded separately; it does not imply that an LLM provider was configured.

The merchant question is concrete: **Which COD orders need a human check, and what evidence supports putting one on hold?** An order review joins real WooCommerce order data, the independent fulfillment desk's versioned demonstration inventory, and the handbook's explicit `cod-review` policy. It keeps those sources and their execution references visible instead of presenting an unexplained recommendation.

The review is advisory. Reading orders, checking demonstration stock and consulting policy do not reserve inventory, dispatch goods, verify an address or collect payment. Fixture results remain labeled demo data. A COD processing order is a candidate for manual verification, not evidence that payment/address checks were completed.

## Three-source evidence

- WooCommerce supplies the order ID, current status, payment method, currency/total, revision timestamp and bounded line-item projection. Customer addresses, phone numbers, email and order keys are omitted.
- Fulfillment checks the supplied minimal summary against independent fixture stock, combining duplicate SKU quantities. A missing/empty SKU or insufficient stock is a reason for manual attention; an unknown SKU is not proof that real stock is absent.
- Handbook supplies the explicit COD hold policy, version `2026-10-demo-v2`, and its structured rule. The backend compares that rule against its reviewed, fixed operation. Policy prose cannot choose another status, grant roles, dispatch goods or issue refunds.

Every tool executes through the gateway with the logged-in user's delegated actor, and its audit ID connects the review to the existing execution detail. Saving a review preserves the evidence observed at that time. It is not a live assertion that the order, endpoint or policy is unchanged later.

## Explicit action boundary

A separate admin action may put an eligible order on hold after inspection. Reading a review never changes an order. A member may use the permitted review reads but cannot promote the recommendation into a privileged write by calling an endpoint directly.

The action refuses missing-source or stale evidence. It checks current source availability/registration and refetches the order, policy and fulfillment evidence before dispatch. It compares whole-content fingerprints, so a changed policy can be detected even if its author forgot to update the version. A source that became Disabled/Unreachable or an order that changed since the saved review requires a fresh review.

Each review expires after fifteen minutes and covers only the latest eight-order page in the recorded store-calendar window. Pagination and fixture limitations are explicit. The source window must have valid aware timestamps and an IANA timezone; each returned order must fall inside that half-open window.

Approval admits only `processing` COD → `on-hold`. An atomic database claim prevents replay of the same proposal. In the verified single-worker deployment, an order-level lock also prevents two different reviews approving the same order concurrently. A persisted APPLYING or UNKNOWN action blocks another proposal for that order, including after a restart. Unknown outcomes require operator inspection; an automatic retry or UI override is not provided.

WooCommerce's standard GET followed by PUT is not an atomic compare-and-swap. Another store actor can still edit the order between the final read and the write. This workflow does not claim exactly-once effects, distributed locks, tamper-evident hashes, or a cross-service transaction. Hashes are content fingerprints used for comparison.

The API is exposed at `/api/order-reviews`: GET lists permitted reviews, POST `{}` gathers evidence, GET `/{id}` retrieves a saved review, POST `/{id}/actions/{action_id}/approve` requires `{"acknowledge": true}`, and POST `/{id}/simulate` explains saved constraints and selected hypothetical conditions without making MCP calls or changing the store. Simulation does not grant approval. The [runbook](demo-runbook.md) demonstrates the successful and refused paths; `backend/tests/test_order_review.py` covers adversarial cases.

No LLM is needed to run this deterministic evidence workflow. The separate dashboard chat still needs a private provider key and live tool-loop demonstration. The order review is an additional product differentiator; it does not replace the assignment's chat/external-client requirements.
