import json, sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS restaurants(id TEXT PRIMARY KEY, city TEXT, doc TEXT);
CREATE TABLE IF NOT EXISTS dishes(id TEXT PRIMARY KEY, restaurant_id TEXT, doc TEXT);
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, email TEXT UNIQUE, pw TEXT, doc TEXT);
CREATE TABLE IF NOT EXISTS tokens(hash TEXT PRIMARY KEY, user_id INT, kind TEXT, expires REAL);
CREATE TABLE IF NOT EXISTS carts(user_id INT PRIMARY KEY, doc TEXT);
CREATE TABLE IF NOT EXISTS confirmations(hash TEXT PRIMARY KEY, user_id INT, snapshot TEXT,
  expires REAL, approved INT DEFAULT 0, state TEXT DEFAULT 'open');
CREATE TABLE IF NOT EXISTS orders(id TEXT PRIMARY KEY, user_id INT, doc TEXT, placed REAL, cancelled REAL);
"""

def connect(path):
    con = sqlite3.connect(path, isolation_level=None, timeout=10, check_same_thread=False)
    try:
        con.executescript(SCHEMA)
    except BaseException:
        con.close()
        raise
    return con

def seed(con, data_dir):
    load = lambda n: json.loads((Path(data_dir) / n).read_text())
    con.executemany("INSERT OR IGNORE INTO restaurants VALUES(?,?,?)",
                    [(r["id"], r["city"], json.dumps(r)) for r in load("restaurants.json")])
    con.executemany("INSERT OR IGNORE INTO dishes VALUES(?,?,?)",
                    [(d["id"], d["restaurant_id"], json.dumps(d)) for d in load("dishes.json")])
