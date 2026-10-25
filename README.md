# Commerce Team Gateway

A merchant connects integrations once. Their team uses one authenticated MCP endpoint, sees only permitted tools, and can inspect who called each tool and what happened. The project includes a persistent WooCommerce store, a React dashboard, a FastAPI gateway, a LangGraph chat loop, and three independently deployed MCP servers.

The useful demo workflow is **today's orders → fulfillment eligibility → merchant policy**. Two sources intentionally expose `search`, so the demo also exercises tool-name collision handling. The handbook and fulfillment rules are explicitly versioned demo fixtures.

Version 0.2 adds **Order review**: a member gathers real order evidence, an administrator approves one exact COD hold, and stale or unavailable evidence blocks the write. A read-only Safety rehearsal makes the permission/freshness checks inspectable. See [the feature](docs/order-review.md), [the demonstration runbook](docs/demo-runbook.md), and [the midnight integration debugging note](docs/debugging-log.md).

See [the verification record](docs/verification.md) for observed results and outstanding demonstrations. The automated suite covers 120 cases; real-cluster evidence covers checkout, permissions, persistence, failure containment and Order review. Live model interaction requires a compatible provider key. A rendered production profile is not a VPS deployment.

## Run the complete system on Kubernetes

Prerequisites: Docker with at least 6 GB available to its VM, Python 3.12+, Node 22+, `uv`, `kubectl`, Helm 3.19+, k3d 5.8+, and OpenSSL. The supported local chart uses k3s with its network-policy controller enabled and bundled Traefik. Do not disable network policies.

From the repository root:

```bash
uv sync --frozen
npm --prefix frontend ci
bash scripts/local-up.sh
```

The script creates a dedicated `commerce-gateway` cluster if it does not exist, creates Secrets through private password prompts, builds and imports all three project images, and installs the chart. It retains existing Secrets and storage on reruns. It refuses to adopt an existing cluster without this project's Helm release and never deletes clusters, volumes or other applications. Inspect your current cluster names before reusing one.

Add this entry to your local hosts file using your normal editor with administrator privileges:

```text
127.0.0.1 app.gateway.test store.gateway.test
```

Open `http://app.gateway.test` and log in with `admin@gateway.test` and the dashboard password you provided. Open `http://store.gateway.test/wp-admin` with user `storeadmin` and your separate WordPress password. The bootstrap creates WooCommerce's pages, activates cash on delivery, sets the store timezone to Asia/Kolkata, and adds one demo product. No payment is collected.

If ports 80/443 or the default cluster name are in use, keep the existing cluster and use a separate one:

```bash
COMMERCE_CLUSTER=commerce-gateway-review COMMERCE_HTTP_PORT=8080 COMMERCE_HTTPS_PORT=8443 bash scripts/local-up.sh
```

The public URLs then include `:8080`. Helm sets the application's allowed origin and WordPress site URL to match. Temporary tool paths can be supplied as `HELM_BIN` and `K3D_BIN`.

For the review cluster on port8080, an optional loopback-only browser preview avoids a hosts-file edit:

```bash
python3 scripts/review-preview.py
```

Then open `http://localhost:19080` for the dashboard and `http://localhost:19081` for the store. The helper routes to the same Kubernetes ingress with fixed host headers, rewrites browser URLs and rejects foreign browser origins. It suppresses request logs. Use the normal stable domains for the external-client demo and production.

Local public HTTP is for development. The WooCommerce adapter still authenticates to the store through verified, private HTTPS; its CA certificate is mounted from a Kubernetes Secret. Production public ingress uses HTTPS.

## Use the dashboard and store

Enable live chat on an already installed review cluster through a private prompt:

```bash
python3 scripts/configure-llm.py --context k3d-commerce-gateway-review
kubectl --context k3d-commerce-gateway-review rollout status deployment/gateway -n commerce-app --timeout=120s
```

This changes only `LLM_API_KEY` in the existing gateway Secret and restarts the gateway. `setup-secrets.py` deliberately retains existing Secrets, so rerunning setup will not replace an empty provider key. Set `gateway.llmBaseUrl` and `gateway.llmModel` through Helm values for your compatible provider; the default is OpenAI's `/v1` API. To clear the key, add `--disable`. The real model tool loop still needs an observed successful turn before it can be marked verified.

1. As admin A, review **Integrations**. WooCommerce, Operations handbook, and Fulfillment rules should become Connected, with independently refreshed catalogs. Add, edit, disable or remove integrations in this view. The default deployment approves three exact endpoints; additional approved endpoints can use their actual scheme, port and path through Helm values and matching NetworkPolicy rules. See [registry endpoint approval](docs/registry-approval-design.md).
2. Invite a member B through **Team**. Give B the one-time invitation link privately. B accepts it with their own password, logs in, and issues a personal API key in **API keys**. Copy it once and store it privately.
3. Configure an OpenAI-compatible provider key during setup. As A, ask **Chat**: “Create a product called Gateway Demo October with a price of 499.00.” The chat uses the gateway's MCP endpoint as A. Tool cards link execution to the audit log.
4. On the storefront, add the created product to the cart and complete checkout using Cash on delivery. Use clearly fictitious test customer information. Confirm the resulting order in WooCommerce admin.
5. Ask “What orders came in today?” and match the real order ID. Ask the multi-source prompt below. Inspect **Audit** and the execution detail for user attribution, duration and outcome.

