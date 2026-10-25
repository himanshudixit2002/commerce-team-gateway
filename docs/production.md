# Production and recovery runbook

This is a deployment procedure, not evidence of a live VPS. Use a VPS you control, with sufficient memory/disk, persistent backups and a firewall. The initial topology is one k3s server. Deploying to purchased/cloud infrastructure requires the operator's credentials and cost decision.

## Prepare the target

Install a pinned supported k3s release following [official installation guidance](https://docs.k3s.io/quick-start). The local test profile uses `v1.34.1+k3s1`. Keep Traefik and the built-in NetworkPolicy controller enabled. Restrict the Kubernetes API to trusted administrative networks; allow public ports80/443 only as required. Enable [k3s Secrets encryption at rest](https://docs.k3s.io/security/secrets-encryption) and protect the kubeconfig. This project does not install the host OS, firewall or certificate manager for you.

Build the project images, tag/push them to your registry and record their digests. Copy `values-prod.yaml` to an untracked operator values file. Replace `example.invalid` hosts, `your-account` repositories and the illustrative TEST-NET control-plane CIDR. Select storage class/sizes suitable for the VPS. The `local-path` default is single-node persistent disk, not replicated storage.

Create DNS A/AAAA records for app/store hosts. Create the public TLS Secrets `gateway-public-tls` in `commerce-app` and `store-public-tls` in `commerce-store`, or configure your certificate manager to provision those names. `ingress.tls: true` references existing TLS material; it does not issue public certificates by itself.

For initial application Secrets, use the explicit target context:

```bash
python3 scripts/setup-secrets.py --context YOUR_VPS_CONTEXT --admin-email you@example.com
```

Secrets are created through stdin API manifests; values are not logged. Existing Secrets are retained, so rerunning this is not a rotation mechanism. Namespaces are marked as owned by the `commerce` Helm release in `commerce-app`. If changing namespace names, pass the script's namespace flags and matching Helm values together. The setup operator needs deployment permissions; the runtime gateway receives only the dedicated Secret Role.

The private store TLS certificate SAN must continue to match `wordpress.<store namespace>.svc.cluster.local`. Initial issuance uses a private CA and a one-year server certificate. Back up Secrets securely. The CA private key is deliberately discarded; rotation uses a new trust anchor and server certificate.

## Render, deploy, inspect

```bash
helm lint deploy/helm/commerce-gateway -f path/to/private-prod-values.yaml
helm template commerce deploy/helm/commerce-gateway -n commerce-app -f path/to/private-prod-values.yaml > /tmp/commerce-prod-render.yaml
helm upgrade --install commerce deploy/helm/commerce-gateway -n commerce-app --kube-context YOUR_VPS_CONTEXT -f path/to/private-prod-values.yaml --wait --wait-for-jobs --timeout 12m
kubectl --context YOUR_VPS_CONTEXT get pods,services,ingress,pvc -n commerce-app
kubectl --context YOUR_VPS_CONTEXT get pods,services,ingress,pvc -n commerce-store
```

Verify public TLS, secure cookies, all three private catalogs, real checkout and live model tool use with the acceptance runbook. Test unauthorized pod connectivity rather than assuming policy enforcement. Set `networkPolicy.apiCidrs` to the API Service IP and actual control-plane endpoint used after Service DNAT; CNIs differ in when they evaluate the address. Restrict the public HTTPS egress path with a provider egress proxy/CNI policy if your threat model requires an FQDN boundary.

For an operator-approved fourth internal source, add its exact service DNS hostname through `gateway.extraAllowedUpstreamHosts` and its namespace/pod selectors through `networkPolicy.additionalUpstreamPeers`, then deploy the matching source ingress policy admitting only gateway pods. The MCP port remains8000. Example values for a separately deployed reporting server:

```yaml
gateway:
  extraAllowedUpstreamHosts:
    - reporting-mcp.commerce-integrations.svc.cluster.local
networkPolicy:
  additionalUpstreamPeers:
    - namespaceSelector:
        matchLabels: {kubernetes.io/metadata.name: commerce-integrations}
      podSelector:
        matchLabels: {app: reporting-mcp}
```

The dashboard can then register that approved URL/credential. Do not add broad namespace selectors to simplify onboarding; review the source's schemas/permissions and grant the narrow endpoint required.

For a source with a custom HTTPS port/path, use the preferred exact endpoint approvals and separate egress rules described in [registry endpoint approval](registry-approval-design.md). For example, `https://reporting.merchant.example:8443/tools/stream` needs that full URL in `gateway.extraAllowedUpstreamEndpoints` and an appropriate8443 rule in `networkPolicy.additionalUpstreamRules`. The checked-in example uses a placeholder TEST-NET IP and is not a real external integration. Certificate trust is required; TLS verification must remain enabled.

## Back up before upgrading

Back up **both** databases, WordPress content, and Secrets; none substitutes for another. Store backups outside the node and encrypt/restrict them. They may contain customer data and credential hashes. Schedule and test restores on a separate cluster. A backup exists only after the command succeeds and its restore has been checked.

Illustrative logical backup commands (target context selected explicitly):

```bash
umask 077
mkdir -p .local/backups
kubectl --context YOUR_VPS_CONTEXT exec -n commerce-app postgres-0 -- sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' > .local/backups/gateway.dump
kubectl --context YOUR_VPS_CONTEXT exec -n commerce-store mariadb-0 -- sh -c 'mariadb-dump --single-transaction -u "$MARIADB_USER" -p"$MARIADB_PASSWORD" "$MARIADB_DATABASE"' > .local/backups/store.sql
kubectl --context YOUR_VPS_CONTEXT exec -n commerce-store deploy/wordpress -c wordpress -- tar -C /var/www/html -czf - wp-content > .local/backups/wp-content.tar.gz
```

Database credentials expand inside the container and are not pasted into your shell history. The destination files must remain private. Export Secrets through your approved encrypted backup/secrets-manager mechanism; do not commit an unencrypted `kubectl get secrets -o yaml` export. Check each command's status before considering the backup complete. Coordinate writes/maintenance for a consistent database+content recovery point.

## Upgrade and rollback

Record the deployed chart revision and exact image tags/digests. Review WordPress/WooCommerce release compatibility and schema migrations. Backend startup applies versioned Alembic migrations before serving; rehearse each new migration against a private restored database before changing the image. This assumes the verified one-worker deployment; parallel migration coordination across replicas is not provided. The store bootstrap reconciles configuration on every Helm revision and does not reset products/orders or passwords. It is not a generic plugin migration system.

The present chart persists the entire WordPress web root. Changing the store image alone does **not** upgrade already-installed WordPress/WooCommerce files on that PVC. A store package upgrade requires a separate reviewed maintenance procedure: back up database/content/Secrets, stage checksum-verified target packages, put the store into maintenance, perform the core/plugin upgrade, run their database migration, verify checkout/REST, then leave maintenance. Runtime store egress is denied, so an online update from the admin UI is not the intended path. Rehearse the exact offline package procedure and restore before claiming a store upgrade is tested. This initial release does not provide an automated package-upgrade Job.

After a backup and successful rehearsal on a separate cluster:

```bash
helm history commerce -n commerce-app --kube-context YOUR_VPS_CONTEXT
helm upgrade commerce deploy/helm/commerce-gateway -n commerce-app --kube-context YOUR_VPS_CONTEXT -f path/to/private-prod-values.yaml --wait --wait-for-jobs --timeout 12m
```

Run health, catalog, two-user attribution and checkout checks. A failed chart rollout may be recovered with an operator-selected prior Helm revision, but **Helm rollback does not undo database migrations or plugin state**. Do not blindly downgrade WordPress/WooCommerce against a changed database. Restore databases+content to a tested consistent backup when an incompatible schema change requires it, then deploy the compatible images. Confirm the restored key pepper still matches persisted API key hashes.

Do not uninstall the release or delete the namespace/PVCs as a recovery shortcut. The chart annotates WordPress content and namespaces with Helm `keep`; StatefulSet PVCs persist after ordinary pod replacement. Kubernetes reclaim policy and cluster deletion can still destroy storage. There is no automated destructive teardown script.

## Credential/certificate rotation

Use the dashboard's replace/clear credential operations for dynamically registered upstreams. For initial built-in tokens, rotate the source Secret and corresponding `commerce-credentials` Secret together, then restart the source; expect a bounded temporary Unreachable state. Rotate a Woo REST key by creating a new limited-purpose key in WooCommerce admin, updating the store Secret and restarting Woo MCP. Restarting a bootstrap Job with stale values may recreate an old key, so keep the stored bootstrap key coherent and revoke superseded keys deliberately.

Rotate private store TLS by replacing `tls.crt`, `tls.key`, `ca.crt` in `store-internal-tls` with a matching verified pair, then restart the WordPress proxy and Woo MCP together. Verify successful authenticated REST before discarding the previous trust material. Set calendar reminders/monitoring for certificate expiry. This manual procedure has not been claimed as an automated rotation feature.
