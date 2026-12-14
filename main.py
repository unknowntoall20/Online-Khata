import datetime as dt
import json
import os
import time
from pathlib import Path
from typing import List, Optional
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

load_dotenv()

from fastapi import Depends, FastAPI, HTTPException, Request  # noqa: E402
from fastapi.responses import FileResponse  # noqa: E402
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402
from pydantic import BaseModel, Field  # noqa: E402

from . import ai, db, security  # noqa: E402
from .memory import store as memory  # noqa: E402

FRONTEND = Path(__file__).resolve().parent.parent / "frontend"
app = FastAPI(title="Local Khatai", docs_url="/api/docs", redoc_url=None, openapi_url="/api/openapi.json")
bearer = HTTPBearer(auto_error=False)

ORDER_STATUS = {"request", "confirmed", "delivered", "cancelled"}
DELIVERY_STATUS = {"pending", "out", "delivered", "failed"}
METHODS = {"cash", "upi", "card", "bank", "other"}


def today() -> dt.date:
    return dt.datetime.now(ZoneInfo(os.getenv("SHOP_TZ", "Asia/Kolkata"))).date()


def check_date(value: Optional[str], default: Optional[dt.date] = None) -> str:
    if not value:
        return (default or today()).isoformat()
    try:
        return dt.date.fromisoformat(value).isoformat()
    except ValueError:
        raise HTTPException(400, "Dates must look like 2026-12-31.")


# ---------------------------------------------------------------- startup
@app.on_event("startup")
def startup():
    db.init_db()
    conn = db.connect()
    try:
        if not conn.execute("SELECT 1 FROM owners LIMIT 1").fetchone():
            email, pw = os.getenv("OWNER_EMAIL", "").strip().lower(), os.getenv("OWNER_PASSWORD", "")
            if email and pw:
                conn.execute(
                    "INSERT INTO owners(email, password_hash, shop_name) VALUES(?,?,?)",
                    (email, security.hash_password(pw), os.getenv("SHOP_NAME", "My Shop")),
                )
                conn.commit()
        if os.getenv("SEED_DEMO") == "1" and not conn.execute("SELECT 1 FROM customers LIMIT 1").fetchone():
            from .seed import seed

            seed(conn, today(), memory)
    finally:
        conn.close()


# ---------------------------------------------------------------- auth
class LoginIn(BaseModel):
    email: str = Field(min_length=3, max_length=200)
    password: str = Field(min_length=1, max_length=200)
    shop_name: str = Field(default="My Shop", max_length=120)


_fails = {}


def _throttle(key: str):
    now = time.time()
    _fails[key] = [t for t in _fails.get(key, []) if now - t < 600]
    if len(_fails[key]) >= 6:
        raise HTTPException(429, "Too many failed attempts. Try again in 10 minutes.")


def current_owner(creds: HTTPAuthorizationCredentials = Depends(bearer), conn=Depends(db.get_db)):
    owner_id = security.read_token(conn, creds.credentials) if creds else None
    row = conn.execute("SELECT * FROM owners WHERE id=?", (owner_id,)).fetchone() if owner_id else None
    if not row:
        raise HTTPException(401, "Please sign in.")
    return row


@app.get("/api/health")
def health():
    return {"ok": True, "memory": memory.backend, "ai": bool(os.getenv("ANTHROPIC_API_KEY"))}


@app.get("/api/auth/status")
def auth_status(conn=Depends(db.get_db)):
    return {"setup_needed": not conn.execute("SELECT 1 FROM owners LIMIT 1").fetchone()}


@app.post("/api/auth/register")
def register(body: LoginIn, conn=Depends(db.get_db)):
    if conn.execute("SELECT 1 FROM owners LIMIT 1").fetchone():
        raise HTTPException(403, "An owner account already exists. Sign in instead.")
    if len(body.password) < 8:
        raise HTTPException(400, "Use a password with at least 8 characters.")
    cur = conn.execute(
        "INSERT INTO owners(email, password_hash, shop_name) VALUES(?,?,?)",
        (body.email.strip().lower(), security.hash_password(body.password), body.shop_name.strip() or "My Shop"),
    )
    conn.commit()
    return {"token": security.make_token(conn, cur.lastrowid)}


