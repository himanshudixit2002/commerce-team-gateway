.PHONY: check test frontend helm images local-up
check: test frontend helm
test:
	uv run --frozen pytest
frontend:
	npm --prefix frontend ci
	npm --prefix frontend run build
helm:
	uv run --frozen bash scripts/validate-chart.sh
images:
	bash scripts/build-images.sh
local-up:
	bash scripts/local-up.sh
