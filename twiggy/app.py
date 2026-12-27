"""FastAPI shell for REST and MCP. Run: uvicorn twiggy.app:create_app --factory"""
import contextlib
from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from . import genie_web, mcp_server
from .rest import Api

def create_app(api=None, llm=None, mcp_url=None):
    api = api or Api.from_env()
    server, mcp_app = mcp_server.build(api)

    @contextlib.asynccontextmanager
    async def lifespan(_):
        async with server.session_manager.run():      # a mounted app's own lifespan never runs
            yield

    app = FastAPI(title="Twiggy", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)

    async def handle(request: Request):
        body = bytearray()
        async for chunk in request.stream():
            body += chunk
            if len(body) > 16_384: break        # dispatch rejects it; stop buffering
        status, data = await run_in_threadpool(
            api.dispatch, request.method, request.url.path, dict(request.query_params), bytes(body),
            request.headers.get("authorization"), request.client.host if request.client else "")
        return JSONResponse(data, status_code=status)

    genie_web.register(app, api, llm, mcp_url)       # before the catch-all
    methods = ["GET", "POST", "PUT", "PATCH", "DELETE"]
    app.add_api_route("/healthz", handle, methods=methods)
    app.add_api_route("/api/{path:path}", handle, methods=methods)
    app.mount("/", mcp_app)                           # last, so REST routes match first; serves /mcp
    return app
