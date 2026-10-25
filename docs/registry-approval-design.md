# Registry endpoint approval

The registry remains operator-approved, while approved sources can use their actual Streamable HTTP scheme, port and path. This note describes the new code/chart contract; live rollout and any custom endpoint connection are recorded separately in verification.

The chart passes `ALLOWED_UPSTREAM_ENDPOINTS` as a JSON list of complete approved URLs. Defaults are the three exact private `http://<service>:8000/mcp` endpoints. `gateway.extraAllowedUpstreamEndpoints` adds deliberate approvals; the security layer matches an exact scheme/host/port/path tuple. Userinfo, query strings, fragments, control characters, unsafe dot paths and special metadata destinations remain rejected. Redirects remain blocked.

The older `extraAllowedUpstreamHosts` option remains compatible: a bare hostname adds only its `http://<hostname>:8000/mcp` endpoint. Exact endpoint configuration takes precedence over the older host/global-port fallback, so approving one URL does not approve another scheme, port or path on the same host. Merely approving an application URL is not complete network approval.

## Approve a custom endpoint through values

Use [values-approved-source.example.yaml](../deploy/helm/commerce-gateway/values-approved-source.example.yaml) as a syntax example. Replace its domain and TEST-NET IP with the approved source and the destination permitted by your CNI:

```yaml
gateway:
  extraAllowedUpstreamEndpoints:
    - https://reporting.merchant.example:8443/tools/stream
networkPolicy:
  additionalUpstreamRules:
    - to:
        - ipBlock: {cidr: 198.51.100.20/32}
      ports:
        - {port: 8443, protocol: TCP}
```

For an internal source, replace the IP peer with exact namespace/pod selectors and deploy that source's inbound policy admitting only gateway pods. `additionalUpstreamPeers` still provides the original port8000 compatibility rule; `additionalUpstreamRules` expresses separate peers/ports without widening built-ins. No additional rule is enabled by default. HTTPS requires a certificate trusted by the client for the approved hostname; this example does not provision TLS or an arbitrary private CA trust integration.

Helm validation renders the ordinary local/prod profiles and this custom endpoint example, checking both the URL approval and the8443 egress rule. Security tests must exercise exact URL success, wrong scheme/port/path on the same hostname, credential-bearing URLs, query/fragment tricks, redirects, malformed ports, encoded path ambiguity and metadata destinations. Rendered approval is not proof of a connection to that illustrative endpoint.

The admin then registers the approved URL and optional static credential in the dashboard. Credentials stay in Secrets, outside URLs. Approval does not make arbitrary URLs safe or solve DNS rebinding/FQDN egress by itself. Existing model-provider public HTTPS egress is a separate boundary; it does not constitute registry approval. TLS verification, destination policy and trust in the operator/DNS/source remain relevant.
