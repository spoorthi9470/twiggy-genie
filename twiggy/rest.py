"""REST behaviour without a web framework: routing, validation, auth and status codes.
All business rules stay in service.Shop."""
import contextlib, json, os, threading, time
from pathlib import Path
from . import db
from .policy import Config, Rejected
from .service import Shop

STATUS = {"INVALID_ARGUMENT": 422, "UNKNOWN_CITY": 422, "UNAUTHENTICATED": 401, "FORBIDDEN": 403,
          "USER_APPROVAL_REQUIRED": 403, "RATE_LIMITED": 429, "METHOD_NOT_ALLOWED": 405,
          "BODY_TOO_LARGE": 413}          # *_NOT_FOUND is 404; any other rule violation is 409

# field types; a trailing "!" marks a required field
PROFILE = {"diet": "str", "allergens": "list", "city": "str", "budget": "int?"}
NEW_USER = {"diet": "str!", "allergens": "list!", "city": "str!", "budget": "int?"}
LOGIN = {"email": "str!", "password": "str!"}
CART = {"quantity": "int", "mode": "str", "restaurant_id": "str", "replace_cart": "bool",
        "diet": "str", "exclude_allergens": "list", "max_total": "int"}
SEARCH = {"city": "str", "cuisine": "str", "dish_query": "str", "veg_only": "bool", "min_rating": "num",
          "max_price": "int", "min_spice": "int", "max_spice": "int", "max_eta_minutes": "int",
          "diet": "str", "exclude_allergens": "list", "include_closed": "bool", "limit": "int"}
CHECK = {"str": lambda v: isinstance(v, str), "int": lambda v: type(v) is int,
         "int?": lambda v: v is None or type(v) is int, "num": lambda v: type(v) in (int, float),
         "bool": lambda v: type(v) is bool,
         "list": lambda v: isinstance(v, list) and all(isinstance(x, str) for x in v)}

def bad(code="INVALID_ARGUMENT", message=""): raise Rejected(code, message)

def validate(data, schema):
    """Messages name only fields from our schema, never text the caller sent."""
    def fail(reason): bad("INVALID_ARGUMENT", reason)
    if not isinstance(data, dict): fail("Expected a JSON object")
    if set(data) - set(schema): fail("Unknown field. Allowed: " + (", ".join(schema) or "none"))
    missing = [n for n, kind in schema.items() if kind.endswith("!") and n not in data]
    if missing: fail("Missing required field(s): " + ", ".join(missing))
    for name, value in data.items():
        if not CHECK[schema[name].rstrip("!")](value): fail(f"Wrong type for field: {name}")
    return data

def from_query(query, schema):
    out = {}
    for name, value in query.items():
        kind = schema.get(name) or bad()
        try:
            if kind == "int": out[name] = int(value)
            elif kind == "num": out[name] = float(value)
            elif kind == "bool": out[name] = {"true": True, "false": False}[value]
            elif kind == "list": out[name] = [x for x in value.split(",") if x]
            else: out[name] = value
        except (ValueError, KeyError):
            bad()
    return out

