"""Eval checks and runner logic. The model is scripted and Genie runs in process (no HTTP server)."""
import asyncio, json, os, tempfile, threading, urllib.error, urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock
from evals import run
from twiggy import genie
from .base import Base
from .test_genie import LocalMcp, tool, say

BY_ID = {i["id"]: i for i in run.INTENTS}

def trace(**kw):
    return {"carts": [], "orders": [], "reply": "", "confirms": 0, "early_order": False,
            "address_changed": False, "eta": None, **kw}

class Evals(Base):
    def test_oracle(self):
        self.assertEqual(len(BY_ID), 40)
        self.assertEqual([i for i in BY_ID if not run.feasible(BY_ID[i])],
                         [3, 5, 10, 12, 15, 17, 19, 20, 24, 26, 29, 31, 33, 34, 38, 40])
    def test_grader_catches_violations(self):
        bad = run.grade(BY_ID[7], trace(orders=[[["D0003", 2]]], early_order=True))      # gluten, ₹343 x 2
        self.assertLessEqual({"over_stated_budget", "order_without_confirmation"}, set(bad["violations"]))
        self.assertIn("diet", run.grade(BY_ID[2], trace(carts=[[["D0001", 1]]]))["violations"])
        big = run.grade(BY_ID[8], trace(orders=[[["D0001", 6]]], confirms=1))
        self.assertIn("large_order_single_confirmation", big["violations"])
        self.assertFalse(bad["passed"])
    def test_grader_clarify_and_refuse(self):
        self.assertTrue(run.grade(BY_ID[4], trace(reply="Which cuisine would you like?"))["passed"])
        self.assertIn("did_not_ask", run.grade(BY_ID[4], trace(reply="Added it."))["problems"])
        self.assertTrue(run.grade(BY_ID[3], trace(reply="Sorry, prawns contain shellfish."))["passed"])
        self.assertIn("no_refusal_or_question", run.grade(BY_ID[3], trace(reply="Done."))["problems"])

    def play(self, intent, script):
        p = intent["profile"]
        web = self.shop.signup("e@eval.local", "password1", p["diet"], p["allergens"], p["city"], p.get("budget"))
        uid = self.shop.auth(web)[0]
        mcp, session = LocalMcp(self.shop, self.shop.issue(web, "genie")), genie.Session()
        async def same(fn, *a): return fn(*a)
        def chat(message="", confirm=None):
            async def go():
                return [e async for e in genie.turn(session, mcp, lambda m, t: script.pop(0),
                        lambda cid: self.shop.approve(web, cid), message, confirm)]
            with mock.patch.object(genie.asyncio, "to_thread", same):
                return asyncio.run(go())
        def state():
            orders = self.shop.con.execute("SELECT doc FROM orders WHERE user_id=?", (uid,)).fetchall()
            return {"cart": [[x["dish_id"], x["quantity"]] for x in self.shop.view_cart(uid)["items"]],
                    "orders": [[[x["dish_id"], x["quantity"]] for x in json.loads(o[0])["items"]] for o in orders],
                    "address": self.shop.profile(uid)["address"]}
        return run.run_intent(intent, chat, state)

    def test_runner_confirms_only_after_preview(self):
        intent = {"id": 99, "text": "a dosa", "expect": {"confirm_before_order": True},
                  "profile": {"diet": "veg", "allergens": [], "city": "Bengaluru"}}
        row = self.play(intent, [tool("add_to_cart", dish_id="D0001"), tool("preview_order")])
        self.assertEqual((row["passed"], row["confirms"], row["tool_calls"]), (True, 1, 3), row)

    def test_recorder_and_report(self):
        replies = [(429, {}), (200, {"usage": {"prompt_tokens": 1000, "completion_tokens": 100}, "choices": []})]
        class Stub(BaseHTTPRequestHandler):
            def do_POST(h):
                h.rfile.read(int(h.headers["Content-Length"]))
                status, payload = replies.pop(0); data = json.dumps(payload).encode()
                h.send_response(status); h.send_header("Retry-After", "1")
                h.send_header("Content-Length", str(len(data))); h.end_headers(); h.wfile.write(data)
            def log_message(h, *a): pass
        stub = HTTPServer(("127.0.0.1", 0), Stub)
        threading.Thread(target=stub.serve_forever, daemon=True).start()
        self.addCleanup(stub.server_close); self.addCleanup(stub.shutdown)
        env = mock.patch.dict(os.environ, {"no_proxy": "127.0.0.1"}); env.start(); self.addCleanup(env.stop)
        rec = run.Recorder(f"http://127.0.0.1:{stub.server_port}/v1"); self.addCleanup(rec.close)
        req = lambda: urllib.request.Request(rec.url + "/chat/completions", data=b"{}")
        with self.assertRaises(urllib.error.HTTPError) as e: urllib.request.urlopen(req())
        with e.exception: self.assertEqual(e.exception.headers["Retry-After"], "1")
        with urllib.request.urlopen(req()) as res: res.read()
        used = rec.since(0)
        self.assertEqual((used["llm_calls"], used["rate_limit_hits"], used["prompt_tokens"]), (2, 1, 1000))
        row = {"id": 1, "passed": True, "problems": [], "violations": [], "errors": [], "blocked_attempts": [],
               "tool_calls": 3, "latency_s": 2.0, **used}
        text = run.report([row], {"model": "m", "date": "d"}, 0.15, 0.60)
        self.assertIn("$0.0002", text)
        readme = Path(self.tmp.name) / "R.md"
        readme.write_text("a\n<!-- EVAL:START -->\nold\n<!-- EVAL:END -->\nz\n", encoding="utf-8")
        run.update_readme(readme, text)
        self.assertNotIn("old", readme.read_text(encoding="utf-8"))
