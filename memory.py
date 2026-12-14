"""Persistent customer memory.

Every memory is stored in local SQLite (so the app always works) and, when
GENIFFY_API_KEY is set and the SDK is installed, mirrored to Geniffy so
recall can use its semantic search.

IMPORTANT: I could not verify Geniffy's SDK method names. The two functions
`_geniffy_add` and `_geniffy_search` are the ONLY place that touches the SDK.
Check Geniffy's docs and adjust those two functions if the names differ.
Errors there never break the app; it falls back to local memory.
"""
import logging
import os

log = logging.getLogger("khatai.memory")


class MemoryStore:
    def __init__(self):
        self.client = None
        key = os.getenv("GENIFFY_API_KEY", "").strip()
        if key:
            try:
                import geniffy  # type: ignore

                self.client = geniffy.Client(api_key=key)  # UNVERIFIED constructor name
            except Exception as exc:
                log.warning("Geniffy not available, using local memory only: %s", exc)

    @property
    def backend(self) -> str:
        return "geniffy+local" if self.client else "local"

    # ---- the only two SDK touchpoints (adjust to Geniffy's real API) ----
    def _geniffy_add(self, customer_id: int, text: str, kind: str):
        self.client.memories.add(user_id=f"customer-{customer_id}", content=text, metadata={"kind": kind})

    def _geniffy_search(self, customer_id: int, query: str, limit: int):
        res = self.client.memories.search(user_id=f"customer-{customer_id}", query=query, limit=limit)
        return [getattr(r, "content", None) or str(r) for r in res]
    # ---------------------------------------------------------------------

    def remember(self, conn, customer_id: int, text: str, kind: str = "note"):
        text = text.strip()
        if not text:
            return
        conn.execute("INSERT INTO memories(customer_id, kind, text) VALUES(?,?,?)", (customer_id, kind, text))
        conn.commit()
        if self.client:
            try:
                self._geniffy_add(customer_id, text, kind)
            except Exception as exc:
                log.warning("Geniffy add failed: %s", exc)

    def recall(self, conn, customer_id: int, query: str = "", limit: int = 10):
        rows = conn.execute(
            "SELECT id, kind, text, created_at FROM memories WHERE customer_id=? ORDER BY id DESC LIMIT ?",
            (customer_id, limit),
        ).fetchall()
        local = [dict(r) for r in rows]
        remote = []
        if self.client and query:
            try:
                remote = self._geniffy_search(customer_id, query, limit)
            except Exception as exc:
                log.warning("Geniffy search failed: %s", exc)
        return {"backend": self.backend, "local": local, "remote": remote}


store = MemoryStore()
