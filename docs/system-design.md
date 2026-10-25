# System design and tradeoffs

The gateway is an MCP server to clients and an MCP client to each upstream. The chat is a client of that same gateway endpoint, acting through a short-lived server-side key belonging to the logged-in user. It does not instantiate upstream adapters or reuse a global admin key.

```mermaid
flowchart LR
  Browser[React dashboard] --> Ingress[Public Traefik ingress]
  Client[External MCP client] --> Ingress
  Ingress --> Gateway[FastAPI API + MCP gateway]
  Gateway --> PG[(PostgreSQL users / keys / registry / audit)]
  Gateway --> Secrets[Kubernetes credential Secrets]
  Gateway --> Woo[Private WooCommerce MCP]
  Gateway --> Handbook[Private handbook MCP]
  Gateway --> Fulfillment[Private fulfillment MCP]
  Woo --> TLS[Verified private HTTPS]
  TLS --> WP[WordPress + WooCommerce]
  WP --> Maria[(MariaDB)]
  StoreBrowser[Storefront browser] --> Ingress
  Ingress --> WP
```

`commerce-app` holds gateway, dashboard and PostgreSQL. `commerce-store` holds WordPress, MariaDB, the private TLS sidecar, the WooCommerce MCP server and a bounded bootstrap Job. `commerce-integrations` holds two independent merchant MCP servers. `commerce-credentials` holds only dynamically managed upstream credentials. The gateway can perform Secret operations in this final namespace and has no Kubernetes deployment or namespace creation privilege.

Public paths are the dashboard/API and the gateway `/mcp` on the app host, plus the store on the store host. Every upstream Service is ClusterIP without an Ingress. Default-deny policies then admit only gateway pods to upstream port8000. Woo MCP can reach WordPress private port8443 and cannot reach MariaDB. The two fixture servers have DNS egress only. WordPress and the bootstrap Job alone reach MariaDB. The gateway reaches PostgreSQL, its own MCP endpoint for chat, three upstreams, the Kubernetes API and public HTTPS for the configured model provider.

WooCommerce is accessed with its supported REST API v3, using a dedicated read/write key over verified private HTTPS Basic authentication. Credentials are passed in headers; query strings and logs do not carry keys. This avoids direct SQL coupling to WooCommerce's order storage. Woo MCP returns bounded, typed projections, pagination metadata, an explicit store timezone and date windows. Fulfillment receives only the order summary supplied by its caller and never reads the store on its own. Handbook rules are fixtures with source/version identifiers.

## Catalog, routing and failures

Tool names are `<server slug>__<upstream name>`, with sanitization plus a SHA-256 suffix when normalization or truncation would lose identity. `handbook__search` and `fulfillment__search` coexist. The gateway routes by its stored catalog, not by splitting a client-supplied string and trusting the result. Duplicate final names and unsupported schemas are rejected at discovery.

Catalog refresh runs independently per source with bounded timeouts. A failed source becomes Unreachable and retains its last successful tools: an enabled unreachable source's cached tool names remain advertised so callers can receive a bounded, attributable failure. It does not fail gateway readiness or healthy source calls. Disabled sources are filtered immediately by current database state. Every dispatch checks user/key validity, source state and permissions again. External clients that cache tool lists need their refresh/reconnect command; changing the dashboard does not force every third-party UI to redraw immediately.

Discovery is limited to 100 tools per source, bounded schema size and local schema references. Upstream response data is bounded. Every tool execution has a timeout and bounded concurrency. There is no automatic retry of an uncertain write: a timeout after a store commit cannot tell us whether creating the product succeeded.

An audit row is durably started before upstream dispatch. Outcomes include successful calls, errors/denials and uncertain interrupted executions. After a gateway restart, unresolved STARTED calls become UNKNOWN. The dashboard shows safe argument shapes and identifiers rather than arbitrary prompt/customer/token strings. Audit presence is an accountability control; it is not an exactly-once guarantee.

## Decisions and consequences

- One backend and one ASGI worker keep authentication, admission, audit and chat understandable. PostgreSQL provides shared durable state; multi-replica coordination is outside the verified scope.
- Kubernetes Secrets store usable upstream credentials. Personal API keys are hashed with a server-side pepper because they need only verification. Production must enable Secrets encryption at rest and protect backups; base64 encoding alone is not encryption.
- The two auxiliary servers use useful deterministic fixtures so the three-source workflow is reproducible without external merchant accounts. Their results are demo merchant policy, not live logistics data.
- WordPress/MariaDB use the official images with persistent storage. WordPress starts with a root entrypoint and Apache serves PHP as www-data; database images also initialize their volumes before dropping privileges. Python and frontend containers run non-root. This is not a claim of fully rootless infrastructure.
- A private TLS sidecar makes REST credential transport explicit without requiring public DNS inside the cluster. Its certificate SAN is the exact internal service DNS name. CA verification is always enabled by the Woo adapter.
- The same Helm chart is used for local and production. Single-node local-path volumes survive pod replacement but do not protect against node loss. Backup/restore is necessary, and Helm rollback alone cannot reverse database schema/plugin migrations.

See [production](production.md) and [threat model](threat-model.md) for the operational limits that follow from these decisions.
