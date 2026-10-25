"""Our WooCommerce REST v3 adapter. No generic URL/field passthrough is exposed."""

from __future__ import annotations

import asyncio
import json
import re
import ssl
from dataclasses import dataclass, field
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal
from typing import Any, Callable, Literal
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, StrictStr, field_validator

MAX_RESPONSE_BYTES = 1_048_576
ORDER_STATUSES = ("pending", "processing", "on-hold", "completed", "cancelled", "refunded", "failed")
OrderStatus = Literal["pending", "processing", "on-hold", "completed", "cancelled", "refunded", "failed"]


class AdapterError(Exception):
    """Safe, operator-relevant error; never include raw HTTP bodies or credentials."""

    def __init__(self, code: str, message: str, *, outcome_unknown: bool = False):
        super().__init__(message)
        self.code = code
        self.outcome_unknown = outcome_unknown


class ToolInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class PaginationInput(ToolInput):
    page: StrictInt = Field(default=1, ge=1, le=10_000)
    per_page: StrictInt = Field(default=20, ge=1, le=100)


class ListProductsInput(PaginationInput):
    search: StrictStr = Field(default="", max_length=200)


class CreateProductInput(ToolInput):
    name: StrictStr = Field(min_length=1, max_length=200)
    price: StrictStr = Field(description="Non-negative decimal string, e.g. 19.95, with at most 2 decimal places.")
    sku: StrictStr | None = Field(default=None, max_length=100)

    @field_validator("name")
    @classmethod
    def name_not_empty(cls, value: str) -> str:
        if not value.strip() or any(ord(char) < 32 for char in value):
            raise ValueError("A visible product name is required")
        return value.strip()

    @field_validator("price")
    @classmethod
    def validate_price(cls, value: str) -> str:
        # Decimal from a string avoids a binary floating-point round-trip.
        if not re.fullmatch(r"(?:0|[1-9][0-9]{0,7})(?:\.[0-9]{1,2})?", value):
            raise ValueError("A non-negative decimal string with at most two decimal places is required")
        return format(Decimal(value).quantize(Decimal("0.01")), "f")

    @field_validator("sku")
    @classmethod
    def validate_sku(cls, value: str | None) -> str | None:
        if value is not None and (not value.strip() or any(ord(char) < 32 for char in value)):
            raise ValueError("SKU must be visible text")
        return value.strip() if value else value


