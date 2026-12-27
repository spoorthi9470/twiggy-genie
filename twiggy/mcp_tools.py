"""The 8 MCP tools: schemas, validation and dispatch to service.Shop. No SDK imports,
no business rules. The advertised input schema is the one that is enforced."""
import re
from .policy import ALLERGENS, DIETS, Rejected

S, I, N, B = ({"type": t} for t in ("string", "integer", "number", "boolean"))
def obj(props, required=None):
    return {"type": "object", "additionalProperties": False, "properties": props,
            "required": list(props) if required is None else required}
def arr(items, **kw): return {"type": "array", "items": items, **kw}
def rng(base, lo=None, hi=None):
    return {**base, **({"minimum": lo} if lo is not None else {}), **({"maximum": hi} if hi is not None else {})}
def pat(p): return {"type": "string", "pattern": p}
def text(hi): return {"type": "string", "maxLength": hi}
def opt(t): return {"type": [t, "null"]}

RID, DID, OID = pat("^R[0-9]{3}$"), pat("^D[0-9]{4}$"), pat("^ORD-[A-Z0-9]{10}$")
DIET = {"type": "string", "enum": DIETS}
ALGS = arr({"type": "string", "enum": sorted(ALLERGENS)}, uniqueItems=True)
STATUS = {"type": "string", "enum": ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED", "CANCELLED"]}
ACKS = arr({"type": "string", "enum": ["OVER_DEFAULT_BUDGET", "HIGH_VALUE"]}, uniqueItems=True)
NOTE = obj({"code": S, "message": S})
ITEM = obj({"dish_id": DID, "restaurant_id": RID, "name": S, "price": I, "veg_type": S, "jain_friendly": B,
            "spice_level": I, "allergens": ALGS, "eligible": B, "reasons": arr(S)})
LINE = obj({"dish_id": DID, "name": S, "quantity": I, "unit_price": I, "line_total": I, "veg_type": S,
            "allergens": ALGS})
CART = obj({"restaurant_id": opt("string"), "restaurant_name": opt("string"), "items": arr(LINE), "total": I,
            "default_budget": opt("integer"), "max_total": opt("integer"), "diet": DIET,
            "excluded_allergens": ALGS, "eta_minutes": opt("integer"), "version": I,
            "warnings": arr(NOTE), "violations": arr(NOTE)})
HEAD = {"restaurant_id": RID, "name": S, "cuisine": S, "open_hours": S, "is_open_now": B, "serviceable": B}

def tool(description, inputs, required, output, read_only=False):
    return {"description": description, "input": obj(inputs, required), "output": output, "read_only": read_only}

TOOLS = {
 "search_restaurants": tool("Find restaurants and dishes the signed-in user can safely order. All filters are optional.",
    {"city": text(40), "cuisine": text(40), "dish_query": text(80), "veg_only": B, "min_rating": rng(N, 0, 5),
     "max_price": rng(I, 1), "min_spice": rng(I, 0, 5), "max_spice": rng(I, 0, 5), "max_eta_minutes": rng(I, 1),
     "diet": DIET, "exclude_allergens": ALGS, "include_closed": B, "limit": rng(I, 1, 20)}, [],
    obj({"restaurants": arr(obj({**HEAD, "city": S, "rating": N, "price_band": I, "eta_minutes": I,
                                 "matching_dishes": arr(ITEM)})), "total_matches": I}), True),
 "get_menu": tool("Show one restaurant's dishes with the reasons any dish cannot be ordered.",
    {"restaurant_id": RID, "include_ineligible": B}, ["restaurant_id"], obj({**HEAD, "items": arr(ITEM)}), True),
 "add_to_cart": tool("Add, change or remove a dish (mode 'set', quantity 0 removes). diet, exclude_allergens and "
    "max_total record limits the user stated; they can only tighten.",
    {"dish_id": DID, "quantity": rng(I, 0, 50), "mode": {"type": "string", "enum": ["add", "set"]},
     "restaurant_id": RID, "replace_cart": B, "diet": DIET, "exclude_allergens": ALGS, "max_total": rng(I, 1)},
    ["dish_id"], CART),
 "view_cart": tool("Show the cart, limits, warnings and violations.", {}, [], CART, True),
 "preview_order": tool("Validate the cart and return a short-lived confirmation_id. Show the preview to the user "
    "and get an explicit yes before place_order.", {"max_total": rng(I, 1)}, [],
    obj({"confirmation_id": S, "expires_at": S, "cart": CART, "total": I, "eta_minutes": I,
         "delivery_address": S, "required_acknowledgements": ACKS})),
 "place_order": tool("Place the previewed order, only after the user confirms. Pass acknowledge for every "
    "required_acknowledgements entry the user accepted.",
    {"confirmation_id": {"type": "string", "minLength": 20, "maxLength": 100}, "acknowledge": ACKS},
    ["confirmation_id"], obj({"order_id": OID, "status": STATUS, "total": I, "eta_minutes": I, "placed_at": S})),
 "track_order": tool("Status and timeline of the user's order.", {"order_id": OID}, ["order_id"],
    obj({"order_id": OID, "status": STATUS, "total": I, "items": arr(LINE), "eta_minutes_remaining": I,
         "timeline": arr(obj({"status": STATUS, "at": S}))}), True),
 "cancel_order": tool("Cancel an order that has not started preparing.", {"order_id": OID}, ["order_id"],
    obj({"order_id": OID, "status": STATUS, "cancelled_at": S})),
}

TYPES = {"string": str, "integer": int, "number": (int, float), "boolean": bool, "array": list,
         "object": dict, "null": type(None)}

def conforms(v, s):
    """The subset of JSON Schema used above."""
    kinds = s["type"] if isinstance(s["type"], list) else [s["type"]]
    if not any(isinstance(v, TYPES[k]) and (k == "boolean" or not isinstance(v, bool)) for k in kinds): return False
    if isinstance(v, dict):
        props = s["properties"]
        return set(s["required"]) <= set(v) <= set(props) and all(conforms(x, props[k]) for k, x in v.items())
    if isinstance(v, list):
        return all(conforms(x, s["items"]) for x in v) and not (s.get("uniqueItems") and len(set(v)) != len(v))
    if "enum" in s and v not in s["enum"]: return False
    if isinstance(v, str):
        if "pattern" in s and not re.fullmatch(s["pattern"], v): return False
        return s.get("minLength", 0) <= len(v) <= s.get("maxLength", len(v))
    if type(v) in (int, float):
        return s.get("minimum", v) <= v <= s.get("maximum", v)
    return True

def authenticate(shop, authorization):
    """(uid, token) for a per-user MCP token. Web login tokens are not accepted on /mcp."""
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not token: raise Rejected("UNAUTHENTICATED")
    uid, kind = shop.auth(token)
    if kind not in ("mcp", "genie"): raise Rejected("UNAUTHENTICATED")
    return uid, token

def call_tool(shop, authorization, name, args):
    """Returns (is_error, payload)."""
    try:
        uid, token = authenticate(shop, authorization)
        if not conforms(args, TOOLS[name]["input"]): raise Rejected("INVALID_ARGUMENT")
        if name == "place_order": return False, shop.place_order(token, **args)
        return False, getattr(shop, name)(uid, **args)
    except Rejected as e:
        return True, {"code": e.code, "message": e.code.replace("_", " ").capitalize()}
