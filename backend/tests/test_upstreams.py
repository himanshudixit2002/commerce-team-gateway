"""Adapter and real SDK Streamable HTTP checks without pretending fixtures are a store."""

from __future__ import annotations

import base64
import json
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import httpx
import httpx2
import pytest
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from pydantic import ValidationError

from app.upstreams.common import create_upstream_app
from app.upstreams.merchant import FulfillmentAdapter, FulfillmentInput, HandbookAdapter, PolicyInput, SearchInput
from app.upstreams.woocommerce import (
    MAX_RESPONSE_BYTES, AdapterError, CreateProductInput, GetOrderInput, ListOrdersInput, ListProductsInput,
    UpdateOrderInput, WooCommerceAdapter, WooConfig, today_window,
)


@pytest.fixture
def anyio_backend():
    return "asyncio"


def config(**updates):
    return WooConfig(**{"url": "https://store.internal", "consumer_key": "ck-test", "consumer_secret": "cs-test", **updates})


PRODUCT = {"id": 42, "name": "Gateway mug", "sku": "CTG-MUG", "price": "19.95", "status": "publish", "stock_status": "instock"}
ORDER = {
    "id": 7, "status": "processing", "currency": "USD", "total": "19.95", "payment_method": "cod",
    "date_created": "2026-10-08T15:30:00", "date_created_gmt": "2026-10-08T10:00:00",
    "line_items": [{"product_id": 42, "name": "Gateway mug", "sku": "CTG-MUG", "quantity": 1, "total": "19.95", "meta_data": [{"secret": "hidden"}]}],
    "billing": {"email": "private@example.com", "address_1": "private address"}, "shipping": {"first_name": "Sensitive"},
    "customer_note": "secret note", "order_key": "wc_order_secret", "customer_id": 12,
}
PAGE_HEADERS = {"X-WP-Total": "1", "X-WP-TotalPages": "1"}


@pytest.mark.parametrize("url", ["http://store", "https://key:secret@store", "https://store?consumer_secret=hidden", "https://store/#frag", "https://store/wp-json/wc/v3", "https://store/../other", "file:///etc/passwd"])
def test_config_rejects_unsafe_store_urls(url):
    with pytest.raises(ValueError):
        config(url=url)


def test_config_never_repr_credentials_and_rejects_timezone():
    assert "ck-test" not in repr(config())
    assert "cs-test" not in repr(config())
    with pytest.raises(ValueError, match="IANA"):
        config(timezone="unknown/zone")


@pytest.mark.parametrize("price", ["NaN", "Infinity", "-1", "1e2", "1.234", "01.20", " 2.00", 19.95, True])
def test_money_rejects_float_and_ambiguous_formats(price):
    with pytest.raises(ValidationError):
        CreateProductInput(name="Mug", price=price)


@pytest.mark.parametrize(("day", "hours", "start", "end"), [
    ("2026-03-08T16:00:00+00:00", 23, "2026-03-08T05:00:00+00:00", "2026-03-09T04:00:00+00:00"),
    ("2026-11-01T16:00:00+00:00", 25, "2026-11-01T04:00:00+00:00", "2026-11-02T05:00:00+00:00"),
])
def test_today_is_a_store_calendar_day_across_dst(day, hours, start, end):
    actual_start, actual_end = today_window(datetime.fromisoformat(day), "America/New_York")
    assert actual_start.isoformat() == start
    assert actual_end.isoformat() == end
    assert (actual_end - actual_start).total_seconds() == hours * 3600


@pytest.mark.anyio
async def test_create_posts_only_approved_fields_with_exact_decimal_and_https_basic():
    captured = []

    async def handle(request):
        captured.append(request)
        return httpx.Response(201, json={**PRODUCT, "billing": "hidden"})

    adapter = WooCommerceAdapter(config(), transport=httpx.MockTransport(handle))
    try:
        result = await adapter.create_product(CreateProductInput(name=" Mug ", price="19.9", sku="CTG-MUG"))
        request = captured[0]
        assert str(request.url) == "https://store.internal/wp-json/wc/v3/products"
        assert request.headers["Authorization"] == "Basic " + base64.b64encode(b"ck-test:cs-test").decode()
        assert json.loads(request.content) == {"name": "Mug", "type": "simple", "status": "publish", "regular_price": "19.90", "sku": "CTG-MUG"}
        assert result["price"] == "19.95"
        assert "billing" not in result
    finally:
        await adapter.close()


