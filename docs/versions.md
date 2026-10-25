# Build baseline

Application packages are locked in root `uv.lock`; frontend packages are locked in `frontend/package-lock.json`. Use `uv sync --frozen` and `npm ci`. Docker build files and Helm values pin release tags. Registry tags can be republished: record immutable image digests for the final release and deploy the same built artifacts on local/VPS.

Observed Python environment for this build:

- Python 3.12; official MCP Python SDK 2.3.0.
- FastAPI 0.143.0, Uvicorn 0.54.0, SQLAlchemy 2.1.4, Kubernetes client 35.0.0.
- LangGraph 1.2.14, Alembic 1.20.0, HTTPX 0.28.1; the current MCP SDK transport uses HTTPX2 2.13.1.

Pinned infrastructure baseline:

- k3d 5.8.3; k3s image `rancher/k3s:v1.34.1-k3s1`; Helm 3.19.0.
- WordPress `7.1.3-php8.3-apache`; WP-CLI `cli-2.12.0-php8.3` copied into the store image.
- WooCommerce 11.2.0 official release ZIP. SHA-256: `14e7539a4988c3654c637804301b430b30530d3421558313949cd2998d57cfa5`.
- PostgreSQL `16.15-bookworm`; MariaDB `11.4.13`; private TLS Nginx `1.30.5-alpine`.
- CI Node 22.20.0 and uv0.9.3 (matching the backend Docker dependency installer). Frontend build uses `node:22-alpine` locked to manifest `sha256:0a7108bf6c7bf5de370ffb1a3ed6be93d405b43ff159f681a8d18c0e2bc2e402`; frontend runtime uses `nginxinc/nginx-unprivileged:1.28-alpine` locked to manifest `sha256:7377697a821c131a924a7105fafbe7414db4e9fcc77a6f08f776f33f141ec3f8`.

WordPress and WP-CLI tag manifests were retrieved from [official Docker image definitions](https://github.com/docker-library/official-images/blob/master/library/wordpress); MariaDB/PostgreSQL/Nginx from their [official image repository](https://github.com/docker-library/official-images). WooCommerce comes from [its official release repository](https://github.com/woocommerce/woocommerce/releases/tag/11.2.0). The plugin ZIP checksum is checked during Docker build. These are selected pinned versions, not a promise of perpetual security compatibility.

Record the actually demonstrated external client version and negotiated MCP protocol revision in `verification.md`. The source uses SDK transport implementations rather than hand-built JSON-RPC framing. Do not assume an old client and the current SDK negotiate the same protocol without a compatibility run.

The verified local extension uses Helm chart/app release 0.2.0, backend/dashboard image tags 0.2.0, unchanged store tag 0.1.0, and database migration 0002. Final local Docker image identities are:

- Backend: `sha256:00021418dd5bcd057fa312272889a185a51e65b431003d6c5b70b80b9fa273d4`.
- Dashboard: `sha256:e0d917eef2fb529ee85f1b88ce0c41696f83fdc9b020840d63fde9147804f531`.

These are local build identities, not a published registry location. The deployed dashboard assets are `index-B77we7Yi.js` and `index-DxWCbO-W.css`. No VPS/registry publication is implied.
