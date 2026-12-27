from datetime import datetime
from twiggy import policy as P
from twiggy.service import Shop
from .base import Base, RAW, at

class OpenAndDelivery(Base):
    def check(self, uid, rid, is_open):
        menu = self.shop.get_menu(uid, rid)
        self.assertEqual(menu["is_open_now"], is_open, (rid, self.hour))
        if is_open: self.shop.add_to_cart(uid, self.dish(rid), replace_cart=True)
        else: self.code("RESTAURANT_CLOSED", self.shop.add_to_cart, uid, self.dish(rid), replace_cart=True)
    def test_web_user_hours(self):
        uid = self.web()[1]                                   # R001 is daytime, R010 is 18:00-02:00
        city = self.web("m@b.co", RAW["R010"]["city"])[1]
        for hour, day, night in [("09:59",0,0),("10:00",1,0),("14:00",1,0),("17:59",1,0),("18:00",1,1),
                                 ("23:00",0,1),("23:30",0,1),("01:00",0,1),("01:59",0,1),("02:00",0,0)]:
            self.hour = hour
            self.check(uid, "R001", bool(day)); self.check(city, "R010", bool(night))
    def test_eval_user_fixed_at_2000(self):
        day, night = self.user()[1], self.user(city=RAW["R010"]["city"])[1]
        for hour in ("04:00", "14:00", "23:30"):
            self.hour = hour
            self.assertEqual(self.shop.now(self.shop.doc("users", day)).strftime("%H:%M"), "20:00")
            self.check(day, "R001", True); self.check(night, "R010", True)
    def test_is_open_false_beats_hours_for_everyone(self):
        r = RAW["R013"]
        for uid in (self.user()[1], self.web()[1]):
            self.check(uid, "R013", False)
        self.assertNotIn("R013", [x["restaurant_id"] for x in
                         self.shop.search_restaurants(uid, limit=20)["restaurants"]])
        self.assertFalse(r["is_open"])
    def test_default_clock_is_real_ist_time(self):
        shop = Shop(self.shop.con)
        now = shop.now({"is_eval": False})
        self.assertEqual(now.tzinfo, P.IST)
        self.assertLess(abs((datetime.now(P.IST) - now).total_seconds()), 5)
    def test_delivery_limit_and_config(self):
        mumbai = self.user(city="Mumbai")[1]
        self.code("NOT_SERVICEABLE", self.shop.add_to_cart, mumbai, "D0001")
        self.assertFalse(self.shop.get_menu(mumbai, "R001")["serviceable"])
        browse = self.shop.search_restaurants(mumbai, city="Bengaluru")["restaurants"]
        self.assertTrue(browse and not any(r["serviceable"] for r in browse))
        self.shop = self.make(max_delivery_km=2000)
        self.shop.add_to_cart(mumbai, "D0001")
        self.assertEqual(P.Config.from_env({"MAX_DELIVERY_KM": "12"}).max_delivery_km, 12)
        with self.assertRaises(ValueError): P.Config.from_env({"MAX_DELIVERY_KM": "0"})
    def test_address_change_affects_serviceability(self):
        web, uid = self.web()
        self.shop.add_to_cart(uid, "D0001"); cid = self.shop.preview_order(uid)["confirmation_id"]
        self.shop.update_profile(web, city="Mumbai")
        self.assertEqual(self.shop.view_cart(uid)["violations"][0]["code"], "NOT_SERVICEABLE")
        self.code("NOT_SERVICEABLE", self.shop.place_order, web, cid)
    def test_unavailable_dish(self):
        uid = self.user()[1]; self.patch_doc("dishes", "D0001", available=False)
        self.code("DISH_UNAVAILABLE", self.shop.add_to_cart, uid, "D0001")