@app.post("/api/auth/login")
def login(body: LoginIn, request: Request, conn=Depends(db.get_db)):
    key = f"{request.client.host if request.client else '?'}|{body.email.lower()}"
    _throttle(key)
    row = conn.execute("SELECT * FROM owners WHERE email=?", (body.email.strip().lower(),)).fetchone()
    if not row or not security.verify_password(body.password, row["password_hash"]):
        _fails.setdefault(key, []).append(time.time())
        raise HTTPException(401, "Email or password is not correct.")
    return {"token": security.make_token(conn, row["id"])}


@app.get("/api/me")
def me(owner=Depends(current_owner)):
    return {"email": owner["email"], "shop_name": owner["shop_name"], "today": today().isoformat()}


# ---------------------------------------------------------------- helpers
def balances(conn):
    rows = conn.execute(
        """SELECT c.id,
           COALESCE((SELECT SUM(total) FROM orders o WHERE o.customer_id=c.id AND o.status IN ('confirmed','delivered')),0) AS billed,
           COALESCE((SELECT SUM(amount) FROM payments p WHERE p.customer_id=c.id),0) AS paid,
           (SELECT MAX(paid_at) FROM payments p WHERE p.customer_id=c.id) AS last_payment
           FROM customers c"""
    ).fetchall()
    return {r["id"]: {"billed": round(r["billed"], 2), "paid": round(r["paid"], 2),
                      "balance": round(r["billed"] - r["paid"], 2), "last_payment": r["last_payment"]} for r in rows}


def order_dict(r):
    d = dict(r)
    d["items"] = json.loads(d.pop("items_json"))
    return d


def fetch_orders(conn, where="", params=()):
    rows = conn.execute(
        "SELECT o.*, c.name AS customer_name, c.phone, c.address FROM orders o "
        f"JOIN customers c ON c.id=o.customer_id {where} ORDER BY o.id DESC LIMIT 500",
        params,
    ).fetchall()
    return [order_dict(r) for r in rows]


def get_customer(conn, cid: int):
    row = conn.execute("SELECT * FROM customers WHERE id=?", (cid,)).fetchone()
    if not row:
        raise HTTPException(404, "Customer not found.")
    return row


def get_order(conn, oid: int):
    row = conn.execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()
    if not row:
        raise HTTPException(404, "Order not found.")
    return row


def items_total(items):
    return round(sum(i.qty * i.price for i in items), 2)


def summary(items):
    return ", ".join(f"{i['qty']:g}{(' ' + i['unit']) if i.get('unit') else ''} {i['name']}" for i in items)


# ---------------------------------------------------------------- customers
class CustomerIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    phone: str = Field(default="", max_length=20)
    address: str = Field(default="", max_length=300)
    notes: str = Field(default="", max_length=1000)


@app.get("/api/customers")
def list_customers(owner=Depends(current_owner), conn=Depends(db.get_db)):
    bal = balances(conn)
    out = []
    for r in conn.execute("SELECT * FROM customers ORDER BY name COLLATE NOCASE").fetchall():
        out.append({**dict(r), **bal[r["id"]]})
    return out


@app.post("/api/customers", status_code=201)
def create_customer(body: CustomerIn, owner=Depends(current_owner), conn=Depends(db.get_db)):
    cur = conn.execute("INSERT INTO customers(name, phone, address, notes) VALUES(?,?,?,?)",
                       (body.name.strip(), body.phone.strip(), body.address.strip(), body.notes.strip()))
    conn.commit()
    if body.notes.strip():
        memory.remember(conn, cur.lastrowid, body.notes, "profile")
    return {"id": cur.lastrowid}


@app.put("/api/customers/{cid}")
def update_customer(cid: int, body: CustomerIn, owner=Depends(current_owner), conn=Depends(db.get_db)):
    get_customer(conn, cid)
    conn.execute("UPDATE customers SET name=?, phone=?, address=?, notes=? WHERE id=?",
                 (body.name.strip(), body.phone.strip(), body.address.strip(), body.notes.strip(), cid))
    conn.commit()
    return {"ok": True}


