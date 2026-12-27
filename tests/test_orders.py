import json, threading
from twiggy.service import Shop, sha
from twiggy import db
from .base import Base

class Confirmations(Base):
    def test_random_and_hashed(self):
        a, b = self.ready()[2], self.ready()[2]
        self.assertNotEqual(a, b); self.assertGreaterEqual(len(a), 43)
        rows = json.dumps(self.shop.con.execute("SELECT * FROM confirmations").fetchall())
        self.assertNotIn(a, rows); self.assertIn(sha(a), rows)
    def test_owner_expiry_single_use_superseded(self):
        tok, uid, cid = self.ready()
        self.code("CONFIRMATION_NOT_FOUND", self.shop.place_order, self.user()[0], cid)
        self.code("CONFIRMATION_NOT_FOUND", self.shop.place_order, tok, "x" * 43)
        self.shop.place_order(tok, cid)
        self.code("CONFIRMATION_USED", self.shop.place_order, tok, cid)
        tok, uid, cid = self.ready(); self.t += 300
        self.code("CONFIRMATION_EXPIRED", self.shop.place_order, tok, cid)
        tok, uid, cid = self.ready(); self.shop.preview_order(uid)
        self.code("CONFIRMATION_SUPERSEDED", self.shop.place_order, tok, cid)
    def test_mutations_invalidate(self):
        for want, change in [
            ("CART_CHANGED", lambda u: self.shop.add_to_cart(u, "D0001")),
            ("CART_CHANGED", lambda u: self.shop.add_to_cart(u, "D0001", 1, "set", max_total=9000)),
            ("PRICE_CHANGED", lambda u: self.patch_doc("dishes", "D0001", price=999)),
            ("RESTAURANT_CLOSED", lambda u: self.patch_doc("restaurants", "R001", is_open=False))]:
            tok, uid, cid = self.ready(); change(uid)
            self.code(want, self.shop.place_order, tok, cid)
            self.code("CONFIRMATION_SUPERSEDED", self.shop.place_order, tok, cid)
            self.patch_doc("restaurants", "R001", is_open=True); self.patch_doc("dishes", "D0001", price=343)
    def test_profile_edit_invalidates(self):
        web, uid = self.web()
        for change in ({"allergens": ["soy"]}, {"diet": "eggetarian"}, {"budget": 999},
                       {"address": "New"}, {"lat": 12.95, "lng": 77.6}):
            self.shop.clear_cart(web)
            if change.get("diet"): self.patch_doc("dishes", "D0001", veg_type="veg")
            self.shop.add_to_cart(uid, "D0001")
            cid = self.shop.preview_order(uid)["confirmation_id"]
            self.shop.update_profile(web, **change)
            self.code("PROFILE_CHANGED", self.shop.place_order, web, cid)
    def test_cleared_and_rebuilt_cart_invalidates(self):
        web, uid = self.web()
        self.shop.add_to_cart(uid, "D0001"); cid = self.shop.preview_order(uid)["confirmation_id"]
        self.shop.clear_cart(web); self.shop.add_to_cart(uid, "D0001")
        self.code("CONFIRMATION_SUPERSEDED", self.shop.place_order, web, cid)
    def test_profile_edit_that_makes_cart_unsafe(self):
        for dish, change, want in [("D0003", {"allergens": ["gluten"]}, "ALLERGEN_CONFLICT"),
                                   ("D0001", {"diet": "jain"}, "DIET_CONFLICT")]:
            web, uid = self.web(f"{want}@b.co")
            self.shop.add_to_cart(uid, dish); cid = self.shop.preview_order(uid)["confirmation_id"]
            self.shop.update_profile(web, **change)
            self.code(want, self.shop.place_order, web, cid)
            self.code("CONFIRMATION_SUPERSEDED", self.shop.place_order, web, cid)
    def test_genie_approval_path(self):
        web, uid = self.web(); genie, mcp = self.shop.issue(web, "genie"), self.shop.issue(web, "mcp")
        self.shop.add_to_cart(uid, "D0001"); cid = self.shop.preview_order(uid)["confirmation_id"]
        self.code("USER_APPROVAL_REQUIRED", self.shop.place_order, genie, cid)
        for tok in (genie, mcp): self.code("FORBIDDEN", self.shop.approve, tok, cid)
        self.code("CONFIRMATION_NOT_FOUND", self.shop.approve, self.web("z@b.co")[0], cid)
        self.shop.approve(web, cid)
        self.assertEqual(self.shop.place_order(genie, cid)["total"], 343)
    def test_concurrent_place_creates_one_order(self):
        tok, uid, cid = self.ready(); results = []
        def go():
            shop = Shop(db.connect(self.path), wall=lambda: self.t)
            try: shop.place_order(tok, cid); results.append("ok")
            except Exception as e: results.append(getattr(e, "code", repr(e)))
            finally: shop.con.close()
        threads = [threading.Thread(target=go) for _ in range(5)]
        for x in threads: x.start()
        for x in threads: x.join()
        self.assertEqual(sorted(results), ["CONFIRMATION_USED"]*4 + ["ok"])

class Lifecycle(Base):
    def order(self):
        tok, uid, cid = self.ready()
        return uid, self.shop.place_order(tok, cid)["order_id"]
    def test_progression_to_delivered(self):
        uid, oid = self.order()
        for t, status in [(0,"PLACED"),(60,"ACCEPTED"),(180,"PREPARING"),(600,"OUT_FOR_DELIVERY"),(900,"DELIVERED")]:
            self.t = 1000 + t
            out = self.shop.track_order(uid, oid); self.assertEqual(out["status"], status)
        self.assertEqual((len(out["timeline"]), out["eta_minutes_remaining"]), (5, 0))
        self.code("ORDER_NOT_CANCELLABLE", self.shop.cancel_order, uid, oid)
    def test_cancel_while_placed_or_accepted(self):
        for wait in (0, 60):
            uid, oid = self.order(); self.t += wait
            first = self.shop.cancel_order(uid, oid)
            self.assertEqual(first["status"], "CANCELLED")
            self.t += 2000
            self.assertEqual(self.shop.cancel_order(uid, oid), first)
            self.assertEqual(self.shop.track_order(uid, oid)["status"], "CANCELLED")
    def test_no_cancel_once_preparing(self):
        uid, oid = self.order(); self.t += 180
        self.code("ORDER_NOT_CANCELLABLE", self.shop.cancel_order, uid, oid)
    def test_cross_user(self):
        uid, oid = self.order(); other = self.user()[1]
        self.code("ORDER_NOT_FOUND", self.shop.track_order, other, oid)
        self.code("ORDER_NOT_FOUND", self.shop.cancel_order, other, oid)
        self.assertEqual(self.shop.view_cart(other)["items"], [])
