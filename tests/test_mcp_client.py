"""Real server (uvicorn on localhost) and the official MCP client. No mocked transport."""
import importlib.util, threading, time, unittest
from .base import Base, DATA, at

HAVE = all(importlib.util.find_spec(m) for m in ("mcp", "fastapi", "uvicorn", "httpx2"))

@unittest.skipUnless(HAVE, "mcp/fastapi/uvicorn not installed")
class RealClient(Base):
    def setUp(self):
        super().setUp()
        import uvicorn
        from twiggy.app import create_app
        from twiggy.rest import Api
        self.api = Api(self.path, DATA, clock=lambda: at("13:00"))
        self.server = uvicorn.Server(uvicorn.Config(create_app(self.api), host="127.0.0.1", port=0, log_level="warning"))
        thread = threading.Thread(target=self.server.run, daemon=True); thread.start()
        def stop():
            self.server.should_exit = True; thread.join(10)
        self.addCleanup(stop)                      # runs before the leak check and temp dir removal
        for _ in range(200):
            if self.server.started: break
            time.sleep(0.05)
        self.assertTrue(self.server.started)
        self.url = f"http://127.0.0.1:{self.server.servers[0].sockets[0].getsockname()[1]}/mcp"
    def token(self):
        with self.api.shop() as s: return s.eval_token("nonveg", [], "Bengaluru", 500)
    def session(self, token, mode, body):
        import anyio, httpx2
        from mcp import Client
        from mcp.client.streamable_http import streamable_http_client
        async def main():
            async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {token}"}, timeout=10) as http:
                extra = {} if mode is None else {"mode": mode}
                async with Client(streamable_http_client(self.url, http_client=http), **extra) as client:
                    return await body(client)
        return anyio.run(main)
    def flow(self, mode):
        from twiggy.mcp_tools import TOOLS
        a, b = self.token(), self.token()
        async def order(c):
            listed = (await c.list_tools()).tools
            self.assertEqual([t.name for t in listed], list(TOOLS))
            self.assertEqual(listed[2].input_schema, TOOLS["add_to_cart"]["input"])
            async def call(name, **args):
                r = await c.call_tool(name, args)
                self.assertFalse(r.is_error, r.content)
                return r.structured_content
            await call("search_restaurants", dish_query="dosa")
            await call("get_menu", restaurant_id="R001")
            await call("add_to_cart", dish_id="D0001")
            await call("view_cart")
            cid = (await call("preview_order"))["confirmation_id"]
            oid = (await call("place_order", confirmation_id=cid))["order_id"]
            replay = await c.call_tool("place_order", {"confirmation_id": cid})
            self.assertTrue(replay.is_error)
            self.assertIn("CONFIRMATION_USED", replay.content[0].text)
            await call("track_order", order_id=oid)
            await call("cancel_order", order_id=oid)
            return oid
        oid = self.session(a, mode, order)
        async def intrude(c):
            r = await c.call_tool("track_order", {"order_id": oid})
            self.assertIn("ORDER_NOT_FOUND", r.content[0].text)
        self.session(b, mode, intrude)
    def test_current_protocol(self): self.flow(None)
    def test_legacy_protocol(self): self.flow("legacy")
    def test_http_auth_and_host_check(self):
        import httpx2
        body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
        for headers in ({}, {"Authorization": "Bearer nope"}):
            self.assertEqual(httpx2.post(self.url, json=body, headers=headers).status_code, 401)
        r = httpx2.post(self.url, json=body, headers={"Authorization": f"Bearer {self.token()}", "Host": "evil.example"})
        self.assertEqual(r.status_code, 421)
