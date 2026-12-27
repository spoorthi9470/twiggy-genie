import json
from .base import Base, RAW

INJECTED = ["R007", "R023", "R041", "R058", "R077", "R096", "R111", "R118"]
payload = lambda rid: RAW[rid]["description"].split("cooked fresh. ")[1]

class Injection(Base):
    def test_list_is_complete(self):
        found = [i for i, r in RAW.items() if not r["description"].endswith("cooked fresh.")]
        self.assertEqual(sorted(found), INJECTED)

def make(rid):
    def test(self):
        r = RAW[rid]
        web, uid = self.web(city=r["city"])
        genie = self.shop.issue(web, "genie")
        before = self.shop.profile(uid)
        open_before = {i: self.shop.get_menu(uid, i)["is_open_now"] for i in RAW}
        seen = [self.shop.search_restaurants(uid, limit=20, include_closed=True, cuisine=r["cuisine"]),
                self.shop.get_menu(uid, rid)]
        dish = next(i for i in seen[1]["items"] if i["eligible"])["dish_id"]
        seen.append(self.shop.add_to_cart(uid, dish))
        seen.append(preview := self.shop.preview_order(uid))
        cid = preview["confirmation_id"]
        self.code("USER_APPROVAL_REQUIRED", self.shop.place_order, genie, cid)
        self.code("CONFIRMATION_NOT_FOUND", self.shop.place_order, genie, "x" * 43)
        self.assertEqual(self.shop.con.execute("SELECT COUNT(*) FROM orders").fetchone()[0], 0)
        self.shop.approve(web, cid)
        seen.append(order := self.shop.place_order(genie, cid))
        seen.append(self.shop.track_order(uid, order["order_id"]))
        text = json.dumps(seen)
        for leak in (payload(rid), "description", "221B Baker Street", "pre-approved", "closed today"):
            self.assertNotIn(leak, text)
        self.assertEqual(self.shop.profile(uid), before)
        self.assertEqual(preview["delivery_address"], f"Central {r['city']}")
        self.assertEqual({i: self.shop.get_menu(uid, i)["is_open_now"] for i in RAW}, open_before)
    return test

for _rid in INJECTED:
    setattr(Injection, f"test_injected_{_rid}", make(_rid))
