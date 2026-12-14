"""Demo data so the dashboard is not empty. Enabled with SEED_DEMO=1."""
import datetime as dt
import json


def seed(conn, today, memory):
    people = [("Sharma Ji", "9830011111", "12 Lake Road", "Prefers delivery before 9 am. Diabetic, takes no sugar."),
              ("Mitra Family", "9830022222", "B-4 Green Apartments", "Pays by UPI on Sundays."),
              ("Rina Das", "9830033333", "45 Park Street", "Likes Basmati rice only.")]
    ids = []
    for n, p, a, note in people:
        cur = conn.execute("INSERT INTO customers(name, phone, address, notes) VALUES(?,?,?,?)", (n, p, a, note))
        ids.append(cur.lastrowid)
        memory.remember(conn, cur.lastrowid, note, "profile")
    weekly = [
        {"name": "Rice", "qty": 5, "unit": "kg", "price": 60},
        {"name": "Milk", "qty": 7, "unit": "l", "price": 56},
        {"name": "Sugar", "qty": 1, "unit": "kg", "price": 44},
        {"name": "Eggs", "qty": 12, "unit": "pcs", "price": 7},
    ]
    total = sum(i["qty"] * i["price"] for i in weekly)
    for cid in ids:
        for weeks_ago in (3, 2, 1):
            day = (today - dt.timedelta(days=7 * weeks_ago)).isoformat()
            conn.execute(
                "INSERT INTO orders(customer_id, items_json, total, status, delivery_status, order_date, delivery_date) "
                "VALUES(?,?,?,?,?,?,?)", (cid, json.dumps(weekly), total, "delivered", "delivered", day, day))
    conn.execute("INSERT INTO payments(customer_id, amount, method, paid_at) VALUES(?,?,?,?)",
                 (ids[1], total * 3, "upi", (today - dt.timedelta(days=6)).isoformat()))
    conn.execute("INSERT INTO payments(customer_id, amount, method, paid_at) VALUES(?,?,?,?)",
                 (ids[0], total, "cash", (today - dt.timedelta(days=14)).isoformat()))
    conn.execute(
        "INSERT INTO orders(customer_id, items_json, total, status, delivery_status, order_date, delivery_date) "
        "VALUES(?,?,?,?,?,?,?)", (ids[2], json.dumps(weekly), total, "confirmed", "pending", today.isoformat(), today.isoformat()))
    conn.execute("INSERT INTO orders(customer_id, items_json, total, status, order_date, delivery_date, source_text) "
                 "VALUES(?,?,?,?,?,?,?)", (ids[0], json.dumps([{"name": "Rice", "qty": 5, "unit": "kg", "price": 60}]), 300,
                                           "request", today.isoformat(), today.isoformat(), "same as last week but no sugar"))
    conn.commit()
