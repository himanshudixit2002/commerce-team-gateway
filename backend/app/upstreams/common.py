"""Official SDK transport, bearer boundary and typed catalogs for private MCPs."""

from __future__ import annotations

import asyncio
import hmac
import json
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from mcp import types
from mcp.server.lowlevel import Server
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import BaseModel, ValidationError
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.types import ASGIApp, Receive, Scope, Send

from .merchant import FulfillmentAdapter, FulfillmentInput, HandbookAdapter, PolicyInput, SearchInput
from .woocommerce import (
    AdapterError, CreateProductInput, GetOrderInput, ListOrdersInput, ListProductsInput,
    UpdateOrderInput, WooCommerceAdapter, WooConfig,
)

DEFAULT_ALLOWED_HOSTS = ["localhost", "localhost:*", "127.0.0.1", "127.0.0.1:*", "[::1]", "[::1]:*",
                         "woo", "woo:*", "woocommerce", "woocommerce:*", "handbook", "handbook:*", "fulfillment", "fulfillment:*"]


class GatewayBearerMiddleware:
    """Check every transport request, including requests on an existing session."""

    def __init__(self, app: ASGIApp, token: str):
        self.app = app
        self.token = token.encode("utf-8")

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        if scope["path"] in ("/health/live", "/health/ready") and scope["method"] in ("GET", "HEAD"):
            await self.app(scope, receive, send)
            return
        headers = [value for name, value in scope["headers"] if name.lower() == b"authorization"]
        valid = False
        if len(headers) == 1:
            scheme, _, credential = headers[0].partition(b" ")
            valid = scheme.lower() == b"bearer" and hmac.compare_digest(credential, self.token)
        if not valid:
            response = JSONResponse({"detail": "Gateway integration credential required"}, status_code=401,
                                    headers={"WWW-Authenticate": 'Bearer realm="private-mcp"', "Cache-Control": "no-store"})
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)


@dataclass(frozen=True)
class ToolDefinition:
    name: str
    description: str
    model: type[BaseModel]
    handler: Callable[[Any], Awaitable[dict[str, Any]]]
    write: bool = False

    def as_mcp(self) -> types.Tool:
        return types.Tool(
            name=self.name, description=self.description, input_schema=self.model.model_json_schema(),
            annotations=types.ToolAnnotations(read_only_hint=not self.write, destructive_hint=self.write,
                                               idempotent_hint=not self.write, open_world_hint=True),
        )


def catalog(adapter: Any) -> list[ToolDefinition]:
    if isinstance(adapter, WooCommerceAdapter):
        return [
            ToolDefinition("list_products", "List one page of live WooCommerce products. Prices remain decimal strings.", ListProductsInput, adapter.list_products),
            ToolDefinition("create_product", "Publish a simple WooCommerce product with a decimal-string price. This writes to the live store; never retry an uncertain outcome automatically.", CreateProductInput, adapter.create_product, True),
            ToolDefinition("list_orders", "List one page of live order summaries without customer contact/address data. today=true uses STORE_TIMEZONE calendar boundaries; inspect has_more for further pages.", ListOrdersInput, adapter.list_orders),
            ToolDefinition("get_order", "Read a minimal live WooCommerce order summary by its numeric order ID.", GetOrderInput, adapter.get_order),
            ToolDefinition("update_order_status", "Change one WooCommerce order status. This does not refund a payment. This is a live write; inspect an uncertain outcome before retrying.", UpdateOrderInput, adapter.update_order_status, True),
        ]
    if isinstance(adapter, HandbookAdapter):
        return [
            ToolDefinition("search", "Search the versioned demonstration merchant handbook for dispatch, cancellation, returns or privacy policy. Results are labeled demo data.", SearchInput, adapter.search),
            ToolDefinition("get_policy", "Read a demonstration handbook policy by the ID returned from search.", PolicyInput, adapter.get_policy),
        ]
    if isinstance(adapter, FulfillmentAdapter):
        return [
            ToolDefinition("search", "Search the independent demonstration fulfillment desk inventory by SKU or item name. This is fixture stock, not WooCommerce live stock.", SearchInput, adapter.search),
            ToolDefinition("check_fulfillment", "Check a minimal order summary from WooCommerce against the independent demonstration inventory and dispatch state. No live stock reservation, dispatch or order change takes place.", FulfillmentInput, adapter.check_fulfillment),
        ]
    raise ValueError("Unknown upstream adapter")


