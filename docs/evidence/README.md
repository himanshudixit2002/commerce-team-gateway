# Evidence index

Evidence uses synthetic test data and contains no passwords, full API keys, invitation tokens or upstream credentials. JSON records describe actual local executions, not configuration. Dates, actor IDs and audit references identify individual runs.

## Protocol and store records

- [live-acceptance.json](live-acceptance.json): eleven core checks across MCP, team controls, product creation and guest COD checkout.
- [persistence.json](persistence.json): original product/order, member and audits across four workload replacements.
- [fault.json](fault.json): source outage, healthy-call isolation and recovery.
- [order-review.json](order-review.json): nine release checks, separate reviewer/approver, fixed hold and stale/disabled/replay guards.
- [order-review-persistence.json](order-review-persistence.json): applied review and inert replay after gateway restart.
- [order-review-outage.json](order-review-outage.json): refusal during a real source outage and recovery.

## Selected screenshots

Captured during the 8 October core run; these are historical baseline screens, not images of the later Order review page.

- `dashboard-overview.jpg`, `integrations.jpg`: three sources and the admin catalog.
- `dashboard-mobile.jpg`: inspected 390 px layout.
- `member-integrations.jpg`: member tools and hidden admin controls.
- `audit-trace.jpg`, `audit-outage-trace.jpg`: denied and unavailable-source execution detail.
- `store-cod-receipt.jpg`, `woo-order-detail.jpg`: synthetic browser order 16 in checkout and administration.

Live LLM operation, browser key issuance and interactive review-page checks remain unverified. See [verification.md](../verification.md).
