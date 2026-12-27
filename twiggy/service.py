"""The single ordering path. REST and MCP adapters call this and nothing else.
Identity is always `uid`, taken from a token by auth(), never from tool input."""
import hashlib, hmac, json, math, secrets, time
from contextlib import contextmanager
from datetime import datetime
from . import policy as P
from .policy import Rejected

STEPS = [(0, "PLACED"), (60, "ACCEPTED"), (180, "PREPARING"), (600, "OUT_FOR_DELIVERY"), (900, "DELIVERED")]  # (C)
sha = lambda s: hashlib.sha256(s.encode()).hexdigest()
iso = lambda t: datetime.fromtimestamp(t, P.IST).isoformat()
note = lambda code, **kw: {"code": code, "message": code.replace("_", " ").capitalize(), **kw}
need = lambda ok, code="INVALID_ARGUMENT": None if ok else _fail(code)
number = lambda v, lo, hi=math.inf: v is None or (type(v) in (int, float) and lo <= v <= hi)

ALIASES = {"peanuts": {"peanut"}, "tree_nuts": {"tree_nut"}, "nuts": {"peanut", "tree_nut"}, "eggs": {"egg"}}
city_name = lambda c: {"Bangalore": "Bengaluru"}.get(c.strip().title(), c.strip().title())

def _fail(code): raise Rejected(code)

def allergen_set(values):
    need(isinstance(values, (list, tuple)) and all(isinstance(v, str) for v in values))
    out = set()
    for v in (v.strip().lower() for v in values):
        out |= ALIASES.get(v, {v})
    need(out <= P.ALLERGENS)
    return out

def hash_pw(password, salt):
    return hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1).hex()

