"""Launch with uvicorn app.upstreams.main:app; secrets are injected at runtime."""

import os

from .common import create_upstream_app
from .woocommerce import WooConfig


def app_from_environment():
    kind = os.environ.get("UPSTREAM_KIND", "woocommerce")
    token = os.environ.get("MCP_UPSTREAM_TOKEN", "")
    hosts = [host.strip() for host in os.environ.get("MCP_ALLOWED_HOSTS", "").split(",") if host.strip()]
    config = None
    if kind in ("woo", "woocommerce"):
        config = WooConfig(
            url=os.environ.get("WOO_URL", ""), consumer_key=os.environ.get("WOO_CONSUMER_KEY", ""),
            consumer_secret=os.environ.get("WOO_CONSUMER_SECRET", ""), ca_file=os.environ.get("WOO_CA_FILE") or None,
            timezone=os.environ.get("STORE_TIMEZONE", "UTC"),
        )
    return create_upstream_app(kind, token, woo_config=config, allowed_hosts=hosts or None)


app = app_from_environment()
