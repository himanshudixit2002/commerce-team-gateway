#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
cluster="${COMMERCE_CLUSTER:-commerce-gateway}"
tag="${IMAGE_TAG:-0.2.0}"
store_tag="${STORE_IMAGE_TAG:-0.1.0}"
http_port="${COMMERCE_HTTP_PORT:-80}"
https_port="${COMMERCE_HTTPS_PORT:-443}"
helm_bin="${HELM_BIN:-helm}"
k3d_bin="${K3D_BIN:-k3d}"
for tool in docker kubectl python3 openssl "$helm_bin" "$k3d_bin"; do
  command -v "$tool" >/dev/null || { echo "Missing prerequisite: $tool" >&2; exit 1; }
done
docker info >/dev/null
if ! "$k3d_bin" cluster list -o json | python3 -c 'import json,sys; name=sys.argv[1]; sys.exit(0 if any(x["name"] == name for x in json.load(sys.stdin)) else 1)' "$cluster"; then
  "$k3d_bin" cluster create "$cluster" --image rancher/k3s:v1.34.1-k3s1 \
    --servers 1 --agents 0 --port "$http_port:80@loadbalancer" --port "$https_port:443@loadbalancer" \
    --runtime-label 'commerce.project=commerce-team-gateway@server:*' \
    --wait --timeout 180s
else
  # Do not adopt an unrelated cluster just because its name matches.
  owner="$(docker inspect "k3d-$cluster-server-0" --format '{{index .Config.Labels "commerce.project"}}')"
  if [[ "$owner" != commerce-team-gateway ]] && ! "$helm_bin" status commerce -n commerce-app --kube-context "k3d-$cluster" >/dev/null 2>&1; then
    echo "Cluster $cluster already exists without this project's Helm release. Choose a new COMMERCE_CLUSTER and unused ports; existing resources were not changed." >&2
    exit 1
  fi
fi
context="k3d-$cluster"
kubectl --context "$context" wait --for=condition=Ready nodes --all --timeout=120s
python3 scripts/setup-secrets.py --context "$context"
bash scripts/build-images.sh
"$k3d_bin" image import -c "$cluster" "commerce-backend:$tag" "commerce-dashboard:$tag" "commerce-store:$store_tag"
# Restrict API egress to the actual node rather than a guessed Docker subnet.
node_ip="$(docker inspect "k3d-$cluster-server-0" --format '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}')"
"$helm_bin" upgrade --install commerce deploy/helm/commerce-gateway -n commerce-app \
  -f deploy/helm/commerce-gateway/values-local.yaml \
  --set "images.backend.tag=$tag,images.frontend.tag=$tag,images.wordpress.tag=$store_tag" \
  --set-string "ingress.publicPort=$([[ $http_port == 80 ]] || echo "$http_port")" \
  --set-json "networkPolicy.apiCidrs=[\"10.43.0.1/32\",\"$node_ip/32\"]" \
  --kube-context "$context" --wait --wait-for-jobs --timeout 12m
echo 'Add this hosts entry once: 127.0.0.1 app.gateway.test store.gateway.test'
echo "Dashboard: http://app.gateway.test:$http_port  Store: http://store.gateway.test:$http_port"
echo "Context: $context. No existing cluster, volumes or images were deleted."
