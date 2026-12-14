"""Run: python -m tests.test_core   (needs no FastAPI)"""
import datetime as dt, json, os, tempfile
os.environ["DATABASE_PATH"] = os.path.join(tempfile.mkdtemp(), "t.db")
os.environ.pop("ANTHROPIC_API_KEY", None)
from backend import ai, db, security
from backend.memory import MemoryStore
from backend.seed import seed

db.init_db()
conn = db.connect()
mem = MemoryStore()
today = dt.date(2026, 12, 12)
seed(conn, today, mem)

# auth
h = security.hash_password("secret123")
assert security.verify_password("secret123", h) and not security.verify_password("nope", h)
tok = security.make_token(conn, 1)
assert security.read_token(conn, tok) == 1 and security.read_token(conn, tok + "x") is None

# same as last week -> copies the order from 7 days ago
r = ai.interpret(conn, 1, "same as last week", today)
assert [i["name"] for i in r["items"]] == ["Rice", "Milk", "Sugar", "Eggs"], r
assert r["total"] == 5*60 + 7*56 + 44 + 12*7, r["total"]

# with changes
r = ai.interpret(conn, 1, "same as last week but no sugar, add 2 kg onions", today)
names = [i["name"] for i in r["items"]]
assert "Sugar" not in names and "onions" in names, r
assert next(i for i in r["items"] if i["name"] == "onions")["qty"] == 2

# fresh order, qty-first and qty-last styles, plus quantity override
r = ai.interpret(conn, 2, "2 kg rice, milk 3 litres and 1 dozen eggs", today)
got = {i["name"]: (i["qty"], i["unit"]) for i in r["items"]}
assert got == {"rice": (2.0, "kg"), "milk": (3.0, "l"), "eggs": (1.0, "dozen")}, got
r = ai.interpret(conn, 1, "same as last week but rice 10 kg", today)
assert next(i for i in r["items"] if i["name"] == "Rice")["qty"] == 10

# customer with no history
cid = conn.execute("INSERT INTO customers(name) VALUES('New')").lastrowid
r = ai.interpret(conn, cid, "same as last week", today)
assert r["items"] == [] and r["confidence"] == "low"

# memory + balance
mem.remember(conn, 1, "Likes early delivery", "note")
assert any("early" in m["text"] for m in mem.recall(conn, 1)["local"])
billed = conn.execute("SELECT SUM(total) s FROM orders WHERE customer_id=3 AND status IN ('confirmed','delivered')").fetchone()["s"]
assert billed == 820 * 4, billed
print("all core tests passed; memory backend:", mem.backend)