@pytest.mark.anyio
async def test_list_products_honest_pagination_and_search_query():
    async def handle(request):
        assert request.url.params["search"] == "mug & spoon"
        assert request.url.params["page"] == "2"
        return httpx.Response(200, json=[PRODUCT], headers={"X-WP-Total": "31", "X-WP-TotalPages": "4"})

    adapter = WooCommerceAdapter(config(), transport=httpx.MockTransport(handle))
    try:
        page = await adapter.list_products(ListProductsInput(search="mug & spoon", page=2, per_page=10))
        assert page == {"items": [PRODUCT], "page": 2, "per_page": 10, "total": 31, "total_pages": 4, "has_more": True}
    finally:
        await adapter.close()


@pytest.mark.anyio
async def test_today_filter_uses_store_timezone_and_omits_customer_data():
    async def handle(request):
        assert request.url.params["after"] == "2026-10-07T18:29:59"
        assert request.url.params["before"] == "2026-10-08T18:30:00"
        assert request.url.params["dates_are_gmt"] == "true"
        # Include exact midnight and a next-day row from an inclusive Woo variant.
        return httpx.Response(200, json=[ORDER, {**ORDER, "id": 8, "date_created_gmt": "2026-10-07T18:30:00"},
                                         {**ORDER, "id": 9, "date_created_gmt": "2026-10-08T18:30:00"}],
                              headers={"X-WP-Total": "3", "X-WP-TotalPages": "1"})

    adapter = WooCommerceAdapter(config(timezone="Asia/Kolkata"), transport=httpx.MockTransport(handle),
                                 clock=lambda: datetime(2026, 10, 8, 10, tzinfo=UTC))
    try:
        result = await adapter.list_orders(ListOrdersInput(today=True))
        assert [item["id"] for item in result["items"]] == [7, 8]
        assert result["date_range"] == {"start_inclusive": "2026-10-07T18:30:00Z", "end_exclusive": "2026-10-08T18:30:00Z", "store_timezone": "Asia/Kolkata"}
        output = json.dumps(result)
        for private in ("billing", "shipping", "private@example.com", "customer_id", "customer_note", "order_key", "meta_data"):
            assert private not in output
    finally:
        await adapter.close()


@pytest.mark.anyio
async def test_store_midnight_order_is_not_lost_to_wordpress_gmt_filter_timezone_conversion():
    new_order = {**ORDER, "id": 20, "date_created": "2026-10-09T00:05:07", "date_created_gmt": "2026-10-08T18:35:07"}
    previous_order = {**ORDER, "id": 19, "date_created": "2026-10-08T22:46:42", "date_created_gmt": "2026-10-08T17:16:42"}

    def wp_date_query_clock(value):
        # Model the observed WP_Date_Query behavior: an explicit offset gets
        # converted to site time before comparing raw post_date_gmt fields.
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed.astimezone(ZoneInfo("Asia/Kolkata")).replace(tzinfo=None) if parsed.tzinfo else parsed

    async def handle(request):
        assert request.url.params["dates_are_gmt"] == "true"
        lower = wp_date_query_clock(request.url.params["after"])
        upper = wp_date_query_clock(request.url.params["before"])
        rows = [row for row in (new_order, previous_order) if lower < datetime.fromisoformat(row["date_created_gmt"]) < upper]
        return httpx.Response(200, json=rows, headers={"X-WP-Total": str(len(rows)), "X-WP-TotalPages": "1" if rows else "0"})

    adapter = WooCommerceAdapter(config(timezone="Asia/Kolkata"), transport=httpx.MockTransport(handle),
                                 clock=lambda: datetime(2026, 10, 8, 18, 35, tzinfo=UTC))
    try:
        page = await adapter.list_orders(ListOrdersInput(today=True))
        assert [row["id"] for row in page["items"]] == [20]
        assert page["date_range"]["start_inclusive"] == "2026-10-08T18:30:00Z"
        assert page["date_range"]["end_exclusive"] == "2026-10-09T18:30:00Z"
    finally:
        await adapter.close()


