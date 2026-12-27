"""POST /api/chat as server-sent events. Genie reaches commerce through /mcp over real HTTP."""
import json, logging, os
from pathlib import Path
import httpx2
from fastapi import Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from . import genie
from .policy import Rejected

class Mcp:
    def __init__(self, client): self.client = client
    async def list_tools(self):
        return [{"name": t.name, "description": t.description, "input_schema": t.input_schema}
                for t in (await self.client.list_tools()).tools]
    async def call(self, name, args):
        r = await self.client.call_tool(name, args)
        return (True, json.loads(r.content[0].text)) if r.is_error else (False, r.structured_content)

def default_llm():
    env = [os.environ.get(n) for n in ("LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL")]
    return genie.openai_compatible(*env) if all(env) else None

def register(app, api, llm=None, mcp_url=None):
    llm = llm or default_llm()
    url = mcp_url or os.environ.get("GENIE_MCP_URL") or f"http://127.0.0.1:{os.environ.get('PORT', '8000')}/mcp"
    sessions = {}

    def with_shop(fn):
        with api.shop() as shop: return fn(shop)

    async def page():
        return FileResponse(Path(__file__).parents[1] / "web" / "index.html")

    async def chat(request: Request):
        web = request.headers.get("authorization", "").partition(" ")[2]
        try:
            uid = with_shop(lambda s: s.web(web))
            body = await request.json()
            message, confirm = str(body.get("message", ""))[:2000], body.get("confirm")
        except Rejected:
            return JSONResponse({"code": "UNAUTHENTICATED"}, status_code=401)
        except (ValueError, AttributeError):
            return JSONResponse({"code": "INVALID_ARGUMENT"}, status_code=422)
        if body.get("reset"):
            with_shop(lambda s: s.clear_cart(web)); sessions.pop(uid, None)
            return JSONResponse({"ok": True})
        session = sessions.setdefault(uid, genie.Session())

        async def events():
            send = lambda e: f"data: {json.dumps(e)}\n\n"
            if not llm:
                yield send({"type": "error", "text": "Set LLM_BASE_URL, LLM_API_KEY and LLM_MODEL."}); return
            token = None
            try:
                async with session.lock:
                    token = with_shop(lambda s: s.issue(web, "genie"))
                    headers = {"Authorization": f"Bearer {token}"}
                    async with httpx2.AsyncClient(headers=headers, timeout=30) as http:
                        async with Client(streamable_http_client(url, http_client=http)) as client:
                            approve = lambda cid: with_shop(lambda s: s.approve(web, cid))
                            async for event in genie.turn(session, Mcp(client), llm, approve, message, confirm,
                                                          raise_cap=lambda n: with_shop(lambda s: s.set_cap(web, n))):
                                yield send(event)
            except Exception:
                logging.exception("chat failed")
                session.history.clear()              # never keep a half-finished tool exchange
                yield send({"type": "error", "text": "Genie failed on that request. Please try again."})
            finally:
                if token: with_shop(lambda s: s.logout(token))
        return StreamingResponse(events(), media_type="text/event-stream")

    app.add_api_route("/", page, methods=["GET"])
    app.add_api_route("/api/chat", chat, methods=["POST"])
