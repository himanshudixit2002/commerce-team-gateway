import json

import pytest
from fastapi import HTTPException

from app.config import Settings
from app.security import validate_endpoint


def policy():
    return Settings(_env_file=None, allowed_upstream_endpoints=json.dumps([
        "http://store-mcp.internal:8000/mcp", "https://reports.internal:8443/api/tools"
    ]))


def test_approved_endpoints_can_use_different_streamable_http_paths_and_ports():
    assert validate_endpoint("https://reports.internal:8443/api/tools", policy()) == "https://reports.internal:8443/api/tools"
    assert validate_endpoint("http://store-mcp.internal:8000/mcp", policy()) == "http://store-mcp.internal:8000/mcp"


@pytest.mark.parametrize("url", [
    "http://reports.internal:8000/mcp", "https://store-mcp.internal:8443/api/tools",
    "http://reports.internal:8443/api/tools", "https://reports.internal:8443/api/other",
    "https://reports.internal:8443/api/tools/", "https://key:secret@reports.internal:8443/api/tools",
    "https://reports.internal:8443/api/tools?key=secret", "https://reports.internal:8443/api/tools#x",
    "file:///etc/passwd", "https://reports.internal:8443/../api/tools", "https://reports.internal:8443/api\\tools",
    "https://reports.internal:8443/api/tools\r\nX-API-Key:secret",
])
def test_approval_never_forms_a_cartesian_product_or_permits_credential_urls(url):
    with pytest.raises(HTTPException) as error:
        validate_endpoint(url, policy())
    assert error.value.status_code == 422


def test_metadata_addresses_are_blocked_even_if_operator_accidentally_lists_them():
    settings = Settings(_env_file=None, allowed_upstream_endpoints='["http://169.254.169.254:80/mcp"]')
    with pytest.raises(HTTPException) as error:
        validate_endpoint("http://169.254.169.254/mcp", settings)
    assert error.value.status_code == 422


def test_invalid_operator_config_is_an_availability_error_not_permissive_fallback():
    settings = Settings(_env_file=None, allowed_upstream_endpoints='{"host":"reports.internal"}')
    with pytest.raises(HTTPException) as error:
        validate_endpoint("http://localhost:8000/mcp", settings)
    assert error.value.status_code == 503


@pytest.mark.parametrize("approved", ["https://secret@reports.internal:8443/api/tools", "https://reports.internal:8443/api/tools?token=private"])
def test_misconfigured_credential_endpoint_does_not_silently_approve_its_stripped_url(approved):
    settings = Settings(_env_file=None, allowed_upstream_endpoints=json.dumps([approved]))
    with pytest.raises(HTTPException) as error:
        validate_endpoint("https://reports.internal:8443/api/tools", settings)
    assert error.value.status_code == 503