@pytest.mark.anyio
async def test_order_reads_and_status_writes_use_numeric_path_and_only_status():
    requests = []

    async def handle(request):
        requests.append(request)
        return httpx.Response(200, json=ORDER)

    adapter = WooCommerceAdapter(config(), transport=httpx.MockTransport(handle))
    try:
        assert (await adapter.get_order(GetOrderInput(order_id=7)))["id"] == 7
        await adapter.update_order_status(UpdateOrderInput(order_id=7, status="completed"))
        assert requests[0].method == "GET"
        assert requests[1].method == "PUT"
        assert requests[1].url.path == "/wp-json/wc/v3/orders/7"
        assert json.loads(requests[1].content) == {"status": "completed"}
    finally:
        await adapter.close()


@pytest.mark.anyio
async def test_invalid_date_arguments_fail_before_network():
    async def handle(request):
        pytest.fail("Invalid date arguments must not send a request")

    adapter = WooCommerceAdapter(config(), transport=httpx.MockTransport(handle))
    try:
        with pytest.raises(AdapterError, match="cannot be combined"):
            await adapter.list_orders(ListOrdersInput(today=True, after="2026-10-08T00:00:00Z"))
        with pytest.raises(AdapterError, match="precede"):
            await adapter.list_orders(ListOrdersInput(after="2026-10-09T00:00:00Z", before="2026-10-08T00:00:00Z"))
        with pytest.raises(ValidationError):
            ListOrdersInput(after="2026-10-08T00:00:00")
    finally:
        await adapter.close()


@pytest.mark.anyio
@pytest.mark.parametrize("status,code", [(302, "redirect_rejected"), (401, "store_auth_failed"), (403, "store_auth_failed"), (404, "not_found"), (500, "store_error")])
async def test_upstream_http_errors_and_redirects_are_redacted(status, code):
    calls = []

    async def handle(request):
        calls.append(request)
        return httpx.Response(status, headers={"Location": "https://evil.test/?secret=cs-test"}, text="cs-test secret body private@example.com")

    adapter = WooCommerceAdapter(config(), transport=httpx.MockTransport(handle))
    try:
        with pytest.raises(AdapterError) as error:
            await adapter.list_products(ListProductsInput())
        assert error.value.code == code
        assert "cs-test" not in str(error.value)
        assert "private@example.com" not in str(error.value)
        assert len(calls) == 1
        assert not error.value.outcome_unknown
    finally:
        await adapter.close()


@pytest.mark.anyio
async def test_write_timeout_reports_unknown_without_retry_or_leaking_credential():
    calls = []

    async def handle(request):
        calls.append(request)
        raise httpx.ReadTimeout("cs-test at https://secret.test", request=request)

    adapter = WooCommerceAdapter(config(), transport=httpx.MockTransport(handle))
    try:
        with pytest.raises(AdapterError) as error:
            await adapter.create_product(CreateProductInput(name="Mug", price="1.00"))
        assert error.value.outcome_unknown
        assert error.value.code == "store_timeout"
        assert "cs-test" not in str(error.value)
        assert len(calls) == 1
    finally:
        await adapter.close()


@pytest.mark.anyio
async def test_write_server_error_and_invalid_success_are_unknown():
    for response in (httpx.Response(500, text="consumer_secret=cs-test"), httpx.Response(201, json={"id": "invalid"})):
        adapter = WooCommerceAdapter(config(), transport=httpx.MockTransport(lambda request: response))
        try:
            with pytest.raises(AdapterError) as error:
                await adapter.create_product(CreateProductInput(name="Mug", price="1.00"))
            assert error.value.outcome_unknown
            assert "cs-test" not in str(error.value)
        finally:
            await adapter.close()


@pytest.mark.anyio
async def test_oversized_response_is_bounded():
    adapter = WooCommerceAdapter(config(), transport=httpx.MockTransport(lambda request: httpx.Response(200, content=b"x" * (MAX_RESPONSE_BYTES + 1))))
    try:
        with pytest.raises(AdapterError) as error:
            await adapter.list_products(ListProductsInput())
        assert error.value.code == "response_too_large"
    finally:
        await adapter.close()


