# Honest scope and limitations

The project implements the core single-team, single-store system and concentrates on permission enforcement, credentials, audit detail, independent failure handling and reproducible Kubernetes deployment. The live verification record is the authority for what has actually been demonstrated.

- A live LLM tool loop requires a real configured provider/model. Deterministic/mock-provider tests verify orchestration but do not prove model quality or the required live demo.
- A production Helm profile and runbook do not constitute a VPS deployment. Public DNS, certificate issuance, registry publishing, backups and restore rehearsals remain operator responsibilities until recorded as verified.
- The local test topology is single-node k3s, one backend replica/worker and local-path storage. It is not HA and does not survive disk/node loss without backups. Distributed admission/rate limits and session notification behavior across replicas are unverified.
- New URL registration is intentionally limited to operator-approved exact scheme/host/port/path tuples. Additional endpoints can use custom paths and ports through Helm values; the default approval list admits the three internal services. A new source requires matching endpoint approval, network rules and trusted TLS where applicable. Arbitrary third-party internet registration is not enabled.
- Built-in member permission rejects the two store writes. Admins must evaluate newly registered third-party tools before granting members access; there is no universal semantic write classification or per-user policy editor.
- Handbook and fulfillment servers are versioned demo merchant fixtures. They are useful independent tools but not external live logistics services.
- Store email delivery is not configured. COD checkout/order persistence works independently; a demo warning about missing sendmail is not a working email notification feature.
- Python/frontend are non-root; official WordPress/database initialization retains root behavior. Standard NetworkPolicy constrains addresses/ports and cannot alone enforce a public provider hostname allowlist.
- Kubernetes Secrets require cluster encryption at rest to provide encrypted persistence. Local CA/public certificates and initial built-in credentials have manual rotation procedures.
- The WordPress web-root PVC retains installed core/plugin files. A new store image alone does not update those files; offline maintenance, package/schema migration and restore rehearsals are required. Automated store package upgrades have not been implemented.
- No OAuth, multi-store provisioning, arbitrary container hosting, large-catalog search broker, production SSO, billing, or automated submission is included.
- Product/order writes do not offer exactly-once semantics. A timeout can leave an UNKNOWN outcome requiring inspection before retry. Audit is durable but not tamper-evident against the operator.
- Order review is a deterministic additional workflow, not proof of a live LLM run. It reviews the latest eight-order page, expires after fifteen minutes, uses explicitly labeled demo policy/stock, and permits only an acknowledged processing COD → on-hold change. It does not verify addresses, live stock, payment acceptance, dispatch or refunds.
- Per-order review locks are local to the verified single worker. Conditional database claims and persisted uncertainty barriers survive restarts, but WooCommerce's ordinary GET→PUT still has a race with other store actors. UNKNOWN actions require operator inspection; the UI does not provide an override/retry.
- The local midnight filter correction was tested against the installed classic WordPress/WooCommerce storage setup. HPOS, store version upgrades and extensions need equivalent real date-boundary checks.

Do not label an outstanding demonstration item as passed by reading the implementation. The acceptance checklist exists to make those gaps concrete and repeatable.