@app.delete("/api/customers/{cid}")
def delete_customer(cid: int, owner=Depends(current_owner), conn=Depends(db.get_db)):
    get_customer(conn, cid)
    conn.execute("DELETE FROM customers WHERE id=?", (cid,))
    conn.commit()
    return {"ok": True}


@app.get("/api/customers/{cid}")
def customer_detail(cid: int, owner=Depends(current_owner), conn=Depends(db.get_db)):
    c = get_customer(conn, cid)
    return {**dict(c), **balances(conn)[cid], "memory": memory.recall(conn, cid)}


@app.get("/api/customers/{cid}/ledger")
def ledger(cid: int, owner=Depends(current_owner), conn=Depends(db.get_db)):
    get_customer(conn, cid)
    entries = []
    for o in conn.execute("SELECT * FROM orders WHERE customer_id=? AND status IN ('confirmed','delivered')", (cid,)):
        entries.append({"date": o["order_date"], "sort": (o["order_date"], 0, o["id"]), "type": "order",
                        "ref": o["id"], "desc": summary(json.loads(o["items_json"])), "debit": o["total"], "credit": 0})
    for p in conn.execute("SELECT * FROM payments WHERE customer_id=?", (cid,)):
        entries.append({"date": p["paid_at"], "sort": (p["paid_at"], 1, p["id"]), "type": "payment",
                        "ref": p["id"], "desc": f"Paid by {p['method']}" + (f" ({p['note']})" if p["note"] else ""),
                        "debit": 0, "credit": p["amount"]})
    entries.sort(key=lambda e: e["sort"])
    running = 0.0
    for e in entries:
        running += e["debit"] - e["credit"]
        e["balance"] = round(running, 2)
        del e["sort"]
    return entries


class MemoryIn(BaseModel):
    text: str = Field(min_length=1, max_length=1000)


@app.post("/api/customers/{cid}/memory", status_code=201)
def add_memory(cid: int, body: MemoryIn, owner=Depends(current_owner), conn=Depends(db.get_db)):
    get_customer(conn, cid)
    memory.remember(conn, cid, body.text, "note")
    return {"ok": True}


@app.get("/api/customers/{cid}/reminder")
def reminder(cid: int, owner=Depends(current_owner), conn=Depends(db.get_db)):
    c = get_customer(conn, cid)
    b = balances(conn)[cid]
    if b["balance"] <= 0:
        raise HTTPException(400, "This customer has no outstanding balance.")
    recent = [summary(json.loads(r["items_json"])) for r in conn.execute(
        "SELECT items_json FROM orders WHERE customer_id=? AND status IN ('confirmed','delivered') ORDER BY id DESC LIMIT 3", (cid,))]
    mem = [m["text"] for m in memory.recall(conn, cid)["local"]]
    text, used_ai = ai.draft_reminder(owner["shop_name"], dict(c), b["balance"], b["last_payment"], recent, mem)
    digits = "".join(ch for ch in c["phone"] if ch.isdigit())
    if len(digits) == 10:
        digits = "91" + digits
    from urllib.parse import quote
    link = f"https://wa.me/{digits}?text={quote(text)}" if digits else ""
    return {"text": text, "whatsapp_url": link, "balance": b["balance"], "ai": used_ai}