def build_server(kind: str, adapter: Any) -> Server:
    definitions = {definition.name: definition for definition in catalog(adapter)}

    async def list_tools(ctx: Any, params: types.PaginatedRequestParams | None) -> types.ListToolsResult:
        return types.ListToolsResult(tools=[definition.as_mcp() for definition in definitions.values()])

    async def call_tool(ctx: Any, params: types.CallToolRequestParams) -> types.CallToolResult:
        definition = definitions.get(params.name)
        if definition is None:
            result = {"error": "unknown_tool", "message": "Tool is not available on this upstream"}
            return types.CallToolResult(content=[types.TextContent(text=json.dumps(result))], structured_content=result, is_error=True)
        try:
            args = definition.model.model_validate(params.arguments or {})
            result = await definition.handler(args)
            return types.CallToolResult(content=[types.TextContent(text=json.dumps(result, ensure_ascii=False))], structured_content=result)
        except ValidationError:
            # Pydantic error strings include input values; never emit them.
            result = {"error": "invalid_arguments", "message": "Arguments do not match the tool input schema"}
        except AdapterError as exc:
            result = {"error": exc.code, "message": str(exc), "outcome_unknown": exc.outcome_unknown}
        except Exception:
            # An exception can contain raw URL/credentials from another library.
            result = {"error": "integration_error", "message": "Integration could not complete the tool call",
                      "outcome_unknown": definition.write}
        return types.CallToolResult(content=[types.TextContent(text=json.dumps(result))], structured_content=result, is_error=True)

    return Server(name=f"commerce-{kind}", version="1.0.0", on_list_tools=list_tools, on_call_tool=call_tool,
                  get_tool_input_schema=lambda name: definitions[name].model.model_json_schema() if name in definitions else None)


def create_upstream_app(kind: str, token: str, *, woo_config: WooConfig | None = None,
                        adapter: Any = None, allowed_hosts: list[str] | None = None):
    """Build a private authenticated Streamable HTTP app at /mcp using SDK v2."""
    if len(token) < 32 or any(char.isspace() for char in token):
        raise ValueError("MCP_UPSTREAM_TOKEN must contain at least 32 non-whitespace characters")
    kind = "woocommerce" if kind == "woo" else kind
    if kind not in ("woocommerce", "handbook", "fulfillment"):
        raise ValueError("UPSTREAM_KIND must be woocommerce, handbook or fulfillment")
    if adapter is None:
        if kind == "woocommerce":
            if woo_config is None:
                raise ValueError("WooCommerce configuration is required")
            adapter = WooCommerceAdapter(woo_config)
        else:
            adapter = HandbookAdapter() if kind == "handbook" else FulfillmentAdapter()
    server = build_server(kind, adapter)

    async def live(request: Request) -> JSONResponse:
        return JSONResponse({"status": "live", "service": kind})

    async def ready(request: Request) -> JSONResponse:
        try:
            async with asyncio.timeout(4):
                healthy = await adapter.ready()
        except Exception:
            healthy = False
        return JSONResponse({"status": "ready" if healthy else "not_ready", "service": kind}, status_code=200 if healthy else 503)

    app = server.streamable_http_app(
        streamable_http_path="/mcp", stateless_http=True, json_response=True, max_request_body_size=65_536,
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=True,
                                                    allowed_hosts=allowed_hosts or DEFAULT_ALLOWED_HOSTS,
                                                    allowed_origins=[]),
        custom_starlette_routes=[Route("/health/live", live), Route("/health/ready", ready)],
    )
    original_lifespan = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(application):
        try:
            async with original_lifespan(application):
                yield
        finally:
            await adapter.close()

    app.router.lifespan_context = lifespan
    app.add_middleware(GatewayBearerMiddleware, token=token)
    app.state.adapter = adapter
    app.state.mcp_server = server
    return app
