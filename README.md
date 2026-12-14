# Local Khatai

A shopkeeper dashboard for a neighbourhood shop: customers, orders, payments, deliveries,
outstanding balances (khata), AI order reading ("same as last week") and payment reminder drafts.

- Backend: Python FastAPI + SQLite (plain `sqlite3`, no ORM)
- Frontend: responsive vanilla JS dashboard served by FastAPI (no build step)
- Secrets: API keys live only in server environment variables; the browser never sees them
- Auth: owner login, PBKDF2 password hashing, signed 12-hour tokens, login throttling

## Run locally

```bash
python -m venv .venv && source .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env        # then edit OWNER_EMAIL / OWNER_PASSWORD (and keys if you have them)
SEED_DEMO=1 uvicorn backend.main:app --reload         # SEED_DEMO=1 loads sample data once
```
Open http://localhost:8000 and sign in. API docs: http://localhost:8000/api/docs

Run the logic tests: `python -m tests.test_core`

## Push to GitHub

```bash
git init && git add . && git commit -m "Local Khatai"
git branch -M main
git remote add origin https://github.com/<you>/local-khatai.git
git push -u origin main
```
`.env` and `*.db` are git-ignored. Never commit keys.

## Deploy (live link)

GitHub Pages cannot run Python. Use a host that runs Docker/Python:
- **Render**: New → Blueprint → pick the repo (`render.yaml` is included). Add env vars in the dashboard.
  SQLite needs the persistent disk, which requires a paid plan.
- **Railway / Fly.io**: deploy the Dockerfile and mount a volume at `/data`.

## How the pieces work

| Feature | Where |
|---|---|
| Customers, orders, payments, deliveries APIs | `backend/main.py` |
| "Same as last week" + free-text orders | `backend/ai.py` (`interpret`) |
| Outstanding balance = confirmed/delivered orders − payments | `balances()` in `main.py` |
| Reminder drafts (AI or template, WhatsApp link) | `ai.draft_reminder`, `/api/customers/{id}/reminder` |
| Daily delivery + collection dashboard | `/api/dashboard/today`, "Today" tab |
| Customer memory | `backend/memory.py` |

"Same as last week" is resolved in code: it finds the customer's order closest to 7 days ago and
applies any changes ("but no sugar, add 2 kg onions"). With `ANTHROPIC_API_KEY` set, an LLM reads
free-form messages (including Hindi/Hinglish); without it, a rule-based parser handles common phrasing.
Prices come from the customer's earlier orders; unknown prices are highlighted for you to fill in.

## Geniffy SDK: one thing to check

I could not verify Geniffy's SDK API, so the integration is isolated in two functions in
`backend/memory.py` (`_geniffy_add`, `_geniffy_search`). Install the package named in Geniffy's docs,
set `GENIFFY_API_KEY`, and adjust those two functions to the real method names.
Until then, memory is stored in SQLite and the app works fully.

## Before real customers use it
- Serve over HTTPS (Render/Railway do this) and set a strong `OWNER_PASSWORD`.
- Back up the SQLite file regularly (`/data/khatai.db`).
- Single owner account by design; add roles if staff need access.