def parse_aware_date(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("Use an ISO8601 timestamp with a UTC offset") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None or parsed.microsecond:
        raise ValueError("Use an ISO8601 timestamp with a UTC offset and whole seconds")
    return parsed.astimezone(UTC)


class ListOrdersInput(PaginationInput):
    today: StrictBool = False
    after: StrictStr | None = Field(default=None, max_length=40)
    before: StrictStr | None = Field(default=None, max_length=40)

    @field_validator("after", "before")
    @classmethod
    def date_has_offset(cls, value: str | None) -> str | None:
        if value is not None:
            parse_aware_date(value)
        return value


class GetOrderInput(ToolInput):
    order_id: StrictInt = Field(ge=1, le=2_147_483_647)


class UpdateOrderInput(GetOrderInput):
    status: OrderStatus


@dataclass(frozen=True)
class WooConfig:
    url: str
    consumer_key: str = field(repr=False)
    consumer_secret: str = field(repr=False)
    ca_file: str | None = None
    timezone: str = "UTC"
    request_timeout: float = 8.0

    def __post_init__(self) -> None:
        try:
            parsed = urlsplit(self.url)
            valid_port = parsed.port is None or 1 <= parsed.port <= 65535
        except ValueError as exc:
            raise ValueError("WOO_URL must be a valid HTTPS store base URL") from exc
        if (
            parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password
            or parsed.query or parsed.fragment or not valid_port
            or "\\" in self.url or any(ord(char) < 33 for char in self.url)
            or any(part in (".", "..") for part in parsed.path.split("/"))
            or "/wp-json" in parsed.path
        ):
            raise ValueError("WOO_URL must be an HTTPS store base URL without credentials, query or wp-json path")
        if not self.consumer_key or not self.consumer_secret:
            raise ValueError("WooCommerce credentials are required")
        try:
            ZoneInfo(self.timezone)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError("STORE_TIMEZONE must be an IANA timezone") from exc
        if not 0 < self.request_timeout <= 30:
            raise ValueError("WooCommerce timeout must be between 0 and 30 seconds")


def today_window(now: datetime, timezone: str) -> tuple[datetime, datetime]:
    """Store-calendar midnight to next midnight; DST days can be 23 or 25 hours."""
    if now.tzinfo is None:
        raise ValueError("An aware clock is required")
    zone = ZoneInfo(timezone)
    day = now.astimezone(zone).date()
    start = datetime.combine(day, time.min, zone)
    end = datetime.combine(day + timedelta(days=1), time.min, zone)
    return start.astimezone(UTC), end.astimezone(UTC)


def utc_iso(value: datetime) -> str:
    return value.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def gmt_query_date(value: datetime) -> str:
    """UTC clock fields for Woo's dates_are_gmt query, without WP timezone conversion.

    WordPress WP_Date_Query converts offset-bearing strings to the site timezone
    even for post_date_gmt. The explicit GMT flag selects the GMT column; bare
    UTC components prevent a second shift. Public inputs/results stay aware.
    """
    return value.astimezone(UTC).replace(tzinfo=None).isoformat(timespec="seconds")


def _text(data: dict[str, Any], key: str, limit: int = 300) -> str:
    value = data.get(key, "")
    if not isinstance(value, str):
        raise AdapterError("invalid_response", "WooCommerce returned an invalid response")
    return value[:limit]


def _integer(data: dict[str, Any], key: str, *, positive: bool = False) -> int:
    value = data.get(key)
    if type(value) is not int or (positive and value < 1):
        raise AdapterError("invalid_response", "WooCommerce returned an invalid response")
    return value


def product_summary(data: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": _integer(data, "id", positive=True), "name": _text(data, "name"),
        "sku": _text(data, "sku", 100), "price": _text(data, "price", 30),
        "status": _text(data, "status", 30), "stock_status": _text(data, "stock_status", 30),
    }


def order_summary(data: dict[str, Any]) -> dict[str, Any]:
    lines = data.get("line_items", [])
    if not isinstance(lines, list) or len(lines) > 100 or any(not isinstance(item, dict) for item in lines):
        raise AdapterError("invalid_response", "WooCommerce returned an invalid order response")
    return {
        "id": _integer(data, "id", positive=True), "status": _text(data, "status", 30),
        "currency": _text(data, "currency", 3), "total": _text(data, "total", 30),
        "payment_method": _text(data, "payment_method", 50),
        "date_created": _text(data, "date_created", 40), "date_created_gmt": _text(data, "date_created_gmt", 40),
        "date_modified_gmt": _text(data, "date_modified_gmt", 40),
        "line_items": [
            {"product_id": _integer(item, "product_id"), "name": _text(item, "name"),
             "sku": _text(item, "sku", 100), "quantity": _integer(item, "quantity", positive=True),
             "total": _text(item, "total", 30)}
            for item in lines
        ],
    }


class WooCommerceAdapter:
    """Bounded HTTPS-only REST adapter; transport injection exists solely for tests."""

    def __init__(self, config: WooConfig, *, transport: httpx.AsyncBaseTransport | None = None,
                 clock: Callable[[], datetime] | None = None):
        self.config = config
        self.clock = clock or (lambda: datetime.now(UTC))
        verify = ssl.create_default_context(cafile=config.ca_file)
        self.client = httpx.AsyncClient(
            auth=httpx.BasicAuth(config.consumer_key, config.consumer_secret), verify=verify,
            follow_redirects=False, timeout=httpx.Timeout(config.request_timeout, connect=3.0),
            limits=httpx.Limits(max_connections=10, max_keepalive_connections=5),
            trust_env=False, transport=transport, headers={"Accept": "application/json"},
        )
        self.base_url = config.url.rstrip("/") + "/wp-json/wc/v3/"

    async def close(self) -> None:
        await self.client.aclose()

    async def _request(self, method: str, path: str, *, params: dict[str, Any] | None = None,
                       body: dict[str, Any] | None = None) -> tuple[Any, httpx.Headers]:
        # Only callers inside this class select a fixed resource path.
        write = method != "GET"
        try:
            async with asyncio.timeout(self.config.request_timeout):
                async with self.client.stream(method, self.base_url + path, params=params, json=body) as response:
                    if 300 <= response.status_code < 400:
                        raise AdapterError("redirect_rejected", "WooCommerce redirected the request; check the configured store URL")
                    if response.status_code >= 400:
                        if response.status_code in (401, 403):
                            raise AdapterError("store_auth_failed", "WooCommerce rejected the configured integration credential")
                        if response.status_code == 404:
                            raise AdapterError("not_found", "WooCommerce resource was not found")
                        # A server failure after receiving a write can happen after commit.
                        unknown = write and response.status_code >= 500
                        raise AdapterError("store_error", "WooCommerce rejected the request" if not unknown else
                                           "WooCommerce write outcome is unknown; inspect the store before retrying", outcome_unknown=unknown)
                    chunks = bytearray()
                    async for chunk in response.aiter_bytes():
                        chunks.extend(chunk)
                        if len(chunks) > MAX_RESPONSE_BYTES:
                            raise AdapterError("response_too_large", "WooCommerce response exceeded the size limit", outcome_unknown=write)
                    try:
                        payload = json.loads(chunks)
                    except (ValueError, UnicodeDecodeError) as exc:
                        raise AdapterError("invalid_response", "WooCommerce returned invalid JSON", outcome_unknown=write) from exc
                    return payload, response.headers
        except (httpx.TimeoutException, TimeoutError) as exc:
            raise AdapterError("store_timeout", "WooCommerce write outcome is unknown; inspect the store before retrying" if write else
                               "WooCommerce request timed out", outcome_unknown=write) from exc
        except httpx.HTTPError as exc:
            raise AdapterError("store_unreachable", "WooCommerce write outcome is unknown; inspect the store before retrying" if write else
                               "WooCommerce is unreachable or its TLS certificate is invalid", outcome_unknown=write) from exc

    @staticmethod
    def _object(data: Any) -> dict[str, Any]:
        if not isinstance(data, dict):
            raise AdapterError("invalid_response", "WooCommerce returned an invalid response")
        return data

    @staticmethod
    def _page(data: Any, headers: httpx.Headers, args: PaginationInput, project: Callable) -> dict[str, Any]:
        if not isinstance(data, list) or len(data) > args.per_page or any(not isinstance(item, dict) for item in data):
            raise AdapterError("invalid_response", "WooCommerce returned an invalid collection")
        try:
            total = int(headers["X-WP-Total"])
            pages = int(headers["X-WP-TotalPages"])
            if total < 0 or pages < 0:
                raise ValueError
        except (KeyError, ValueError) as exc:
            raise AdapterError("invalid_response", "WooCommerce pagination headers are missing or invalid") from exc
        return {"items": [project(item) for item in data], "page": args.page, "per_page": args.per_page,
                "total": total, "total_pages": pages, "has_more": args.page < pages}

    async def list_products(self, args: ListProductsInput) -> dict[str, Any]:
        data, headers = await self._request("GET", "products", params=args.model_dump())
        return self._page(data, headers, args, product_summary)

    async def create_product(self, args: CreateProductInput) -> dict[str, Any]:
        body = {"name": args.name, "type": "simple", "status": "publish", "regular_price": args.price}
        if args.sku is not None:
            body["sku"] = args.sku
        data, _ = await self._request("POST", "products", body=body)
        try:
            return product_summary(self._object(data))
        except AdapterError as exc:
            exc.outcome_unknown = True
            raise

    async def list_orders(self, args: ListOrdersInput) -> dict[str, Any]:
        if args.today and (args.after or args.before):
            raise AdapterError("invalid_arguments", "today cannot be combined with after or before")
        params: dict[str, Any] = {"page": args.page, "per_page": args.per_page, "dates_are_gmt": "true", "orderby": "date", "order": "desc"}
        start = parse_aware_date(args.after) if args.after else None
        end = parse_aware_date(args.before) if args.before else None
        if args.today:
            start, end = today_window(self.clock(), self.config.timezone)
        if start is not None and end is not None and start >= end:
            raise AdapterError("invalid_arguments", "after must precede before")
        if start:
            # Woo REST's WP_Date_Query uses exclusive bounds. Include midnight.
            params["after"] = gmt_query_date(start - timedelta(seconds=1) if args.today else start)
        if end:
            params["before"] = gmt_query_date(end)
        data, headers = await self._request("GET", "orders", params=params)
        result = self._page(data, headers, args, order_summary)
        if args.today:
            # Also enforce the range locally, for Woo variants with inclusive bounds.
            filtered = []
            for item in result["items"]:
                try:
                    value = item["date_created_gmt"]
                    # Woo normally emits GMT without an offset. Accept an explicit
                    # offset from an extension without accidentally appending two.
                    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
                    created = parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)
                except ValueError as exc:
                    raise AdapterError("invalid_response", "WooCommerce returned an invalid order creation date") from exc
                if start <= created < end:
                    filtered.append(item)
            result["items"] = filtered
            result["date_range"] = {"start_inclusive": utc_iso(start), "end_exclusive": utc_iso(end), "store_timezone": self.config.timezone}
            result["pagination_note"] = "Counts are reported by WooCommerce; this tool returns one bounded page, not all orders."
        return result

    async def get_order(self, args: GetOrderInput) -> dict[str, Any]:
        data, _ = await self._request("GET", f"orders/{args.order_id}")
        return order_summary(self._object(data))

    async def update_order_status(self, args: UpdateOrderInput) -> dict[str, Any]:
        data, _ = await self._request("PUT", f"orders/{args.order_id}", body={"status": args.status})
        try:
            return order_summary(self._object(data))
        except AdapterError as exc:
            exc.outcome_unknown = True
            raise

    async def ready(self) -> bool:
        try:
            await self.list_products(ListProductsInput(per_page=1))
            return True
        except AdapterError:
            return False
