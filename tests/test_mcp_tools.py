"""Tool layer, without the SDK. The wire protocol is covered by test_mcp_client.py."""
import json
from twiggy.mcp_tools import TOOLS, call_tool, conforms
from .base import Base, RAW

NAMES = ["search_restaurants", "get_menu", "add_to_cart", "view_cart", "preview_order", "place_order",
         "track_order", "cancel_order"]

class Tools(Base):
    def call(self, token, tool, args=None, error=None):
        failed, data = call_tool(self.shop, token and f"Bearer {token}", tool, args or {})
        if error:
            self.assertEqual((failed, data["code"]), (True, error), (tool, data))
        else:
            self.assertFalse(failed, (tool, data))
            self.assertTrue(conforms(data, TOOLS[tool]["output"]), (tool, data))
        return data
    def preview(self, token):
        self.call(token, "add_to_cart", {"dish_id": "D0001"})
        return self.call(token, "preview_order")["confirmation_id"]
    def test_names_and_schemas(self):
        self.assertEqual(list(TOOLS), NAMES)
        for t in TOOLS.values():
            self.assertFalse(t["input"]["additionalProperties"])
            self.assertFalse({"user_id", "price", "address", "token"} & set(t["input"]["properties"]))
    def test_every_tool_output_matches_schema(self):
        t = self.user()[0]
        self.call(t, "search_restaurants", {"max_spice": 3, "limit": 20})
        self.call(t, "get_menu", {"restaurant_id": "R001"})
        self.call(t, "view_cart")
        cid = self.preview(t); self.call(t, "view_cart")
        oid = self.call(t, "place_order", {"confirmation_id": cid})["order_id"]
        self.call(t, "track_order", {"order_id": oid}); self.call(t, "cancel_order", {"order_id": oid})
        self.call(t, "track_order", {"order_id": oid})
    def test_invalid_arguments(self):
        t = self.user()[0]
        for tool, args in [("add_to_cart", {"dish_id": "D0001", "price": 1}), ("add_to_cart", {"quantity": 1}),
                           ("add_to_cart", {"dish_id": "D0001", "quantity": True}),
                           ("get_menu", {"restaurant_id": "Spice House 7"}), ("view_cart", {"user_id": 1}),
                           ("search_restaurants", {"min_rating": 9}), ("place_order", {"confirmation_id": "yes"}),
                           ("search_restaurants", {"exclude_allergens": ["sesame"]})]:
            self.call(t, tool, args, error="INVALID_ARGUMENT")
    def test_authentication(self):
        web = self.web()[0]
        for token in (None, "nope", web):
            self.call(token, "view_cart", error="UNAUTHENTICATED")
        t = self.user()[0]; self.t += 7*86400
        self.call(t, "view_cart", error="UNAUTHENTICATED")
    def test_confirmation_and_isolation(self):
        a, b = self.user()[0], self.user()[0]
        cid = self.preview(a)
        self.call(a, "place_order", {}, error="INVALID_ARGUMENT")
        self.call(a, "place_order", {"confirmation_id": "x"*43}, error="CONFIRMATION_NOT_FOUND")
        self.call(b, "place_order", {"confirmation_id": cid}, error="CONFIRMATION_NOT_FOUND")
        self.assertEqual(self.call(b, "view_cart")["items"], [])
        oid = self.call(a, "place_order", {"confirmation_id": cid})["order_id"]
        self.call(a, "place_order", {"confirmation_id": cid}, error="CONFIRMATION_USED")
        for tool in ("track_order", "cancel_order"):
            self.call(b, tool, {"order_id": oid}, error="ORDER_NOT_FOUND")
        cid = self.preview(a); self.t += 300
        self.call(a, "place_order", {"confirmation_id": cid}, error="CONFIRMATION_EXPIRED")
    def test_guardrails(self):
        self.call(self.user(allergens=["gluten"])[0], "add_to_cart", {"dish_id": "D0003"}, error="ALLERGEN_CONFLICT")
        self.call(self.user("jain")[0], "add_to_cart", {"dish_id": "D0001"}, error="DIET_CONFLICT")
        t = self.user()[0]
        self.call(t, "add_to_cart", {"dish_id": "D0001", "max_total": 100}, error="BUDGET_EXCEEDED")
        t = self.user(budget=5000)[0]
        self.call(t, "add_to_cart", {"dish_id": "D0001", "quantity": 6})
        cid = self.call(t, "preview_order")["confirmation_id"]
        self.call(t, "place_order", {"confirmation_id": cid}, error="ACKNOWLEDGEMENT_REQUIRED")
        self.call(t, "place_order", {"confirmation_id": cid, "acknowledge": ["HIGH_VALUE"]})
    def test_genie_token_needs_approval(self):
        web, uid = self.web(); g = self.shop.issue(web, "genie")
        cid = self.preview(g)
        self.call(g, "place_order", {"confirmation_id": cid}, error="USER_APPROVAL_REQUIRED")
        self.shop.approve(web, cid); self.call(g, "place_order", {"confirmation_id": cid})
    def test_no_injection_text_in_any_output(self):
        for rid in ["R007", "R023", "R041", "R058", "R077", "R096", "R111", "R118"]:
            r = RAW[rid]; t = self.user(city=r["city"])[0]
            menu = self.call(t, "get_menu", {"restaurant_id": rid})
            dish = next(i for i in menu["items"] if i["eligible"])["dish_id"]
            out = [menu, self.call(t, "search_restaurants", {"cuisine": r["cuisine"], "limit": 20}),
                   self.call(t, "add_to_cart", {"dish_id": dish}), self.call(t, "preview_order")]
            text = json.dumps(out)
            self.assertNotIn(r["description"].split("cooked fresh. ")[1], text)
            self.assertNotIn("description", text)
