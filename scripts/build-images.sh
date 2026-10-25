#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
tag="${IMAGE_TAG:-0.2.0}"
store_tag="${STORE_IMAGE_TAG:-0.1.0}"
docker build -t "commerce-backend:$tag" -f backend/Dockerfile .
docker build -t "commerce-dashboard:$tag" -f frontend/Dockerfile .
docker build -t "commerce-store:$store_tag" -f deploy/store/Dockerfile .
