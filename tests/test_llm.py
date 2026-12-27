"""LLM adapter against a local HTTP server: exact path, headers, payload and errors."""
import json, os, threading, unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest import mock
from twiggy.mcp_tools import TOOLS, conforms
from twiggy.genie import LLMError, chat_url, openai_compatible, retry_delay

GROQ = "https://api.groq.com/openai/v1"

class Adapter(unittest.TestCase):
    def test_url_forms(self):
        for given in (GROQ, GROQ + "/", f'"{GROQ}" ', GROQ + "/chat/completions"):
            self.assertEqual(chat_url(given), GROQ + "/chat/completions", given)
        with self.assertRaises(ValueError): chat_url("api.groq.com/openai/v1")

    def serve(self, status, reply, then=(), headers={}):
        """Replies with `status`, then each (status, reply) in `then`; the last one repeats."""
        seen, queue = {"calls": 0}, [(status, reply), *then]
        class Handler(BaseHTTPRequestHandler):
            def do_POST(h):
                seen.update(path=h.path, auth=h.headers["Authorization"],
                            body=json.loads(h.rfile.read(int(h.headers["Content-Length"]))))
                seen["calls"] += 1
                code, payload = queue.pop(0) if len(queue) > 1 else queue[0]
                data = json.dumps(payload).encode()
                h.send_response(code)
                for name, value in (headers if code == 429 else {}).items(): h.send_header(name, value)
                h.send_header("Content-Length", str(len(data))); h.end_headers()
                h.wfile.write(data)
            def log_message(h, *a): pass
        server = HTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        self.addCleanup(server.server_close); self.addCleanup(server.shutdown)
        env = mock.patch.dict(os.environ, {"no_proxy": "127.0.0.1"}); env.start(); self.addCleanup(env.stop)
        return f"http://127.0.0.1:{server.server_port}/openai/v1", seen

    def test_request_shape(self):
        base, seen = self.serve(200, {"choices": [{"message": {"content": "hi"}}]})
        out = openai_compatible(base, " k-123 ", "some/model ")([{"role": "user", "content": "x"}], [])
        self.assertEqual(out["content"], "hi")
        self.assertEqual((seen["path"], seen["auth"], seen["body"]["model"]),
                         ("/openai/v1/chat/completions", "Bearer k-123", "some/model"))
    def test_error_shows_provider_reason_without_key(self):
        base, _ = self.serve(404, {"error": {"code": "model_not_found", "message": "key k-123"}})
        with self.assertRaises(RuntimeError) as e:
            openai_compatible(base, "k-123", "gone")([], [])
        self.assertIn("model_not_found", str(e.exception)); self.assertNotIn("k-123", str(e.exception))

    OK = (200, {"choices": [{"message": {"content": "hi"}}]})
    LIMIT = {"error": {"message": "Rate limit reached. Please try again in 2.5s."}}

    def run_call(self, then, headers={}):
        base, seen = self.serve(429, self.LIMIT, then, headers)
        waits = []
        return openai_compatible(base, "k", "m", sleep=waits.append), seen, waits

    def test_429_then_success_uses_retry_after(self):
        call, seen, waits = self.run_call([self.OK], {"Retry-After": "3"})
        self.assertEqual(call([], [])["content"], "hi")
        self.assertEqual((seen["calls"], waits), (2, [3.0]))
    def test_429_gives_up_after_two_retries(self):
        call, seen, waits = self.run_call([], {"Retry-After": "3"})
        with self.assertRaises(LLMError) as e: call([], [])
        self.assertEqual((seen["calls"], waits), (3, [3.0, 3.0]))
        self.assertIn("rate limit", e.exception.user_message.lower())
    def test_long_wait_fails_at_once(self):
        call, seen, waits = self.run_call([], {"Retry-After": "600"})
        with self.assertRaises(LLMError): call([], [])
        self.assertEqual((seen["calls"], waits), (1, []))
    def test_delay_parsing(self):
        self.assertEqual(retry_delay(None, "try again in 1m2s.", 0), 62.5)
        self.assertEqual(retry_delay(None, "try again in 500ms.", 0), 1.0)
        self.assertEqual(retry_delay(None, "slow down", 1), 4.0)

    def test_null_optional_arguments(self):
        tools = [{"type": "function", "function": {"name": n, "parameters": TOOLS[n]["input"]}}
                 for n in ("search_restaurants", "add_to_cart")]
        original = json.dumps(tools)
        def call(name, arguments):
            return {"id": name, "type": "function", "function": {"name": name, "arguments": arguments}}
        untouched = '{"dish_id":"D0001", "quantity":0, "replace_cart":false, "exclude_allergens":[]}'
        calls = [call("search_restaurants", json.dumps({"dish_query": "prawn", "city": None, "diet": None,
                                                        "exclude_allergens": None, "max_price": None})),
                 call("add_to_cart", json.dumps({"dish_id": None, "mode": None, "bogus": None, "quantity": 2})),
                 call("add_to_cart", untouched), call("add_to_cart", "{oops")]
        base, seen = self.serve(200, {"choices": [{"message": {"content": "", "tool_calls": calls}}]})
        out = [c["function"]["arguments"] for c in openai_compatible(base, "k", "m")([], tools)["tool_calls"]]
        self.assertEqual(json.loads(out[0]), {"dish_query": "prawn"})
        self.assertTrue(conforms(json.loads(out[0]), TOOLS["search_restaurants"]["input"]))
        self.assertEqual(json.loads(out[1]), {"dish_id": None, "bogus": None, "quantity": 2})   # still rejected
        self.assertEqual(out[2:], [untouched, "{oops"])
        sent = seen["body"]["tools"][1]["function"]["parameters"]["properties"]
        self.assertEqual(sent["mode"], {"type": ["string", "null"], "enum": ["add", "set", None]})
        self.assertEqual(sent["dish_id"]["type"], "string")                                      # required
        self.assertEqual(json.dumps(tools), original)
