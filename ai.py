"""Order interpretation and reminder drafting.

"Same as last week" is resolved in plain code (reliable, auditable). The LLM,
if configured, only helps with free-form changes ("same but no sugar, add 2 eggs").
Without ANTHROPIC_API_KEY a rule-based parser handles the common cases.
All keys stay on the server.
"""
import datetime as dt
import json
import logging
import os
import re

import requests

log = logging.getLogger("khatai.ai")

UNIT_MAP = {
    "kg": "kg", "kgs": "kg", "g": "g", "gm": "g", "gms": "g", "gram": "g", "grams": "g",
    "l": "l", "ltr": "l", "litre": "l", "litres": "l", "liter": "l", "liters": "l",
    "ml": "ml", "pcs": "pcs", "pc": "pcs", "piece": "pcs", "pieces": "pcs",
    "packet": "packet", "packets": "packet", "pkt": "packet", "dozen": "dozen",
    "bottle": "bottle", "bottles": "bottle", "box": "box",
}
UNITS = "|".join(sorted(UNIT_MAP, key=len, reverse=True))
QTY_FIRST = re.compile(rf"^(\d+(?:\.\d+)?)\s*({UNITS})?\s*(?:of\s+)?(.+)$", re.I)
QTY_LAST = re.compile(rf"^(.+?)\s+(\d+(?:\.\d+)?)\s*({UNITS})?$", re.I)
SAME = re.compile(
    r"same as (?:last|previous|prev)\s*(?:week|time|order)?|same as usual|same as before|"
    r"as usual|the usual|usual order|repeat (?:last|previous)|last week'?s? order|same order|^same\b",
    re.I,
)
REMOVE = re.compile(r"\b(?:but\s+)?(?:no|without|except|skip|remove|minus|cancel)\s+([^,.;]+)", re.I)
FILLER = re.compile(r"^(?:and|also|plus|add|extra|with|please|pls|bhi|aur)\s+", re.I)


def _norm(name: str) -> str:
    return re.sub(r"\s+", " ", name.strip().lower())


def parse_items(text: str):
    items = []
    for seg in re.split(r",|;|\n|\+|\band\b", text, flags=re.I):
        seg = seg.strip(" .\t")
        for _ in range(3):
            seg = FILLER.sub("", seg).strip()
        if not seg:
            continue
        m = QTY_FIRST.match(seg)
        if m:
            qty, unit, name = float(m.group(1)), m.group(2), m.group(3)
        else:
            m = QTY_LAST.match(seg)
            if m:
                name, qty, unit = m.group(1), float(m.group(2)), m.group(3)
            else:
                name, qty, unit = seg, 1.0, None
        items.append({"name": name.strip(), "qty": qty, "unit": UNIT_MAP.get((unit or "").lower(), "")})
    return items


def base_order(conn, customer_id: int, today: dt.date):
    """Order from about a week ago; else the most recent real order."""
    target = today - dt.timedelta(days=7)
    rows = conn.execute(
        "SELECT * FROM orders WHERE customer_id=? AND status IN ('confirmed','delivered') "
        "AND order_date < ? ORDER BY order_date DESC, id DESC LIMIT 40",
        (customer_id, today.isoformat()),
    ).fetchall()
    if not rows:
        return None
    window = [r for r in rows if 4 <= (today - dt.date.fromisoformat(r["order_date"])).days <= 10]
    if window:
        return min(window, key=lambda r: abs((dt.date.fromisoformat(r["order_date"]) - target).days))
    return rows[0]


def price_for(conn, customer_id: int, name: str):
    key = _norm(name)
    for scope, params in (("customer_id=? AND", (customer_id,)), ("", ())):
        rows = conn.execute(
            f"SELECT items_json FROM orders WHERE {scope} status IN ('confirmed','delivered') ORDER BY id DESC LIMIT 60",
            params,
        ).fetchall()
        for r in rows:
            for it in json.loads(r["items_json"]):
                if _norm(it.get("name", "")) == key and it.get("price"):
                    return float(it["price"])
    return 0.0


def _apply_changes(base_items, change_text):
    items = [dict(i) for i in base_items]
    notes = []
    for m in REMOVE.finditer(change_text):
        for victim in parse_items(m.group(1)):
            before = len(items)
            items = [i for i in items if _norm(i["name"]) != _norm(victim["name"])]
            if len(items) < before:
                notes.append(f"Removed {victim['name']}")
    remaining = REMOVE.sub("", change_text)
    remaining = re.sub(r"\b(but|same|instead|make it|change)\b", " ", remaining, flags=re.I)
    for new in parse_items(remaining):
        hit = next((i for i in items if _norm(i["name"]) == _norm(new["name"])), None)
        if hit:
            hit["qty"] = new["qty"]
            hit["unit"] = new["unit"] or hit.get("unit", "")
            notes.append(f"Set {hit['name']} to {new['qty']:g}")
        else:
            items.append(new)
            notes.append(f"Added {new['name']}")
    return items, notes