# (method, path, needs_token, body or query schema, handler(shop, token, uid, args, path_value))
ROUTES = [
    ("GET",    "/healthz", False, {}, lambda s,t,u,a,p: {"status": "ok"}),
    ("POST",   "/api/eval/token", False, NEW_USER, lambda s,t,u,a,p: {"token": s.eval_token(**a)}),
    ("POST",   "/api/auth/signup", False, {**LOGIN, **NEW_USER}, lambda s,t,u,a,p: {"token": s.signup(**a)}),
    ("POST",   "/api/auth/login", False, LOGIN, lambda s,t,u,a,p: {"token": s.login(**a)}),
    ("POST",   "/api/auth/logout", True, {}, lambda s,t,u,a,p: s.logout(t) or {"ok": True}),
    ("GET",    "/api/me", True, {}, lambda s,t,u,a,p: s.profile(u)),
    ("PATCH",  "/api/me", True, {**PROFILE, "address": "str", "lat": "num", "lng": "num"},
                                  lambda s,t,u,a,p: s.update_profile(t, **a)),
    ("POST",   "/api/me/mcp-token", True, {}, lambda s,t,u,a,p: {"token": s.issue(t, "mcp")}),
    ("GET",    "/api/restaurants", True, SEARCH, lambda s,t,u,a,p: s.search_restaurants(u, **a)),
    ("GET",    "/api/restaurants/{}/menu", True, {"include_ineligible": "bool"},
                                  lambda s,t,u,a,p: s.get_menu(u, p, **a)),
    ("GET",    "/api/cart", True, {}, lambda s,t,u,a,p: s.view_cart(u)),
    ("PUT",    "/api/cart/items/{}", True, CART, lambda s,t,u,a,p: s.add_to_cart(u, p, **{"mode": "set", **a})),
    ("DELETE", "/api/cart", True, {}, lambda s,t,u,a,p: s.clear_cart(t) or s.view_cart(u)),
    ("POST",   "/api/orders/preview", True, {"max_total": "int"}, lambda s,t,u,a,p: s.preview_order(u, **a)),
    ("POST",   "/api/orders", True, {"confirmation_id": "str!", "acknowledge": "list"},
                                  lambda s,t,u,a,p: s.place_order(t, **a)),
    ("POST",   "/api/confirmations/approve", True, {"confirmation_id": "str!"},
                                  lambda s,t,u,a,p: s.approve(t, **a) or {"approved": True}),
    ("GET",    "/api/orders/{}", True, {}, lambda s,t,u,a,p: s.track_order(u, p)),
    ("POST",   "/api/orders/{}/cancel", True, {}, lambda s,t,u,a,p: s.cancel_order(u, p)),
]
LIMITS = {"/api/eval/token": 60, "/api/auth/login": 10, "/api/auth/signup": 10}   # per client per minute (C)

def match(pattern, path):
    a, b = pattern.split("/"), path.split("/")
    if len(a) == len(b) and all(x == y or (x == "{}" and y) for x, y in zip(a, b)):
        return next((y for x, y in zip(a, b) if x == "{}"), "")

class Api:
    def __init__(self, db_path, data_dir, cfg=Config(), **shop_args):
        self.db_path, self.cfg, self.shop_args = db_path, cfg, shop_args
        self.hits, self.lock = {}, threading.Lock()
        con = db.connect(db_path)
        try:
            db.seed(con, data_dir)
        finally:
            con.close()

    @classmethod
    def from_env(cls):
        return cls(os.environ.get("DATABASE_PATH", "twiggy.db"),
                   os.environ.get("DATA_DIR", Path(__file__).parents[1] / "data"), Config.from_env())

    @contextlib.contextmanager
    def shop(self):
        """One connection per request, always closed."""
        con = db.connect(self.db_path)
        try:
            yield Shop(con, cfg=self.cfg, **self.shop_args)
        finally:
            con.close()

    def limit(self, path, client):
        if path not in LIMITS: return
        with self.lock:
            key = (path, client, int(time.time() // 60))
            self.hits = {k: v for k, v in self.hits.items() if k[2] == key[2]}
            self.hits[key] = self.hits.get(key, 0) + 1
            if self.hits[key] > LIMITS[path]: bad("RATE_LIMITED")

    def dispatch(self, method, path, query=None, body=b"", authorization=None, client=""):
        con = None
        try:
            found = [(r, match(r[1], path)) for r in ROUTES]
            found = [(r, p) for r, p in found if p is not None]
            if not found: bad("ROUTE_NOT_FOUND")
            hit = next(((r, p) for r, p in found if r[0] == method), None) or bad("METHOD_NOT_ALLOWED")
            (_, pattern, needs_token, schema, handler), value = hit
            self.limit(pattern, client)
            con = db.connect(self.db_path)          # one connection per request
            shop = Shop(con, cfg=self.cfg, **self.shop_args)
            token = uid = None
            if needs_token:
                scheme, _, token = (authorization or "").partition(" ")
                if scheme.lower() != "bearer" or not token: bad("UNAUTHENTICATED")
                uid = shop.auth(token)[0]
            if method == "GET":
                args = validate(from_query(query or {}, schema), schema)
            else:
                if len(body) > 16_384: bad("BODY_TOO_LARGE")
                if query: bad()
                try: args = json.loads(body or b"{}")
                except (ValueError, RecursionError): bad()
                validate(args, schema)
            return 200, handler(shop, token, uid, args, value)
        except Rejected as e:
            status = 404 if e.code.endswith("NOT_FOUND") else STATUS.get(e.code, 409)
            message = str(e) if str(e) != e.code else e.code.replace("_", " ").capitalize()
            return status, {"code": e.code, "message": message}
        finally:
            if con: con.close()
