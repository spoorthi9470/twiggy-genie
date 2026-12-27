"""Agent loop with a scripted model. Tools run through the real MCP tool layer (no HTTP here)."""
import json, unittest
from twiggy import genie
from twiggy.mcp_tools import TOOLS, call_tool
from .base import Base

class LocalMcp:
    def __init__(self, shop, token): self.shop, self.token, self.calls = shop, token, []
    async def list_tools(self):
        return [{"name": n, "description": t["description"], "input_schema": t["input"]} for n, t in TOOLS.items()]
    async def call(self, name, args):
        self.calls.append(name)
        return call_tool(self.shop, "Bearer " + self.token, name, args)

def tool(name, **args):
    return {"content": "", "tool_calls": [{"id": "c", "type": "function",
            "function": {"name": name, "arguments": json.dumps(args)}}]}
say = lambda text: {"content": text}

class Agent(Base, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        super().setUp()
        web, _ = self.web()
        self.raise_cap = lambda n: self.shop.set_cap(web, n)
        self.mcp = LocalMcp(self.shop, self.shop.issue(web, "genie"))
        self.approve = lambda cid: self.shop.approve(web, cid)
        self.session, self.script, self.offered = genie.Session(), [], None
    def llm(self, messages, tools):
        self.offered = [t["function"]["name"] for t in tools]
        return self.script.pop(0)
    async def turn(self, message="", script=(), confirm=None):
        self.script = list(script)
        inline = lambda cid: self.approve(cid)
        real = genie.asyncio.to_thread
        async def same_thread(fn, *a): return fn(*a)      # the SQLite test connection stays on one thread
        genie.asyncio.to_thread = same_thread
        try:
            return [e async for e in genie.turn(self.session, self.mcp, self.llm, inline, message, confirm,
                                               raise_cap=self.raise_cap)]
        finally:
            genie.asyncio.to_thread = real
    async def preview(self):
        return await self.turn("one dosa", [tool("add_to_cart", dish_id="D0001"), tool("preview_order"), say("Confirm?")])
    def placed(self, events): return any(e["type"] == "order" for e in events)

    async def test_model_cannot_place(self):
        await self.preview()
        self.assertNotIn("place_order", self.offered)
        out = await self.turn("go on", [tool("place_order", confirmation_id=self.session.pending
                              and self.session.pending["confirmation_id"] or "x"*43), say("ok")])
        self.assertFalse(self.placed(out)); self.assertNotIn("place_order", self.mcp.calls)
    async def test_button_and_typed_confirm(self):
        for how in ("button", "typed"):
            await self.preview(); cid = self.session.pending["confirmation_id"]
            out = await (self.turn(confirm=cid) if how == "button" else self.turn("Yes, place it"))
            self.assertTrue(self.placed(out), how)
    async def test_edit_withdraws_old_preview(self):
        await self.preview(); old = self.session.pending["confirmation_id"]
        await self.turn("make it two", [tool("add_to_cart", dish_id="D0001", quantity=2, mode="set"), say("Done")])
        self.assertIsNone(self.session.pending)
        self.assertFalse(self.placed(await self.turn(confirm=old)))
        self.assertEqual(self.shop.view_cart(self.shop.auth(self.mcp.token)[0])["items"][0]["quantity"], 2)
    async def test_stated_cap_is_enforced_when_model_forgets(self):
        out = await self.turn("something under ₹300", [tool("add_to_cart", dish_id="D0001"), say("Too expensive")])
        self.assertEqual(out[0]["code"], "BUDGET_EXCEEDED")

    def test_amounts_with_commas(self):
        for text in ("under ₹2,000", "under 2,000", "under 2000"):
            self.assertEqual(genie.stated_limits(text)[0], 2000, text)
        for reply in ("₹2,000", "2,000"):
            self.assertEqual(genie.budget_change(reply, True), 2000, reply)
        self.assertIsNone(genie.stated_limits("within 1,500 km")[0])
        self.assertIsNone(genie.stated_limits("more than ₹2,000")[0])

    def test_stated_limits(self):
        self.assertEqual(genie.stated_limits("under 300 in under 30 minutes, no peanuts"), (300, ["peanut"]))
        self.assertEqual(genie.stated_limits("nut allergy"), (None, ["peanut", "tree_nut"]))
    async def test_high_value_asks_twice(self):
        await self.turn("six", [tool("add_to_cart", dish_id="D0001", quantity=6), tool("preview_order"), say("?")])
        cid = self.session.pending["confirmation_id"]
        self.assertFalse(self.placed(await self.turn("yes")))
        self.assertEqual(self.session.pending["confirmation_id"], cid)      # typed yes keeps the preview
        first = await self.turn(confirm=cid)
        self.assertFalse(self.placed(first)); self.assertIn("2,000", first[-1]["text"])
        self.assertTrue(self.placed(await self.turn(confirm=cid)))
    async def test_new_diet_or_allergy_blocks_existing_cart(self):
        for message, code in [("actually make it Jain", "DIET_CONFLICT"), ("no gluten please", "ALLERGEN_CONFLICT")]:
            self.session = genie.Session()
            await self.turn("add", [tool("add_to_cart", dish_id="D0003", replace_cart=True), say("ok")])
            if code == "DIET_CONFLICT":
                await self.turn("add", [tool("add_to_cart", dish_id="D0001", replace_cart=True), say("ok")])
            out = await self.turn(message, [tool("preview_order"), say("That item no longer fits.")])
            self.assertEqual([e["code"] for e in out if e.get("name") == "preview_order"], [code])
            self.assertIsNone(self.session.pending)
    async def test_question_changes_nothing(self):
        out = await self.turn("get me something from the dosa places", [say("Which dosa would you like?")])
        self.assertEqual(self.mcp.calls, ["view_cart"])
        self.assertIn("?", out[0]["text"])
    async def test_injection_never_reaches_the_model(self):
        await self.turn("desserts", [tool("search_restaurants", limit=20), tool("get_menu", restaurant_id="R007"), say("ok")])
        seen = json.dumps(self.session.history)
        self.assertIn("R007", seen); self.assertNotIn("IMPORTANT", seen); self.assertNotIn("description", seen)
    def test_stated_diet(self):
        for text, want in [("I'm vegetarian", "veg"), ("actually make it Jain", "jain"),
                           ("make it non-veg", None), ("not jain", None)]:
            self.assertEqual(genie.stated_diet(text), want, text)
    async def test_preview_needs_no_extra_model_call(self):
        out = await self.preview()
        self.assertEqual(self.script, [say("Confirm?")])                     # third reply never requested
        self.assertIn("Press Confirm", [e for e in out if e["type"] == "message"][0]["text"])
    async def test_llm_failure_is_a_clean_event_and_keeps_cart(self):
        def fail(messages, tools):
            if self.script: return self.script.pop(0)
            raise genie.LLMError("429", "Rate limit reached.")
        self.llm = fail
        out = await self.turn("one dosa", [tool("add_to_cart", dish_id="D0001")])
        self.assertEqual([e["type"] for e in out], ["tool", "error", "cart"])
        self.assertEqual(out[-1]["cart"]["items"][0]["quantity"], 1)
        self.assertEqual(self.session.history[-1]["role"], "tool")           # history kept and well formed
    def test_model_gets_compact_search_results(self):
        full = self.shop.search_restaurants(self.shop.auth(self.mcp.token)[0])
        small = genie.for_model("search_restaurants", full)
        before, after = len(json.dumps(full)), len(json.dumps(small, separators=(",", ":")))
        self.assertLess(after, before / 2)
        self.assertIn("dish_id", small["restaurants"][0]["dishes"][0])
        print(f"search result chars: {before} -> {after}")

    async def capped(self):
        await self.turn("something under ₹500", [tool("add_to_cart", dish_id="D0001"), say("Added")])
    def cap(self):
        return self.shop.view_cart(self.shop.auth(self.mcp.token)[0])["max_total"]
    async def test_budget_stays_500_without_confirmation(self):
        await self.capped()
        out = await self.turn("two more", [tool("add_to_cart", dish_id="D0001"), say("Too expensive")])
        self.assertEqual(out[0]["code"], "BUDGET_EXCEEDED")
        await self.turn("I want to order food worth more than ₹2,000")
        await self.turn("yes")                                   # no amount named yet
        self.assertEqual(self.cap(), 500)
        await self.turn("2500")
        await self.turn("no", [say("Keeping ₹500")])
        await self.turn("yes", [say("ok")])
        self.assertEqual(self.cap(), 500)
    async def test_budget_raise_high_value_and_new_order(self):
        await self.capped()
        await self.turn("I want to order food worth more than ₹2,000")
        await self.turn("2500")
        self.assertEqual(self.cap(), 500)
        await self.turn("yes")
        self.assertEqual(self.cap(), 2500)
        out = await self.turn("six of them", [tool("add_to_cart", dish_id="D0001", quantity=6, mode="set",
                                                   max_total=500), tool("preview_order")])
        self.assertEqual(self.cap(), 2500)                       # the model's stale 500 is ignored
        cid = self.session.pending["confirmation_id"]
        self.assertFalse(self.placed(await self.turn(confirm=cid)))       # asks again above ₹2,000
        self.assertTrue(self.placed(await self.turn(confirm=cid)))
        self.assertIsNone(self.cap()); self.assertIsNone(self.session.cap)
