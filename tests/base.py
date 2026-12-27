import atexit, json, shutil, sqlite3, tempfile, unittest
from unittest import mock
from datetime import datetime
from pathlib import Path
from twiggy import db
from twiggy.policy import Config
from twiggy.service import Shop, Rejected

DATA = Path(__file__).parents[1] / "data"
RAW = {r["id"]: r for r in json.loads((DATA / "restaurants.json").read_text())}
_SEED_DIR = tempfile.TemporaryDirectory()
atexit.register(_SEED_DIR.cleanup)
SEEDED = _SEED_DIR.name + "/seed.db"
_c = db.connect(SEEDED); db.seed(_c, DATA); _c.close()
at = lambda s: datetime.fromisoformat(f"2026-12-26T{s}:00+05:30")

class Tracked(sqlite3.Connection):
    closed = False
    def close(self):
        super().close()
        self.closed = True

class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)                 # cleanups run last-in, first-out
        opened, real = [], sqlite3.connect
        def connect(*args, **kwargs):
            opened.append(real(*args, factory=Tracked, **kwargs))
            return opened[-1]
        def all_closed():
            leaked = [c for c in opened if not c.closed]
            for c in leaked: c.close()
            self.assertEqual(len(leaked), 0, "unclosed SQLite connections")
        self.addCleanup(all_closed)
        patcher = mock.patch("sqlite3.connect", connect)
        patcher.start(); self.addCleanup(patcher.stop)
        self.path = self.tmp.name + "/t.db"; shutil.copy(SEEDED, self.path)
        self.t, self.hour = 1000.0, "13:00"
        self.shop = self.make()
    def make(self, **cfg):
        con = db.connect(self.path)
        self.addCleanup(con.close)          # every shop a test makes is closed, even if replaced
        return Shop(con, wall=lambda: self.t, clock=lambda: at(self.hour), cfg=Config(**cfg))
    def user(self, diet="nonveg", allergens=(), city="Bengaluru", budget=None):
        tok = self.shop.eval_token(diet, list(allergens), city, budget)
        return tok, self.shop.auth(tok)[0]
    def web(self, email="a@b.co", city="Bengaluru", **kw):
        tok = self.shop.signup(email, "password1", "nonveg", [], city, **kw)
        return tok, self.shop.auth(tok)[0]
    def code(self, want, fn, *a, **k):
        with self.assertRaises(Rejected) as e: fn(*a, **k)
        self.assertEqual(e.exception.code, want)
    def patch_doc(self, table, key, **kw):
        d = {**self.shop.doc(table, key), **kw}
        self.shop.con.execute(f"UPDATE {table} SET doc=? WHERE id=?", (json.dumps(d), key))
    def dish(self, rid):
        return self.shop._dishes(rid)[0]["id"]
    def ready(self, **kw):
        tok, uid = self.user(**kw); self.shop.add_to_cart(uid, "D0001")
        return tok, uid, self.shop.preview_order(uid)["confirmation_id"]