@pytest.mark.anyio
async def test_demo_sources_are_independent_and_reject_pii_and_duplicate_sku_bypass():
    handbook = HandbookAdapter()
    fulfillment = FulfillmentAdapter()
    assert (await handbook.search(SearchInput(query="dispatch")))["demo_data"] is True
    assert (await handbook.get_policy(PolicyInput(policy_id="dispatch")))["policy"]["id"] == "dispatch"
    assert (await fulfillment.search(SearchInput(query="CTG-MUG")))["items"][0]["available"] == 24
    order = {"id": 7, "status": "processing", "line_items": [{"sku": "CTG-MUG", "quantity": 13}, {"sku": "CTG-MUG", "quantity": 13}]}
    result = await fulfillment.check_fulfillment(FulfillmentInput(order_summary=order))
    assert result["eligible_for_manual_review"] is False
    assert result["checks"][0]["requested"] == 26
    assert result["demo_data"] is True
    with pytest.raises(ValidationError):
        FulfillmentInput(order_summary={**order, "billing": {"email": "private@example.com"}})
    unknown = await fulfillment.check_fulfillment(FulfillmentInput(order_summary={"id": 8, "status": "processing", "line_items": [{"sku": "NEW", "quantity": 1}]}))
    assert unknown["eligible_for_manual_review"] is False
    assert "verify live stock" in unknown["blocking_reasons"][0]


@pytest.mark.anyio
async def test_real_sdk_streamable_http_catalog_call_auth_and_origin_boundary():
    token = "gateway-only-token-0123456789abcdef"
    app = create_upstream_app("handbook", token, allowed_hosts=["upstream.test"])
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://upstream.test") as probe:
            assert (await probe.get("/health/live")).status_code == 200
            assert (await probe.get("/health/ready")).status_code == 200
            assert (await probe.post("/mcp", json={})).status_code == 401
            assert (await probe.post("/mcp", headers={"Authorization": "Bearer wrong"}, json={})).status_code == 401
            malicious = await probe.post("/mcp", headers={"Authorization": f"Bearer {token}", "Origin": "https://evil.test"}, json={})
            assert malicious.status_code == 403
        async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), headers={"Authorization": f"Bearer {token}"}, timeout=5) as wire:
            async with Client(streamable_http_client("http://upstream.test/mcp", http_client=wire), cache=None) as client:
                tools = await client.list_tools()
                assert {tool.name for tool in tools.tools} == {"search", "get_policy"}
                result = await client.call_tool("search", {"query": "dispatch"})
                assert not result.is_error
                assert result.structured_content["demo_data"] is True
                assert result.structured_content["items"][0]["id"] == "dispatch"
                invalid = await client.call_tool("get_policy", {"policy_id": "private-credential-input", "extra": True})
                assert invalid.is_error
                assert "private-credential-input" not in str(invalid)
                # Changing the credential after discovery rejects the very next call.
                wire.headers["Authorization"] = "Bearer revoked-integration-token"
                with pytest.raises(Exception):
                    await client.call_tool("search", {"query": "returns"}, read_timeout_seconds=2)


def test_upstream_refuses_short_token():
    with pytest.raises(ValueError, match="32"):
        create_upstream_app("handbook", "short")


@pytest.mark.anyio
async def test_woo_and_fulfillment_catalogs_over_official_http_transport():
    token = "gateway-only-token-0123456789abcdef"
    woo = WooCommerceAdapter(config(), transport=httpx.MockTransport(lambda request: httpx.Response(200, json=ORDER)))
    for kind, adapter, expected in (
        ("woo", woo, {"list_products", "create_product", "list_orders", "get_order", "update_order_status"}),
        ("fulfillment", FulfillmentAdapter(), {"search", "check_fulfillment"}),
    ):
        app = create_upstream_app(kind, token, adapter=adapter, allowed_hosts=["upstream.test"])
        async with app.router.lifespan_context(app):
            async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), headers={"Authorization": f"Bearer {token}"}, timeout=5) as wire:
                async with Client(streamable_http_client("http://upstream.test/mcp", http_client=wire), cache=None) as client:
                    tools = await client.list_tools()
                    assert {tool.name for tool in tools.tools} == expected
                    if kind == "woo":
                        writes = {tool.name for tool in tools.tools if not tool.annotations.read_only_hint}
                        assert writes == {"create_product", "update_order_status"}
                        result = await client.call_tool("get_order", {"order_id": 7})
                        assert not result.is_error
                        assert result.structured_content["id"] == 7
                        assert "billing" not in result.structured_content
                    else:
                        result = await client.call_tool("check_fulfillment", {"order_summary": {
                            "id": 7, "status": "processing", "line_items": [{"sku": "CTG-MUG", "quantity": 1}],
                        }})
                        assert not result.is_error
                        assert result.structured_content["eligible_for_manual_review"] is True
