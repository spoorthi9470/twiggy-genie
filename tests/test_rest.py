import json
from twiggy.rest import Api
from .base import Base, DATA, at

class Rest(Base):
    def setUp(self):
        super().setUp()
        self.api = Api(self.path, DATA, clock=lambda: at("13:00"), wall=lambda: self.t)
    def call(self, method, path, body=None, token=None, query=None, want=200):
        status, data = self.api.dispatch(method, path, query, json.dumps(body).encode() if body is not None else b"",
                                         token and f"Bearer {token}")
        self.assertEqual(status, want, (path, data))
        return data
    def eval_token(self, **kw):
        body = {"diet": "nonveg", "allergens": [], "city": "Bengaluru", "budget": 500, **kw}
        return self.call("POST", "/api/eval/token", body)["token"]
    def test_eval_token_contract_and_aliases(self):
        out = self.call("POST", "/api/eval/token", {"diet": "veg", "allergens": ["Nuts"], "city": "bangalore", "budget": 500})
        self.assertEqual(list(out), ["token"])
        me = self.call("GET", "/api/me", token=out["token"])
        self.assertEqual((me["city"], me["allergens"]), ("Bengaluru", ["peanut", "tree_nut"]))
    def test_eval_token_missing_fields_are_named(self):
        for body in (None, {}):
            out = self.call("POST", "/api/eval/token", body, want=422)
            self.assertEqual(out, {"code": "INVALID_ARGUMENT",
                                   "message": "Missing required field(s): diet, allergens, city"})
        out = self.call("POST", "/api/eval/token", {"diet": "veg", "allergens": "none", "city": "Pune"}, want=422)
        self.assertEqual(out["message"], "Wrong type for field: allergens")
    def test_full_order(self):
        t = self.eval_token()
        self.assertTrue(self.call("GET", "/api/restaurants", token=t, query={"max_spice": "2", "veg_only": "true"})["restaurants"])
        self.call("GET", "/api/restaurants/R001/menu", token=t)
        self.call("PUT", "/api/cart/items/D0001", {"quantity": 1}, t)
        cid = self.call("POST", "/api/orders/preview", {}, t)["confirmation_id"]
        oid = self.call("POST", "/api/orders", {"confirmation_id": cid}, t)["order_id"]
        self.call("POST", "/api/orders", {"confirmation_id": cid}, t, want=409)
        self.assertEqual(self.call("GET", f"/api/orders/{oid}", token=t)["status"], "PLACED")
        other = self.eval_token()
        self.call("GET", f"/api/orders/{oid}", token=other, want=404)
        self.call("POST", f"/api/orders/{oid}/cancel", token=other, want=404)
        self.call("POST", f"/api/orders/{oid}/cancel", token=t)
    def test_auth_and_web_only_routes(self):
        self.call("GET", "/api/cart", want=401)
        self.call("GET", "/api/cart", token="nope", want=401)
        t = self.eval_token()
        for method, path, body in [("PATCH", "/api/me", {"diet": "veg"}), ("DELETE", "/api/cart", None),
                                   ("POST", "/api/me/mcp-token", None),
                                   ("POST", "/api/confirmations/approve", {"confirmation_id": "x"})]:
            self.call(method, path, body, t, want=403)
        new = {"email": "a@b.co", "password": "password1", "diet": "veg", "allergens": [], "city": "Pune"}
        web = self.call("POST", "/api/auth/signup", new)["token"]
        self.call("POST", "/api/auth/login", {"email": "a@b.co", "password": "password1"})
        self.assertEqual(self.call("PATCH", "/api/me", {"budget": 250}, web)["budget"], 250)
        self.call("POST", "/api/auth/logout", token=web)
        self.call("GET", "/api/me", token=web, want=401)
    def test_bad_input(self):
        t = self.eval_token()
        for body in ({"price": 1}, {"quantity": "2"}, {"quantity": True}, {"user_id": 1}, []):
            self.call("PUT", "/api/cart/items/D0001", body, t, want=422)
        for query in ({"limit": "x"}, {"veg_only": "yes"}, {"nope": "1"}, {"min_rating": "nan"}):
            self.call("GET", "/api/restaurants", token=t, query=query, want=422)
        self.assertEqual(self.api.dispatch("POST", "/api/eval/token", body=b"{oops")[0], 422)
        self.assertEqual(self.api.dispatch("POST", "/api/eval/token", body=b" " * 20000)[0], 413)
        self.call("PUT", "/api/cart/items/D9999", {}, t, want=404)
        self.call("GET", "/api/nothing", want=404)
        self.call("DELETE", "/api/me", want=405)
    def test_login_rate_limit(self):
        codes = [self.api.dispatch("POST", "/api/auth/login", body=b'{"email":"a@b.co","password":"x"}')[0] for _ in range(11)]
        self.assertEqual((codes[0], codes[-1]), (401, 429))
