"""Official MCP SDK v2 (low-level Server) over Streamable HTTP. Thin shell over mcp_tools."""
import json, logging, os
import anyio
from mcp import MCPError
from mcp.server import Server, ServerRequestContext
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import (INVALID_PARAMS, CallToolRequestParams, CallToolResult, ListToolsResult,
                       PaginatedRequestParams, TextContent, Tool, ToolAnnotations)
from starlette.responses import JSONResponse
from .mcp_tools import TOOLS, authenticate, call_tool
from .policy import Rejected

def build(api):
    """Returns (server, asgi_app). The host app must run server.session_manager.run()."""
    def with_shop(fn, *args):
        with api.shop() as shop:
            return fn(shop, *args)

    async def list_tools(ctx: ServerRequestContext, params: PaginatedRequestParams | None) -> ListToolsResult:
        return ListToolsResult(tools=[
            Tool(name=n, description=t["description"], input_schema=t["input"], output_schema=t["output"],
                 annotations=ToolAnnotations(read_only_hint=t["read_only"])) for n, t in TOOLS.items()])

    async def handle(ctx: ServerRequestContext, params: CallToolRequestParams) -> CallToolResult:
        if params.name not in TOOLS:
            raise MCPError(INVALID_PARAMS, f"Unknown tool: {params.name}")
        header = ctx.request.headers.get("authorization") if ctx.request else None
        try:
            failed, data = await anyio.to_thread.run_sync(
                with_shop, call_tool, header, params.name, params.arguments or {})
        except Exception:
            logging.exception("tool %s failed", params.name)
            failed, data = True, {"code": "INTERNAL", "message": "Internal error"}
        return CallToolResult(content=[TextContent(type="text", text=json.dumps(data))],
                              structured_content=None if failed else data, is_error=failed)

    server = Server("twiggy", on_list_tools=list_tools, on_call_tool=handle)
    security = None                       # SDK default: localhost only
    hosts = [h.strip() for h in os.environ.get("MCP_ALLOWED_HOSTS", "").split(",") if h.strip()]
    if hosts:
        security = TransportSecuritySettings(
            allowed_hosts=hosts + ["127.0.0.1:*", "localhost:*"],   # Genie calls over loopback
            allowed_origins=[f"https://{h}" for h in hosts])
    inner = server.streamable_http_app(streamable_http_path="/mcp", stateless_http=True,
                                       json_response=True, transport_security=security)

    async def guard(scope, receive, send):
        """401 before any MCP processing, so even tools/list needs a valid token."""
        if scope["type"] == "http" and scope["path"] == "/mcp":
            header = dict(scope["headers"]).get(b"authorization", b"").decode("latin-1")
            try:
                await anyio.to_thread.run_sync(with_shop, authenticate, header)
            except Rejected:
                return await JSONResponse({"code": "UNAUTHENTICATED", "message": "Bearer token required"},
                                          status_code=401, headers={"WWW-Authenticate": "Bearer"})(scope, receive, send)
        await inner(scope, receive, send)

    return server, guard
