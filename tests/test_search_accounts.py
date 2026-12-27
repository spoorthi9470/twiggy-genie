from twiggy.service import sha
from .base import Base, RAW

class Search(Base):
    def run_search(self, **kw):
        out = self.shop.search_restaurants(self.uid, limit=20, **kw)["restaurants"]
        self.assertTrue(out, kw)
        return out, [d for r in out for d in r["matching_dishes"]]
    def setUp(self):
        super().setUp(); self.uid = self.user()[1]
    def test_filters(self):
        _, d = self.run_search(dish_query="dosa"); self.assertTrue(all("dosa" in x["name"].lower() for x in d))
        _, d = self.run_search(max_price=150); self.assertTrue(all(x["price"] <= 150 for x in d))
        r, _ = self.run_search(min_rating=4.5); self.assertTrue(all(x["rating"] >= 4.5 for x in r))
        _, d = self.run_search(veg_only=True); self.assertTrue(all(x["veg_type"] == "veg" for x in d))
        _, d = self.run_search(min_spice=4); self.assertTrue(all(x["spice_level"] >= 4 for x in d))
        _, d = self.run_search(max_spice=2); self.assertTrue(all(x["spice_level"] <= 2 for x in d))
        _, d = self.run_search(min_spice=2, max_spice=3); self.assertTrue(all(2 <= x["spice_level"] <= 3 for x in d))
        r, _ = self.run_search(max_eta_minutes=30); self.assertTrue(all(x["eta_minutes"] <= 30 for x in r))
        r, _ = self.run_search(cuisine="chinese"); self.assertTrue(all(x["cuisine"] == "Chinese" for x in r))
        _, d = self.run_search(diet="jain", exclude_allergens=["gluten"])
        self.assertTrue(all(x["jain_friendly"] and "gluten" not in x["allergens"] for x in d))
    def test_contract_shape_closed_and_invalid(self):
        r, d = self.run_search()
        self.assertEqual(set(d[0]), {"dish_id","restaurant_id","name","price","veg_type","jain_friendly",
                                     "spice_level","allergens","eligible","reasons"})
        self.assertEqual(set(r[0]), {"restaurant_id","name","city","cuisine","rating","price_band","open_hours",
                                     "is_open_now","serviceable","eta_minutes","matching_dishes"})
        r, _ = self.run_search(include_closed=True, cuisine=RAW["R013"]["cuisine"])
        self.assertIn("R013", [x["restaurant_id"] for x in r])
        for bad in ({"min_spice": 4, "max_spice": 2}, {"min_rating": 9}, {"limit": 0}, {"max_price": 0}):
            self.code("INVALID_ARGUMENT", self.shop.search_restaurants, self.uid, **bad)
        self.code("UNKNOWN_CITY", self.shop.search_restaurants, self.uid, city="Atlantis")

class Accounts(Base):
    def test_signup_and_login(self):
        self.web()
        self.assertTrue(self.shop.login("A@B.co", "password1"))
        self.code("UNAUTHENTICATED", self.shop.login, "a@b.co", "wrong-password")
        self.code("UNAUTHENTICATED", self.shop.login, "no@b.co", "password1")
        self.code("EMAIL_TAKEN", self.web)
        self.code("INVALID_ARGUMENT", self.shop.signup, "x@b.co", "short", "veg", [], "Pune")
        self.code("UNKNOWN_CITY", self.shop.signup, "x@b.co", "password1", "veg", [], "Atlantis")
        self.code("INVALID_ARGUMENT", self.shop.eval_token, "veg", ["sesame"], "Pune")
    def test_tokens_hashed_and_expire(self):
        tok, _ = self.web()
        stored = [r[0] for r in self.shop.con.execute("SELECT hash FROM tokens")]
        self.assertIn(sha(tok), stored); self.assertNotIn(tok, stored)
        self.t += 7*86400; self.code("UNAUTHENTICATED", self.shop.auth, tok)
    def test_edit_profile(self):
        web, uid = self.web()
        p = self.shop.update_profile(web, diet="veg", allergens=["peanut"], budget=300,
                                     address="12 MG Road", lat=12.97, lng=77.59)
        self.assertEqual((p["diet"], p["allergens"], p["budget"], p["address"]), ("veg", ["peanut"], 300, "12 MG Road"))
        self.code("DIET_CONFLICT", self.shop.add_to_cart, uid, "D0002")
        for bad in ({"diet": "keto"}, {"allergens": ["x"]}, {"budget": -1}, {"address": " "},
                    {"lat": 1.0}, {"lat": None, "lng": None}, {"is_eval": True}):
            self.code("INVALID_ARGUMENT", self.shop.update_profile, web, **bad)
        self.assertEqual(self.shop.profile(uid), p)
        for tok in (self.shop.issue(web, "mcp"), self.shop.issue(web, "genie")):
            self.code("FORBIDDEN", self.shop.update_profile, tok, diet="nonveg")

class BudgetAndConstraints(Base):
    def test_default_budget_is_soft(self):
        tok, uid, cid = self.ready(budget=300)
        self.code("ACKNOWLEDGEMENT_REQUIRED", self.shop.place_order, tok, cid)
        self.assertEqual(self.shop.place_order(tok, cid, ["OVER_DEFAULT_BUDGET"])["status"], "PLACED")
    def test_high_value_and_2000_boundary(self):
        tok, uid = self.user()
        self.patch_doc("dishes", "D0001", price=1000)
        self.assertEqual(self.shop.add_to_cart(uid, "D0001", 2)["warnings"], [])
        self.shop.add_to_cart(uid, "D0001")
        cid = self.shop.preview_order(uid)["confirmation_id"]
        self.code("ACKNOWLEDGEMENT_REQUIRED", self.shop.place_order, tok, cid)
    def test_tighten_only(self):
        tok, uid = self.user()
        self.code("BUDGET_EXCEEDED", self.shop.add_to_cart, uid, "D0001", max_total=100)
        self.code("BUDGET_EXCEEDED", self.shop.add_to_cart, uid, "D0001")          # cap survives the rejection
        out = self.shop.add_to_cart(uid, "D0001", 0, "set", max_total=5000, diet="veg")
        self.assertEqual((out["max_total"], out["diet"]), (100, "veg"))
        self.assertEqual(out["warnings"][0]["code"], "CONSTRAINT_NOT_LOOSENED")
        out = self.shop.add_to_cart(uid, "D0001", 0, "set", diet="nonveg")
        self.assertEqual(out["diet"], "veg")
        self.code("DIET_CONFLICT", self.shop.add_to_cart, uid, "D0002")
    def test_user_can_clear_constraints(self):
        web, uid = self.web()
        self.shop.add_to_cart(uid, "D0001", max_total=400); self.shop.clear_cart(web)
        self.assertIsNone(self.shop.view_cart(uid)["max_total"])
    def test_restaurant_rules(self):
        uid = self.user()[1]; self.shop.add_to_cart(uid, "D0001")
        self.code("CART_RESTAURANT_CONFLICT", self.shop.add_to_cart, uid, self.dish("R007"))
        self.code("RESTAURANT_MISMATCH", self.shop.add_to_cart, uid, "D0001", restaurant_id="R007")
    def test_allergen_and_diet(self):
        self.code("ALLERGEN_CONFLICT", self.shop.add_to_cart, self.user(allergens=["gluten"])[1], "D0003")
        self.code("DIET_CONFLICT", self.shop.add_to_cart, self.user("jain")[1], "D0001")
