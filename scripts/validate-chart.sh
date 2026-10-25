#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
helm_bin="${HELM_BIN:-helm}"
python_bin="${PYTHON_BIN:-}"
if [[ -z "$python_bin" ]]; then
  if [[ -x .venv/bin/python ]]; then python_bin=.venv/bin/python; else python_bin=python3; fi
fi
"$helm_bin" lint deploy/helm/commerce-gateway -f deploy/helm/commerce-gateway/values-local.yaml
output="$(mktemp -d)"
trap 'rmdir "$output" 2>/dev/null || true' EXIT
"$helm_bin" template commerce deploy/helm/commerce-gateway -f deploy/helm/commerce-gateway/values-local.yaml > "$output/local.yaml"
"$helm_bin" template commerce deploy/helm/commerce-gateway -f deploy/helm/commerce-gateway/values-prod.yaml --set-json 'networkPolicy.apiCidrs=["10.43.0.1/32","203.0.113.10/32"]' > "$output/prod.yaml"
"$helm_bin" template commerce deploy/helm/commerce-gateway -f deploy/helm/commerce-gateway/values-local.yaml -f deploy/helm/commerce-gateway/values-approved-source.example.yaml > "$output/approved-source.yaml"
"$python_bin" scripts/check-manifests.py "$output/local.yaml" "$output/prod.yaml" "$output/approved-source.yaml"
echo "Rendered manifests: $output (contains no Secret values)"
