# Verification

Checks were performed against the local `commerce-gateway-review` k3d cluster using synthetic customers and orders. Results distinguish automated checks, actual store/protocol behavior and unverified demonstrations. Evidence is indexed in [evidence/README.md](evidence/README.md).

## Automated checks

- **120 backend tests pass:** official SDK HTTP transports, modern/legacy requests, roles and keys, CSRF/origin checks, routing collisions, credential redaction, bounded responses, store-calendar/DST behavior, LangGraph budgets, migrations, review freshness, concurrency and recovery.
- Backend/scripts Ruff and frontend TypeScript/Vite/Prettier checks pass.
- Local, production and custom endpoint Helm profiles each render 45 resources and pass checks for probes, resource bounds, PVCs, private MCP services, CIDRs and Secret RBAC.
- Backend, dashboard and store images build. The local extension uses chart/app release 0.2.0, backend/dashboard tags 0.2.0, store tag 0.1.0 and migration 0002. GitHub Actions is supplied; remote CI is not claimed as executed.

Submission cleanup was reverified on 9 October from a fresh temporary copy, with independently installed locked dependencies. All 120 tests, Ruff, frontend build/formatting, three image builds, three Helm profiles, Python/shell syntax, JSON parsing and local documentation links passed. The source folder excludes dependency/build/cache directories and private login material. A credential-pattern scan found no embedded credential files. Actual cluster network isolation and live core/review checks were repeated successfully.

## Core integration evidence

The [core acceptance run](evidence/live-acceptance.json) passed eleven checks: three upstreams; invitation/member key ownership; modern `2026-07-28` and legacy `2025-11-25` clients; collisions; admin product creation; forged member-write denial; guest COD checkout; orders → fulfillment → policy reads; disable/stale-call rejection; next-request revocation; and denied-call audit attribution.

A browser checkout produced order **16**, ₹299, confirmed as Processing/COD in WooCommerce admin. The cleanup recheck's automated customer checkout created order **24** for gateway-created product **23**. These are separate observed flows; neither substitutes for the missing live LLM demonstration.

[Persistence evidence](evidence/persistence.json) confirms product 18, order 19, the invited user and eight audits survived PostgreSQL, MariaDB, WordPress and gateway pod replacement. [Failure evidence](evidence/fault.json) confirms enabled-but-unreachable handbook, retained catalog, healthy Woo/fulfillment calls, attributed failure, recovery and a known upstream pod replacement.

Actual network tests allowed gateway → three MCP servers/PostgreSQL and WordPress → MariaDB while denying an unrelated pod access to those live listeners. Woo MCP → MariaDB was denied. Gateway RBAC allowed integration Secrets in `commerce-credentials` and rejected store Secret access. Its Role grants only `get`, `create` and `delete` on Secrets in that namespace.

## Order review evidence

The [release recheck](evidence/order-review.json) passed nine checks using synthetic order **25**. A member prepared three-source evidence. Read-only rehearsals made no tool calls. Member approval and cross-owner reads were denied. Disabled-source approval was refused before a write. A restored-source review was explicitly approved by the admin, producing one on-hold write audit **196fbf77-2e31-49d9-99cc-983a489795de** under the approving actor. Replay made no more calls; an older snapshot was refused.

[Review persistence](evidence/order-review-persistence.json) records a saved applied review, separate reviewer/approver and inert replay across gateway restart. [Review outage](evidence/order-review-outage.json) records an unavailable required source refusing approval before a Woo write, then recovery with the original processing order intact. The feature has fourteen distinct live checks; repeated runs are not counted twice.

The [midnight debugging note](debugging-log.md) describes a real failed query, correction and regression. Mock transports did not initially model WordPress's GMT-filter conversion. The failure is documented rather than counted as success.

## Unverified demonstrations and limits

- Live dashboard LLM creation → manual checkout of that product → today's-orders retrieval requires a configured provider and observed run.
- A natural-language multi-source prompt in a model-capable external client remains to be demonstrated. SDK routing checks do not replace it.
- Browser key issuance and interactive checks of the new Order review page are incomplete. Core desktop/mobile pages and checkout were inspected; key lifecycle and review actions passed protocol/API checks. Builds and deployed assets do not substitute for browser interaction evidence.
- VPS deployment, public TLS issuance, off-node restore, package/schema upgrade/rollback rehearsal, published repository and recorded walkthrough are not claimed as completed.
- Local-path storage and one gateway worker are verified. Fixture stock/policy are demonstration data. No exactly-once store transaction, HA or tamper-evident audit is claimed.

Use [README.md](../README.md) and [demo-runbook.md](demo-runbook.md) to reproduce checks with private credentials and isolated test data.
