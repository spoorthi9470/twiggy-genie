"""Pure business rules. No I/O. (C) marks an implementation assumption."""
import math, os
from dataclasses import dataclass
from datetime import time
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")                                   # (C)
ALLERGENS = {"dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish"}
DIETS = ["nonveg", "eggetarian", "veg", "jain"]                  # loosest first
HIGH_VALUE = 2000                                                # challenge rule, not configurable

@dataclass(frozen=True)
class Config:                                                    # every value here is (C)
    max_delivery_km: float = 50
    speed_kmh: float = 20
    road_factor: float = 1.3
    confirmation_ttl: int = 300
    eval_time: str = "20:00"

    @classmethod
    def from_env(cls, env=os.environ):
        names = {"max_delivery_km": ("MAX_DELIVERY_KM", float), "eval_time": ("EVAL_BUSINESS_TIME", str),
                 "confirmation_ttl": ("CONFIRMATION_TTL_SECONDS", int)}
        cfg = cls(**{k: cast(env[n]) for k, (n, cast) in names.items() if n in env})
        time.fromisoformat(cfg.eval_time)
        if not (cfg.max_delivery_km > 0 and cfg.confirmation_ttl > 0): raise ValueError("bad config")
        return cfg

class Rejected(Exception):
    def __init__(self, code, message=""):
        super().__init__(message or code); self.code = code

def within_hours(spec, now):
    """'HH:MM-HH:MM' in IST; start inclusive, end exclusive; may cross midnight."""
    start, end = (time.fromisoformat(x) for x in spec.split("-"))
    t = now.astimezone(IST).time()
    return start <= t < end if start < end else t >= start or t < end

def is_open_now(rest, now):
    """The only definition of 'open': the dataset switch AND the opening hours."""
    return bool(rest["is_open"]) and within_hours(rest["open_hours"], now)

def km(lat1, lng1, lat2, lng2):
    p = math.pi / 180
    a = math.sin((lat2-lat1)*p/2)**2 + math.cos(lat1*p)*math.cos(lat2*p)*math.sin((lng2-lng1)*p/2)**2
    return 12742 * math.asin(math.sqrt(a))

def stricter(a, b):
    return max(a, b or a, key=DIETS.index)

def diet_ok(dish, diet):
    v = dish["veg_type"]
    return {"nonveg": True, "eggetarian": v != "nonveg", "veg": v == "veg",
            "jain": v == "veg" and bool(dish["jain_friendly"])}[diet]

def reasons(dish, rest, diet, excluded, now, distance, cfg):
    """Every reason this dish cannot be ordered. Empty list means eligible."""
    checks = [("ALLERGEN_CONFLICT", set(dish["allergens"]) & set(excluded)),
              ("DIET_CONFLICT", not diet_ok(dish, diet)),
              ("DISH_UNAVAILABLE", not dish.get("available", True)),
              ("RESTAURANT_CLOSED", not is_open_now(rest, now)),
              ("NOT_SERVICEABLE", distance > cfg.max_delivery_km)]
    return [code for code, failed in checks if failed]
