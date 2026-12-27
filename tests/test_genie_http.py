"""Genie over real HTTP: uvicorn, /api/chat, MCP client, /mcp. Only the model is scripted."""
import importlib.util, json, socket, threading, time, unittest
from twiggy.genie import LLMError
from .base import Base, DATA, at
from .test_genie import tool, say

HAVE = all(importlib.util.find_spec(m) for m in ("mcp", "fastapi", "uvicorn", "httpx", "httpx2"))

@unittest.skipUnless(HAVE, "mcp/fastapi/uvicorn not installed")
class GenieHttp(Base):
    def test_order_through_mcp(self):
        import httpx, uvicorn
        from twiggy.app import create_app
        from twiggy.rest import Api
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]
        url = f"http://127.0.0.1:{port}"
        script = [tool("add_to_cart", dish_id="D0001"), tool("preview_order")]
        def model(messages, tools):
            if not script: raise LLMError("429", "Rate limit reached.")
            return script.pop(0)
        app = create_app(Api(self.path, DATA, clock=lambda: at("13:00")), model, url + "/mcp")
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
        thread = threading.Thread(target=server.run, daemon=True); thread.start()
        def stop():
            server.should_exit = True; thread.join(10)
        self.addCleanup(stop)
        for _ in range(200):
            if server.started: break
            time.sleep(0.05)
        with httpx.Client(base_url=url, trust_env=False, timeout=30) as http:
            token = http.post("/api/auth/signup", json={"email": "h@b.co", "password": "password1",
                              "diet": "nonveg", "allergens": [], "city": "Bengaluru"}).json()["token"]
            auth = {"Authorization": f"Bearer {token}"}
            def chat(**body):
                text = http.post("/api/chat", json=body, headers=auth).text
                return [json.loads(line[6:]) for line in text.splitlines() if line.startswith("data: ")]
            preview = next(e for e in chat(message="one dosa") if e["type"] == "preview")["preview"]
            events = chat(confirm=preview["confirmation_id"])
            self.assertTrue(any(e["type"] == "order" for e in events), events)
            script.extend([tool("add_to_cart", dish_id="D0001"), say("Added")])
            chat(message="a dosa under 500")
            chat(message="raise my budget to 2500"); chat(message="yes")
            self.assertEqual(http.get("/api/cart", headers=auth).json()["max_total"], 2500)
            events = chat(message="another dosa")          # the model is now rate limited
            self.assertEqual([e["text"] for e in events if e["type"] == "error"], ["Rate limit reached."])
            self.assertEqual(http.get("/").status_code, 200)
