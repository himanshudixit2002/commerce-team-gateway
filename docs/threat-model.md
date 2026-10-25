# Threat model

Assets are upstream credentials, personal API keys, WordPress/WooCommerce state, team sessions, tool outputs and audit records. Trust boundaries are browser/client → gateway; gateway → untrusted MCP sources; Woo adapter → store; gateway → model provider; and workload → Kubernetes API. The platform has one team; it is not a general multi-tenant isolation platform.

## A member uses a shared upstream credential

The member never receives the upstream key, but allowed tool calls still use its authority. Hiding a credential does not make its operations safe. The gateway filters the member catalog and checks each dispatch. Built-in store writes (`create_product`, `update_order_status`) are admin-only. Members cannot manage sources/team members or revoke another member's keys. An admin can permit members to use a source; admins must inspect all tools of newly connected servers because the implementation does not infer a general write policy from arbitrary names/descriptions.

Gateway tokens authenticate the local actor; upstream tokens authenticate the integration. The outbound credential header is constructed from the server-side Secret. Incoming Authorization, cookies and client headers are never forwarded to upstreams. Otherwise a malicious upstream could harvest a user's gateway key and call other integrations as them.

Revocation is checked against PostgreSQL on subsequent MCP requests and again on tool admission. A call already admitted may be in flight when its key is revoked. Revocation does not retroactively undo a WooCommerce operation.

## Malicious URLs and upstreams

The default deployment accepts only three exact internal MCP endpoint URLs. Registration matches an approved scheme/host/port/path tuple and rejects credentials in URLs, fragments, disallowed endpoints and unsafe paths. Redirect following is disabled. NetworkPolicy limits the resulting reachable destinations. This intentionally constrains the admin URL feature to an operator-approved perimeter; connecting a new endpoint needs an explicit URL approval and matching egress change. It does not claim arbitrary internet MCP URLs are safe.

The Kubernetes API is reachable by the gateway solely to handle credential Secrets. Its ServiceAccount RBAC is scoped to Secret verbs in `commerce-credentials`; it has no permission to read store/database/provider secrets in the other namespaces. Within the dedicated credential namespace it can read/delete any credential Secret. A gateway compromise therefore exposes all integrations' credentials. Kubernetes RBAC cannot restrict dynamically created names by a label selector; separate namespaces/keys per team would be needed for multi-tenancy.

An MCP tool's description or result may attempt prompt injection. The agent's system instruction treats tool material as untrusted data; its executor permits only the advertised names and routes through current gateway policy. Instructions reduce risk but do not prove prompt injection prevention. A model provider receives the user's message and returned tool data. Use fictitious orders in demonstrations and choose provider/retention settings before using real customer data. Tool result projections omit customer addresses and payment credentials; they may still include operational data.

Schema and result size limits, source timeouts, independent refresh, and concurrency budgets limit denial of service. A dead source is isolated. A compromised allowed upstream may still return misleading facts or exhaust its own allotted time/resources. Merchant policy fixtures have explicit versions so their provenance can be inspected.

## Team/browser risks

Order review adds a narrow deterministic action boundary. Source prose cannot select the operation: the reviewed rule must match processing COD → on-hold, and approval requires the current admin plus explicit acknowledgement. Whole-content fingerprints, source bindings, the store revision timestamp and a fifteen-minute window constrain stale evidence. The read-only rehearsal is deliberately separate and cannot grant approval. The ordinary admin MCP tools retain their existing permissions; this workflow does not claim to require its acknowledgement for every possible admin tool call.

An action claim is committed before dispatch. Single-worker order locks prevent concurrent different reviews of the same order, and persisted APPLYING/UNKNOWN actions block blind retries after interruption. These safeguards do not create an atomic transaction with WooCommerce, prove live fixture facts, or prevent a database administrator from modifying evidence. Missing sources and malformed data remain explicit failure states.

Dashboard sessions are HttpOnly cookies; state-changing requests enforce the configured origin/CSRF boundary. Production cookies are Secure behind HTTPS. Invitation and API key values are shown only when issued and are not recoverable from database hashes. Frontend authorization improves usability; backend roles enforce access. Concurrent users never share a global mutable actor. Normal members see their permitted records; admins can inspect all execution history.

Local public HTTP is a development compromise; use HTTPS for any non-local deployment. Do not screen-record invitation tokens, provider keys, personal keys, bootstrap passwords or Secret contents. Do not log full request headers or plaintext tool results.

## Remaining risks

- Standard NetworkPolicy is L3/L4 and does not implement an FQDN provider allowlist. Gateway public HTTPS egress is enabled for its model provider; a controlled egress proxy or capable CNI is a production improvement.
- The private CA signing key is discarded after initial issuance. Rotate by generating a replacement CA/server pair, updating the Secret and restarting the Woo/WordPress deployments together. There is no automated private PKI rotation.
- WordPress and database initialization retain official-image root behavior. Non-root Python/frontend and default-deny networking reduce, but do not eliminate, workload compromise risk.
- Single-node disks, manually configured public TLS, no distributed rate-limit coordination and no OAuth are deliberate scope limits.
- Audit data is not cryptographically tamper-evident. A database/gateway administrator can alter it. Backup retention and immutable external audit export would strengthen this boundary.

Prove actual denial paths against the running cluster with the acceptance runbook; manifests alone are not evidence that the CNI enforces them.