def _llm(system: str, user: str, max_tokens: int = 700):
    key = os.getenv("ANTHROPIC_API_KEY", "").strip()
    if not key:
        return None
    try:
        r = requests.post(
            "https://api.anthropic.com/v1/messages",
            headers={"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
            json={
                "model": os.getenv("AI_MODEL", "claude-sonnet-5-5"),
                "max_tokens": max_tokens,
                "system": system,
                "messages": [{"role": "user", "content": user}],
            },
            timeout=30,
        )
        r.raise_for_status()
        return "".join(b.get("text", "") for b in r.json().get("content", []))
    except Exception as exc:
        log.warning("LLM call failed, using fallback: %s", exc)
        return None


def _llm_items(base_items, text, memories):
    system = (
        "You turn a grocery customer's message into an order for a small Indian shop. "
        "Messages may mix English, Hindi or Hinglish. Return ONLY JSON: "
        '{"items":[{"name":str,"qty":number,"unit":str}],"notes":str}. '
        "If the message refers to a previous order, start from BASE_ITEMS and apply the changes. "
        "Do not invent items or prices."
    )
    user = json.dumps({"BASE_ITEMS": base_items, "CUSTOMER_MEMORY": memories[:8], "MESSAGE": text}, ensure_ascii=False)
    out = _llm(system, user)
    if not out:
        return None
    try:
        data = json.loads(re.sub(r"^```(?:json)?|```$", "", out.strip(), flags=re.M).strip())
        items = [
            {"name": str(i["name"]), "qty": float(i.get("qty", 1)), "unit": str(i.get("unit", ""))}
            for i in data["items"] if i.get("name")
        ]
        return items, str(data.get("notes", ""))
    except Exception as exc:
        log.warning("Could not parse LLM output: %s", exc)
        return None


def interpret(conn, customer_id: int, text: str, today: dt.date, memories=None):
    memories = memories or []
    base = base_order(conn, customer_id, today)
    base_items = [{"name": i["name"], "qty": i["qty"], "unit": i.get("unit", "")} for i in json.loads(base["items_json"])] if base else []
    wants_same = bool(SAME.search(text))
    notes, used_llm, confidence = [], False, "high"

    if wants_same and not base:
        notes.append("No earlier order found for this customer, so nothing to repeat.")
        confidence = "low"

    change_text = SAME.sub(" ", text).strip(" ,.;")
    if wants_same and base and not re.search(r"\w", change_text):
        items = base_items
        notes.append(f"Copied order #{base['id']} from {base['order_date']}.")
    else:
        start = base_items if (wants_same and base) else []
        llm = _llm_items(start, text, memories) if os.getenv("ANTHROPIC_API_KEY") else None
        if llm:
            items, note = llm
            used_llm = True
            if note:
                notes.append(note)
        else:
            if start:
                items, changes = _apply_changes(start, change_text)
                notes.append(f"Started from order #{base['id']} ({base['order_date']}).")
                notes.extend(changes)
            else:
                items = parse_items(change_text if wants_same else text)
            if not os.getenv("ANTHROPIC_API_KEY"):
                confidence = "medium"

    missing = 0
    for it in items:
        it["price"] = price_for(conn, customer_id, it["name"])
        missing += 0 if it["price"] else 1
    if missing:
        notes.append(f"{missing} item(s) have no known price. Fill them in before approving.")
    if not items:
        confidence = "low"
        notes.append("Could not find any items in the message.")
    total = round(sum(i["qty"] * i["price"] for i in items), 2)
    return {"items": items, "total": total, "base_order_id": base["id"] if base else None,
            "notes": notes, "confidence": confidence, "used_llm": used_llm}


def draft_reminder(shop: str, customer: dict, balance: float, last_payment, recent_items, memories):
    name = customer["name"]
    amount = f"₹{balance:,.0f}"
    lp = f" Last payment we received was on {last_payment}." if last_payment else ""
    template = (
        f"Namaste {name} ji,\n\n"
        f"This is a gentle reminder from {shop}. Your outstanding balance is {amount}.{lp}\n"
        f"You can pay by UPI or cash on your next delivery. Please let us know if anything looks wrong.\n\n"
        f"Thank you!\n{shop}"
    )
    out = _llm(
        "Write a short, polite WhatsApp payment reminder from a neighbourhood shop to a regular customer. "
        "Warm, never threatening, under 70 words, include the exact amount, no emojis. Return only the message.",
        json.dumps({"shop": shop, "customer": name, "amount_due": amount, "last_payment": last_payment,
                    "recent_items": recent_items, "memory": memories[:5]}, ensure_ascii=False),
        300,
    )
    return (out.strip() if out else template), bool(out)