```text
Review today's orders. Which COD orders need verification before fulfillment,
and what does our merchant policy say to do next? Show order IDs and policy versions.
```

Members can use read tools on sources permitted for members. WooCommerce `create_product` and `update_order_status` are admin-only and are hidden from a member's catalog. Backend admission checks also reject direct forged calls. An admin must review what new tools do before enabling a new source for members; arbitrary third-party write permissions are not automatically inferred from descriptions.

## Demonstrate Order review

Open **Order review** as a member and select **Review today’s orders**. The saved review identifies its latest-eight-order scope, store timezone, three sources, fixture versions and original reviewer audit references. It does not change the store. Admins can inspect member reviews and approve a specific `processing` COD → `on-hold` proposal only after explicit acknowledgement and fresh order/source checks.

Use **Safety rehearsal** to explore the role, changed-order, missing-source and expiry conditions without making tool calls or store changes. Actual approval rechecks live state; simulation never grants permission. A repeat acknowledgement returns the saved result, and an uncertain action blocks another proposal for that order. This extra workflow does not replace the required live LLM chat demonstration.

For opt-in live verification, create two private JSON login files outside version control with mode `0600`. The admin file contains `admin_email` and `admin_password`; the member file contains `email` and `password`. Use accounts in an isolated test deployment. Pass their paths explicitly; no credentials are supplied in this repository.

```bash
uv run python backend/tests/live_order_review.py --credentials path/to/admin.json --member-credentials path/to/member.json
kubectl --context k3d-commerce-gateway-review rollout restart deployment/gateway -n commerce-app
kubectl --context k3d-commerce-gateway-review rollout status deployment/gateway -n commerce-app --timeout=120s
uv run python backend/tests/live_order_review.py --credentials path/to/admin.json --member-credentials path/to/member.json --resume-evidence .local/evidence/order-review.json --evidence .local/evidence/review-persistence.json
```

The first command deliberately creates a synthetic COD order and holds only that new order during the explicit admin test. The resume command checks persistence and inert replay without creating another order or write. Live scripts are opt-in and are not collected by `pytest`; new evidence is written under ignored `.local/evidence/` by default. The [runbook](docs/demo-runbook.md) covers the core two-user flow and bounded failure checks.

## Connect an external MCP client as B

Configure only the gateway URL and B's personal key. The project speaks Streamable HTTP using the official Python SDK. This example uses environment-variable interpolation supported by Claude Code; use your installed client's equivalent secure configuration.

```json
{
  "mcpServers": {
    "commerce-gateway": {
      "type": "http",
      "url": "http://app.gateway.test/mcp",
      "headers": {"Authorization": "Bearer ${URUMI_GATEWAY_KEY}"}
    }
  }
}
```

Use `http://app.gateway.test:8080/mcp` if you selected the alternate local port. Put B's key in `URUMI_GATEWAY_KEY` through a private shell prompt or your client's secret mechanism; never commit it to `.mcp.json`. List the tools and try the multi-source prompt. With MCP Inspector, manual tool calls prove routing and authentication; demonstrate the natural-language multi-source prompt in a model-capable external client as well.

For a private protocol check:

```bash
uv run python scripts/smoke-mcp.py --url http://app.gateway.test/mcp
```

The script privately requests a key and prints only tool names and success/error state. Revoke B's key as A, then retry on the same client: the next request must fail. Disable a server and refresh the external client catalog: its tools must disappear. See [the two-user demo runbook](docs/demo-runbook.md).

## Validate and explain the project

```bash
uv run pytest
npm --prefix frontend run build
uv run bash scripts/validate-chart.sh
bash scripts/build-images.sh
```

The chart check renders local and production profiles and checks probes, resources, persistent storage, private upstream Services and scoped RBAC. It does not prove live NetworkPolicy enforcement or a real checkout. GitHub Actions repeats backend tests, the frontend build, Helm validation and image builds; workflow inclusion does not mean remote CI has run.

Read [system design and tradeoffs](docs/system-design.md), [threat model](docs/threat-model.md), [production and recovery](docs/production.md), [versions](docs/versions.md), [implemented differentiators](docs/standouts.md), and [limitations](docs/limitations.md). Requirements follow the supplied Urumi internship assignment.

The [AI assistance note](docs/ai-usage.md) records the use of implementation and verification assistance.

For frontend-only development, run `npm --prefix frontend run dev`; Vite forwards `/api` and `/mcp` to `127.0.0.1:8000`. Set the backend's `PUBLIC_ORIGIN=http://localhost:5173`. The optional Compose file supports API/fixture development; full acceptance uses Kubernetes.

## Production-like VPS

The same `deploy/helm/commerce-gateway` chart handles local k3d and VPS k3s. Production changes are image repository/tag, DNS hosts, TLS Secrets, storage sizes/class, secure cookies, and the control-plane endpoint allowed by NetworkPolicy. No production credentials are bundled. [Follow the VPS runbook](docs/production.md) to prepare values and Secrets, deploy, back up state, and upgrade safely.

This implementation intentionally concentrates on one team, one store and one gateway replica. OAuth, arbitrary hosted containers, multi-store provisioning and HA are future extensions. The differentiators are enforced read/write permissions, private credential storage with narrow RBAC, bounded failure handling, an explicit execution record, and a reproducible stateful deployment.
