"""Exercises the real FastAPI shell. Skipped when FastAPI or httpx is not installed."""
import importlib.util, unittest
from .base import Base, DATA

HAVE = all(importlib.util.find_spec(m) for m in ("fastapi", "httpx", "mcp"))

@unittest.skipUnless(HAVE, "fastapi/httpx/mcp not installed")
class App(Base):
    def test_shell(self):
        from fastapi.testclient import TestClient
        from twiggy.app import create_app
        from twiggy.rest import Api
        c = TestClient(create_app(Api(self.path, DATA)))
        self.assertEqual(c.get("/healthz").json(), {"status": "ok"})
        r = c.post("/api/eval/token", json={"diet": "veg", "allergens": [], "city": "Pune", "budget": 500})
        self.assertEqual(r.status_code, 200)
        auth = {"Authorization": f"Bearer {r.json()['token']}"}
        self.assertEqual(c.get("/api/cart", headers=auth).status_code, 200)
        self.assertEqual(c.get("/api/cart").status_code, 401)

    def test_eval_token_over_real_http(self):
        import threading, time, httpx, uvicorn
        from twiggy.app import create_app
        from twiggy.rest import Api
        server = uvicorn.Server(uvicorn.Config(create_app(Api(self.path, DATA)), host="127.0.0.1",
                                               port=0, log_level="warning"))
        thread = threading.Thread(target=server.run, daemon=True); thread.start()
        def stop():
            server.should_exit = True; thread.join(10)
        self.addCleanup(stop)
        for _ in range(200):
            if server.started: break
            time.sleep(0.05)
        url = f"http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}/api/eval/token"
        empty = httpx.post(url, trust_env=False)
        self.assertEqual(empty.status_code, 422)
        self.assertIn("diet, allergens, city", empty.json()["message"])
        ok = httpx.post(url, json={"diet": "veg", "allergens": [], "city": "Pune", "budget": 500}, trust_env=False)
        self.assertEqual((ok.status_code, list(ok.json())), (200, ["token"]))