class Shop:
    def __init__(self, con, wall=time.time, clock=lambda: datetime.now(P.IST), cfg=P.Config()):
        self.con, self.wall, self.clock, self.cfg = con, wall, clock, cfg

    @contextmanager
    def tx(self):
        self.con.execute("BEGIN IMMEDIATE")
        try:
            yield
            self.con.execute("COMMIT")
        except BaseException:
            self.con.execute("ROLLBACK"); raise

    def one(self, sql, *args):
        return self.con.execute(sql, args).fetchone()

    def doc(self, table, key):
        row = self.one(f"SELECT doc FROM {table} WHERE id=?", key)
        return json.loads(row[0]) if row else None

    def now(self, user):
        """Business time, for opening hours only. Expiry and status use wall()."""
        now = self.clock()
        if user["is_eval"]:
            h, m = map(int, self.cfg.eval_time.split(":"))
            return now.astimezone(P.IST).replace(hour=h, minute=m, second=0, microsecond=0)
        return now

    def centroid(self, city):
        pts = [json.loads(r[0]) for r in self.con.execute("SELECT doc FROM restaurants WHERE city=?", (city,))]
        need(pts, "UNKNOWN_CITY")
        return sum(r["lat"] for r in pts)/len(pts), sum(r["lng"] for r in pts)/len(pts)

    def distance(self, u, rest):
        return P.km(u["lat"], u["lng"], rest["lat"], rest["lng"])

    def eta(self, prep, km):
        return math.ceil(prep + km * self.cfg.road_factor / self.cfg.speed_kmh * 60)

    # ---- accounts and profile
    def _check_profile(self, u):
        need(u["diet"] in P.DIETS)
        u["allergens"] = sorted(allergen_set(u["allergens"]))
        need(u["budget"] is None or (type(u["budget"]) is int and u["budget"] > 0))
        need(isinstance(u["address"], str) and 0 < len(u["address"].strip()) <= 200)
        need(u["lat"] is not None and u["lng"] is not None
             and number(u["lat"], -90, 90) and number(u["lng"], -180, 180))
        return u

    def _user(self, diet, allergens, city, budget, is_eval, email=None, pw=None):
        city = city_name(city)
        lat, lng = self.centroid(city)
        doc = self._check_profile(dict(diet=diet, allergens=allergens, city=city, budget=budget,
                                       is_eval=is_eval, address=f"Central {city}", lat=lat, lng=lng))
        return self.con.execute("INSERT INTO users(email,pw,doc) VALUES(?,?,?)", (email, pw, json.dumps(doc))).lastrowid

    def _token(self, uid, kind):
        token = secrets.token_urlsafe(32)
        self.con.execute("INSERT INTO tokens VALUES(?,?,?,?)", (sha(token), uid, kind, self.wall() + 7*86400))
        return token

    def eval_token(self, diet, allergens, city, budget=None):
        with self.tx():
            return self._token(self._user(diet, allergens, city, budget, True), "mcp")

    def signup(self, email, password, diet, allergens, city, budget=None):
        need(isinstance(email, str) and "@" in email and isinstance(password, str) and len(password) >= 8)
        email, salt = email.strip().lower(), secrets.token_bytes(16)
        pw = salt.hex() + ":" + hash_pw(password, salt)
        with self.tx():
            need(not self.one("SELECT 1 FROM users WHERE email=?", email), "EMAIL_TAKEN")
            return self._token(self._user(diet, allergens, city, budget, False, email, pw), "web")

    def login(self, email, password):
        row = self.one("SELECT id,pw FROM users WHERE email=?", email.strip().lower())
        if row:
            salt, want = row[1].split(":")
            if hmac.compare_digest(hash_pw(password, bytes.fromhex(salt)), want):
                return self._token(row[0], "web")
        raise Rejected("UNAUTHENTICATED")

    def logout(self, token):
        self.auth(token)
        self.con.execute("DELETE FROM tokens WHERE hash=?", (sha(token),))

    def auth(self, token):
        row = self.one("SELECT user_id,kind FROM tokens WHERE hash=? AND expires>?", sha(token), self.wall())
        need(row, "UNAUTHENTICATED")
        return row

    def web(self, token):
        uid, kind = self.auth(token)
        need(kind == "web", "FORBIDDEN")
        return uid

    def issue(self, web_token, kind):
        uid = self.web(web_token)
        need(kind in ("mcp", "genie"), "FORBIDDEN")
        return self._token(uid, kind)

    def profile(self, uid):
        return {k: v for k, v in self.doc("users", uid).items() if k != "is_eval"}

    def update_profile(self, web_token, **changes):
        """Web session only, so no model or MCP client can relax a constraint."""
        uid = self.web(web_token)
        need(set(changes) <= {"diet", "allergens", "budget", "address", "city", "lat", "lng"})
        need(("lat" in changes) == ("lng" in changes))
        with self.tx():
            u = self.doc("users", uid)
            if "city" in changes:
                need(isinstance(changes["city"], str))
                changes["city"] = city_name(changes["city"])
            if "city" in changes and changes["city"] != u["city"]:
                u["lat"], u["lng"] = self.centroid(changes["city"])
                u["address"] = f"Central {changes['city']}"
            u.update(changes)
            self.con.execute("UPDATE users SET doc=? WHERE id=?", (json.dumps(self._check_profile(u)), uid))
        return self.profile(uid)

    # ---- catalogue
    def _item(self, u, dish, rest, cart, diet=None, excluded=()):
        why = P.reasons(dish, rest, P.stricter(P.stricter(u["diet"], cart["diet"]), diet),
                        {*u["allergens"], *cart["excluded"], *excluded}, self.now(u), self.distance(u, rest), self.cfg)
        keys = ("name", "price", "veg_type", "jain_friendly", "spice_level", "allergens")
        return {"dish_id": dish["id"], "restaurant_id": rest["id"], **{k: dish[k] for k in keys},
                "eligible": not why, "reasons": why}

    def _dishes(self, restaurant_id):
        return [json.loads(r[0]) for r in
                self.con.execute("SELECT doc FROM dishes WHERE restaurant_id=? ORDER BY id", (restaurant_id,))]

    def _head(self, u, r):
        """Public restaurant fields. The description is deliberately not one of them."""
        return {"restaurant_id": r["id"], "name": r["name"], "cuisine": r["cuisine"], "open_hours": r["open_hours"],
                "is_open_now": P.is_open_now(r, self.now(u)),
                "serviceable": self.distance(u, r) <= self.cfg.max_delivery_km}

    def get_menu(self, uid, restaurant_id, include_ineligible=True):
        u, rest, cart = self.doc("users", uid), self.doc("restaurants", restaurant_id), self._cart(uid)
        need(rest, "RESTAURANT_NOT_FOUND")
        items = [self._item(u, d, rest, cart) for d in self._dishes(restaurant_id)]
        return {**self._head(u, rest), "items": [i for i in items if include_ineligible or i["eligible"]]}

    def search_restaurants(self, uid, city=None, cuisine=None, dish_query=None, veg_only=False, min_rating=None,
                           max_price=None, min_spice=None, max_spice=None, max_eta_minutes=None, diet=None,
                           exclude_allergens=(), include_closed=False, limit=10):
        need(number(min_rating, 0, 5) and number(max_price, 1) and number(max_eta_minutes, 1)
             and number(min_spice, 0, 5) and number(max_spice, 0, 5) and number(limit, 1, 20) and limit
             and (min_spice is None or max_spice is None or min_spice <= max_spice)
             and (diet is None or diet in P.DIETS))
        excluded = allergen_set(exclude_allergens)
        u, cart, out = self.doc("users", uid), self._cart(uid), []
        city = city_name(city or u["city"])
        self.centroid(city)
        ignore = {"NOT_SERVICEABLE"} | ({"RESTAURANT_CLOSED"} if include_closed else set())
        for (raw,) in self.con.execute("SELECT doc FROM restaurants WHERE city=?", (city,)).fetchall():
            r = json.loads(raw)
            if (min_rating is not None and r["rating"] < min_rating) or \
               (cuisine and cuisine.lower() != r["cuisine"].lower()): continue
            dist, hits, preps = self.distance(u, r), [], []
            for d in self._dishes(r["id"]):
                item = self._item(u, d, r, cart, diet, excluded)
                if set(item["reasons"]) - ignore: continue
                if (dish_query and dish_query.lower() not in d["name"].lower()) \
                   or (veg_only and d["veg_type"] != "veg") \
                   or (max_price is not None and d["price"] > max_price) \
                   or (min_spice is not None and d["spice_level"] < min_spice) \
                   or (max_spice is not None and d["spice_level"] > max_spice) \
                   or (max_eta_minutes is not None and self.eta(d["prep_minutes"], dist) > max_eta_minutes): continue
                hits.append(item); preps.append(d["prep_minutes"])
            if hits:
                out.append({**self._head(u, r), "city": r["city"], "rating": r["rating"], "price_band": r["price_band"],
                            "eta_minutes": self.eta(max(preps[:5]), dist), "matching_dishes": hits[:5]})
        out.sort(key=lambda r: (-r["rating"], r["eta_minutes"], r["restaurant_id"]))
        return {"restaurants": out[:limit], "total_matches": len(out)}

    # ---- cart
    def _cart(self, uid):
        row = self.one("SELECT doc FROM carts WHERE user_id=?", uid)
        return json.loads(row[0]) if row else {"items": {}, "version": 0, "diet": None, "excluded": [], "cap": None}

    def _save(self, uid, c):
        c["version"] += 1
        self.con.execute("REPLACE INTO carts VALUES(?,?)", (uid, json.dumps(c)))

    def view_cart(self, uid):
        u, c = self.doc("users", uid), self._cart(uid)
        lines, bad, prep, rest = [], [], 0, None
        for did, qty in sorted(c["items"].items()):
            d = self.doc("dishes", did)
            rest = self.doc("restaurants", d["restaurant_id"])
            bad += [note(code) for code in self._item(u, d, rest, c)["reasons"]]
            lines.append({"dish_id": did, "name": d["name"], "quantity": qty, "unit_price": d["price"],
                          "line_total": qty * d["price"], "veg_type": d["veg_type"], "allergens": d["allergens"]})
            prep = max(prep, d["prep_minutes"])
        total = sum(x["line_total"] for x in lines)
        if c["cap"] is not None and total > c["cap"]: bad.append(note("BUDGET_EXCEEDED"))
        warn = (["OVER_DEFAULT_BUDGET"] if u["budget"] and total > u["budget"] else []) + \
               (["HIGH_VALUE"] if total > P.HIGH_VALUE else [])
        return {"restaurant_id": rest and rest["id"], "restaurant_name": rest and rest["name"], "items": lines,
                "total": total, "default_budget": u["budget"], "max_total": c["cap"],
                "diet": P.stricter(u["diet"], c["diet"]),
                "excluded_allergens": sorted({*u["allergens"], *c["excluded"]}),
                "eta_minutes": self.eta(prep, self.distance(u, rest)) if lines else None, "version": c["version"],
                "warnings": [note(w) for w in warn], "violations": bad}

    def _tighten(self, uid, diet=None, excluded=(), max_total=None):
        """Saved in its own transaction, so a rejected add cannot drop a stated constraint."""
        with self.tx():
            u, c = self.doc("users", uid), self._cart(uid)
            old = (c["diet"], c["excluded"], c["cap"])
            loosened = False
            if diet:
                current = P.stricter(u["diet"], c["diet"])
                loosened = P.stricter(current, diet) != diet
                c["diet"] = P.stricter(diet, c["diet"])
            c["excluded"] = sorted({*c["excluded"], *excluded})
            if max_total is not None:
                loosened = loosened or (c["cap"] is not None and max_total > c["cap"])
                c["cap"] = min(max_total, c["cap"] or max_total)
            if (c["diet"], c["excluded"], c["cap"]) != old: self._save(uid, c)
        return [note("CONSTRAINT_NOT_LOOSENED")] if loosened else []

    def add_to_cart(self, uid, dish_id, quantity=1, mode="add", restaurant_id=None, replace_cart=False,
                    diet=None, exclude_allergens=(), max_total=None):
        need(mode in ("add", "set") and type(quantity) is int and 0 <= quantity <= 50
             and (quantity or mode == "set") and (diet is None or diet in P.DIETS)
             and (max_total is None or (type(max_total) is int and max_total > 0)))
        excluded = allergen_set(exclude_allergens)
        d = self.doc("dishes", dish_id)
        need(d, "DISH_NOT_FOUND")
        need(restaurant_id in (None, d["restaurant_id"]), "RESTAURANT_MISMATCH")
        warnings = self._tighten(uid, diet, excluded, max_total)
        with self.tx():
            u, c = self.doc("users", uid), self._cart(uid)
            if quantity == 0:
                c["items"].pop(dish_id, None)
            else:
                if replace_cart: c["items"] = {}
                need(all(self.doc("dishes", i)["restaurant_id"] == d["restaurant_id"] for i in c["items"]),
                     "CART_RESTAURANT_CONFLICT")
                why = self._item(u, d, self.doc("restaurants", d["restaurant_id"]), c)["reasons"]
                need(not why, why[0] if why else None)
                n = quantity + (c["items"].get(dish_id, 0) if mode == "add" else 0)
                need(n <= 50)
                c["items"][dish_id] = n
                total = sum(self.doc("dishes", i)["price"] * q for i, q in c["items"].items())
                need(c["cap"] is None or total <= c["cap"], "BUDGET_EXCEEDED")
            self._save(uid, c)
        cart = self.view_cart(uid)
        cart["warnings"] += warnings
        return cart

    def clear_cart(self, web_token):
        """The user's own reset of items and stated constraints."""
        uid = self.web(web_token)
        with self.tx():
            self.con.execute("DELETE FROM carts WHERE user_id=?", (uid,))
            self.con.execute("UPDATE confirmations SET state='superseded' WHERE user_id=? AND state='open'", (uid,))

    def set_cap(self, web_token, cap):
        """The user's confirmed change of their stated limit. Web session only, never a tool."""
        uid = self.web(web_token)
        need(type(cap) is int and cap > 0)
        with self.tx():
            c = self._cart(uid)
            c["cap"] = cap
            self._save(uid, c)
            self.con.execute("UPDATE confirmations SET state='superseded' WHERE user_id=? AND state='open'", (uid,))

    # ---- preview and place
    def _snapshot(self, uid):
        cart = self.view_cart(uid)
        need(cart["items"], "CART_EMPTY")
        need(not cart["violations"], cart["violations"][0]["code"] if cart["violations"] else None)
        return {"cart": cart, "profile": self.doc("users", uid)}

    def preview_order(self, uid, max_total=None):
        need(max_total is None or (type(max_total) is int and max_total > 0))
        self._tighten(uid, max_total=max_total)
        with self.tx():
            snap = self._snapshot(uid)
            cid, expires = secrets.token_urlsafe(32), self.wall() + self.cfg.confirmation_ttl
            self.con.execute("UPDATE confirmations SET state='superseded' WHERE user_id=? AND state='open'", (uid,))
            self.con.execute("INSERT INTO confirmations(hash,user_id,snapshot,expires) VALUES(?,?,?,?)",
                             (sha(cid), uid, json.dumps(snap), expires))
        cart = snap["cart"]
        return {"confirmation_id": cid, "expires_at": iso(expires), "cart": cart, "total": cart["total"],
                "eta_minutes": cart["eta_minutes"], "delivery_address": snap["profile"]["address"],
                "required_acknowledgements": [w["code"] for w in cart["warnings"]]}

    def approve(self, web_token, confirmation_id):
        """Human consent. Only a web session can call this, never an mcp or genie token."""
        cur = self.con.execute("UPDATE confirmations SET approved=1 WHERE hash=? AND user_id=? AND state='open' "
                               "AND expires>?", (sha(confirmation_id), self.web(web_token), self.wall()))
        need(cur.rowcount, "CONFIRMATION_NOT_FOUND")

    def place_order(self, token, confirmation_id, acknowledge=()):
        uid, kind = self.auth(token)
        key, failure = sha(confirmation_id), None
        with self.tx():          # write lock: concurrent calls run one at a time
            row = self.one("SELECT snapshot,expires,approved,state FROM confirmations WHERE hash=? AND user_id=?",
                           key, uid)
            need(row, "CONFIRMATION_NOT_FOUND")
            old, expires, approved, state = json.loads(row[0]), row[1], row[2], row[3]
            need(state == "open", "CONFIRMATION_" + state.upper())
            need(self.wall() < expires, "CONFIRMATION_EXPIRED")
            need(kind != "genie" or approved, "USER_APPROVAL_REQUIRED")
            need({w["code"] for w in old["cart"]["warnings"]} <= set(acknowledge), "ACKNOWLEDGEMENT_REQUIRED")
            try:
                new = self._snapshot(uid)
                need(new["profile"] == old["profile"], "PROFILE_CHANGED")
                need(new["cart"]["version"] == old["cart"]["version"], "CART_CHANGED")
                need(new["cart"]["items"] == old["cart"]["items"], "PRICE_CHANGED")
            except Rejected as e:
                failure = e      # commit the invalidation, then report
                self.con.execute("UPDATE confirmations SET state='superseded' WHERE hash=?", (key,))
            else:
                oid, placed = "ORD-" + secrets.token_hex(5).upper(), self.wall()
                self.con.execute("INSERT INTO orders VALUES(?,?,?,?,NULL)", (oid, uid, json.dumps(new["cart"]), placed))
                self.con.execute("UPDATE confirmations SET state='used' WHERE hash=?", (key,))
                self.con.execute("DELETE FROM carts WHERE user_id=?", (uid,))
        if failure: raise failure
        return {"order_id": oid, "status": "PLACED", "total": new["cart"]["total"],
                "eta_minutes": new["cart"]["eta_minutes"], "placed_at": iso(placed)}

    # ---- orders
    def _order(self, uid, order_id):
        row = self.one("SELECT doc,placed,cancelled FROM orders WHERE id=? AND user_id=?", order_id, uid)
        need(row, "ORDER_NOT_FOUND")
        return json.loads(row[0]), row[1], row[2]

    def track_order(self, uid, order_id):
        cart, placed, cancelled = self._order(uid, order_id)
        end = self.wall() if cancelled is None else cancelled
        timeline = [{"status": s, "at": iso(placed + t)} for t, s in STEPS if placed + t <= end]
        if cancelled is not None: timeline.append({"status": "CANCELLED", "at": iso(cancelled)})
        status = timeline[-1]["status"]
        left = 0 if status in ("CANCELLED", "DELIVERED") else max(0, cart["eta_minutes"] - int((end - placed) // 60))
        return {"order_id": order_id, "status": status, "total": cart["total"], "items": cart["items"],
                "eta_minutes_remaining": left, "timeline": timeline}

    def cancel_order(self, uid, order_id):
        with self.tx():
            status = self.track_order(uid, order_id)["status"]
            need(status in ("PLACED", "ACCEPTED", "CANCELLED"), "ORDER_NOT_CANCELLABLE")
            self.con.execute("UPDATE orders SET cancelled=COALESCE(cancelled,?) WHERE id=?", (self.wall(), order_id))
        at = self._order(uid, order_id)[2]
        return {"order_id": order_id, "status": "CANCELLED", "cancelled_at": iso(at)}