# ---------------------------------------------------------------- orders
class Item(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    qty: float = Field(default=1, gt=0, le=100000)
    unit: str = Field(default="", max_length=20)
    price: float = Field(default=0, ge=0, le=10000000)


class OrderIn(BaseModel):
    customer_id: int
    items: List[Item] = Field(min_length=1)
    order_date: Optional[str] = None
    delivery_date: Optional[str] = None
    status: str = "confirmed"
    source_text: str = Field(default="", max_length=2000)


class OrderPatch(BaseModel):
    items: Optional[List[Item]] = None
    delivery_date: Optional[str] = None
    status: Optional[str] = None


class InterpretIn(BaseModel):
    customer_id: int
    text: str = Field(min_length=1, max_length=2000)


def _remember_order(conn, customer_id, items, source_text=""):
    line = "Ordered: " + summary([i if isinstance(i, dict) else i.model_dump() for i in items])
    if source_text:
        line += f' (customer said: "{source_text[:200]}")'
    memory.remember(conn, customer_id, line, "order")


@app.get("/api/orders")
def list_orders(date: Optional[str] = None, status: Optional[str] = None, customer_id: Optional[int] = None,
                owner=Depends(current_owner), conn=Depends(db.get_db)):
    where, params = [], []
    if date:
        where.append("o.delivery_date=?"); params.append(check_date(date))
    if status:
        where.append("o.status=?"); params.append(status)
    if customer_id:
        where.append("o.customer_id=?"); params.append(customer_id)
    return fetch_orders(conn, ("WHERE " + " AND ".join(where)) if where else "", tuple(params))


@app.post("/api/orders/interpret")
def interpret_order(body: InterpretIn, owner=Depends(current_owner), conn=Depends(db.get_db)):
    get_customer(conn, body.customer_id)
    mem = [m["text"] for m in memory.recall(conn, body.customer_id, body.text)["local"]]
    result = ai.interpret(conn, body.customer_id, body.text, today(), mem)
    result["remote_memory"] = memory.recall(conn, body.customer_id, body.text)["remote"]
    return result


@app.post("/api/orders", status_code=201)
def create_order(body: OrderIn, owner=Depends(current_owner), conn=Depends(db.get_db)):
    get_customer(conn, body.customer_id)
    if body.status not in {"request", "confirmed"}:
        raise HTTPException(400, "New orders can start as a request or confirmed.")
    od = check_date(body.order_date)
    dd = check_date(body.delivery_date, dt.date.fromisoformat(od))
    cur = conn.execute(
        "INSERT INTO orders(customer_id, items_json, total, status, order_date, delivery_date, source_text) VALUES(?,?,?,?,?,?,?)",
        (body.customer_id, json.dumps([i.model_dump() for i in body.items]), items_total(body.items),
         body.status, od, dd, body.source_text))
    conn.commit()
    if body.status == "confirmed":
        _remember_order(conn, body.customer_id, body.items, body.source_text)
    return {"id": cur.lastrowid}


@app.patch("/api/orders/{oid}")
def patch_order(oid: int, body: OrderPatch, owner=Depends(current_owner), conn=Depends(db.get_db)):
    o = get_order(conn, oid)
    sets, params = [], []
    if body.items is not None:
        if not body.items:
            raise HTTPException(400, "An order needs at least one item.")
        sets += ["items_json=?", "total=?"]
        params += [json.dumps([i.model_dump() for i in body.items]), items_total(body.items)]
    if body.delivery_date:
        sets.append("delivery_date=?"); params.append(check_date(body.delivery_date))
    if body.status:
        if body.status not in ORDER_STATUS:
            raise HTTPException(400, "Unknown order status.")
        sets.append("status=?"); params.append(body.status)
    if not sets:
        return {"ok": True}
    conn.execute(f"UPDATE orders SET {', '.join(sets)} WHERE id=?", (*params, oid))
    conn.commit()
    if body.status == "confirmed" and o["status"] == "request":
        items = body.items if body.items is not None else json.loads(o["items_json"])
        _remember_order(conn, o["customer_id"], items, o["source_text"])
    return {"ok": True}


class DeliveryPatch(BaseModel):
    delivery_status: str


@app.patch("/api/orders/{oid}/delivery")
def update_delivery(oid: int, body: DeliveryPatch, owner=Depends(current_owner), conn=Depends(db.get_db)):
    o = get_order(conn, oid)
    if body.delivery_status not in DELIVERY_STATUS:
        raise HTTPException(400, "Unknown delivery status.")
    if o["status"] in ("request", "cancelled"):
        raise HTTPException(400, "Approve the order before updating delivery.")
    status = "delivered" if body.delivery_status == "delivered" else "confirmed"
    conn.execute("UPDATE orders SET delivery_status=?, status=? WHERE id=?", (body.delivery_status, status, oid))
    conn.commit()
    return {"ok": True}


@app.get("/api/deliveries")
def deliveries(date: Optional[str] = None, owner=Depends(current_owner), conn=Depends(db.get_db)):
    d = check_date(date)
    bal = balances(conn)
    rows = fetch_orders(conn, "WHERE o.delivery_date=? AND o.status IN ('confirmed','delivered')", (d,))
    for r in rows:
        r["customer_balance"] = bal[r["customer_id"]]["balance"]
    return rows


# ---------------------------------------------------------------- payments
class PaymentIn(BaseModel):
    customer_id: int
    amount: float = Field(gt=0, le=10000000)
    method: str = "cash"
    paid_at: Optional[str] = None
    note: str = Field(default="", max_length=300)
    order_id: Optional[int] = None


@app.get("/api/payments")
def list_payments(customer_id: Optional[int] = None, owner=Depends(current_owner), conn=Depends(db.get_db)):
    sql = "SELECT p.*, c.name AS customer_name FROM payments p JOIN customers c ON c.id=p.customer_id"
    params = ()
    if customer_id:
        sql += " WHERE p.customer_id=?"; params = (customer_id,)
    return [dict(r) for r in conn.execute(sql + " ORDER BY p.paid_at DESC, p.id DESC LIMIT 300", params)]


@app.post("/api/payments", status_code=201)
def create_payment(body: PaymentIn, owner=Depends(current_owner), conn=Depends(db.get_db)):
    get_customer(conn, body.customer_id)
    if body.method not in METHODS:
        raise HTTPException(400, "Choose cash, UPI, card, bank or other.")
    cur = conn.execute("INSERT INTO payments(customer_id, order_id, amount, method, paid_at, note) VALUES(?,?,?,?,?,?)",
                       (body.customer_id, body.order_id, round(body.amount, 2), body.method, check_date(body.paid_at), body.note))
    conn.commit()
    memory.remember(conn, body.customer_id, f"Paid ₹{body.amount:g} by {body.method} on {check_date(body.paid_at)}", "payment")
    return {"id": cur.lastrowid, "balance": balances(conn)[body.customer_id]["balance"]}


@app.delete("/api/payments/{pid}")
def delete_payment(pid: int, owner=Depends(current_owner), conn=Depends(db.get_db)):
    conn.execute("DELETE FROM payments WHERE id=?", (pid,))
    conn.commit()
    return {"ok": True}


# ---------------------------------------------------------------- dashboard
@app.get("/api/dashboard/today")
def dashboard(date: Optional[str] = None, owner=Depends(current_owner), conn=Depends(db.get_db)):
    d = check_date(date)
    bal = balances(conn)
    names = {r["id"]: dict(r) for r in conn.execute("SELECT * FROM customers")}
    requests_ = fetch_orders(conn, "WHERE o.status='request'")
    dels = fetch_orders(conn, "WHERE o.delivery_date=? AND o.status IN ('confirmed','delivered')", (d,))
    for r in dels:
        r["customer_balance"] = bal[r["customer_id"]]["balance"]
    due_today = {r["customer_id"] for r in dels}
    collections = sorted(
        [{"customer_id": cid, "name": names[cid]["name"], "phone": names[cid]["phone"],
          "balance": b["balance"], "last_payment": b["last_payment"], "delivering_today": cid in due_today}
         for cid, b in bal.items() if b["balance"] > 0.009],
        key=lambda x: (not x["delivering_today"], -x["balance"]))
    collected = conn.execute("SELECT COALESCE(SUM(amount),0) AS s FROM payments WHERE paid_at=?", (d,)).fetchone()["s"]
    return {
        "date": d, "requests": requests_, "deliveries": dels, "collections": collections,
        "stats": {
            "requests": len(requests_),
            "deliveries_total": len(dels),
            "deliveries_done": sum(1 for r in dels if r["delivery_status"] == "delivered"),
            "collected_today": round(collected, 2),
            "outstanding_total": round(sum(c["balance"] for c in collections), 2),
        },
    }


# ---------------------------------------------------------------- frontend
app.mount("/static", StaticFiles(directory=FRONTEND), name="static")


@app.get("/")
def index():
    return FileResponse(FRONTEND / "index.html")
