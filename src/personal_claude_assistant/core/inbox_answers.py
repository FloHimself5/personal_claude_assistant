"""What the user answered in the action inbox (`POST /inbox/<id>/answer`): idempotency by `client_id` and the
"answered by you" entries of the autonomy feed. Lives in the app database (one table, per instance)."""

from __future__ import annotations

import sqlite3
import time
from collections.abc import Callable
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS inbox_answers (
    item_id TEXT PRIMARY KEY,
    client_id TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL DEFAULT '',
    answer TEXT NOT NULL DEFAULT '',
    at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS inbox_answers_client ON inbox_answers (client_id);
"""
KEEP_DAYS = 30
COLS = "item_id, client_id, source, title, kind, answer, at"


class InboxAnswers:
    def __init__(self, db: sqlite3.Connection, clock: Callable[[], float] = time.time) -> None:
        self.db = db
        self.clock = clock
        db.executescript(SCHEMA)

    def get(self, item_id: str) -> dict[str, Any] | None:
        row = self.db.execute(f"SELECT {COLS} FROM inbox_answers WHERE item_id = ?", (item_id,)).fetchone()
        return self._row(row) if row else None

    def by_client(self, client_id: str) -> dict[str, Any] | None:
        if not client_id:
            return None
        row = self.db.execute(
            f"SELECT {COLS} FROM inbox_answers WHERE client_id = ? ORDER BY at DESC LIMIT 1", (client_id,)
        ).fetchone()
        return self._row(row) if row else None

    def record(
        self, item_id: str, *, client_id: str, source: str, title: str, kind: str, answer: str
    ) -> None:
        self.db.execute(
            "INSERT OR REPLACE INTO inbox_answers VALUES (?, ?, ?, ?, ?, ?, ?)",
            (item_id, client_id, source, title[:160], kind, answer[:200], self.clock()),
        )
        self.db.execute("DELETE FROM inbox_answers WHERE at < ?", (self.clock() - KEEP_DAYS * 86400,))
        self.db.commit()

    def recent(self, limit: int = 20) -> list[dict[str, Any]]:
        rows = self.db.execute(f"SELECT {COLS} FROM inbox_answers ORDER BY at DESC LIMIT ?", (limit,))
        return [self._row(r) for r in rows.fetchall()]

    def feed(self, limit: int = 20) -> list[dict[str, Any]]:
        """Entries in the shape of an autonomy feed item, marked `answered_by: "you"`."""
        return [
            {
                "id": f"inbox:{r['item_id']}",
                "kind": "inbox",
                "kind_title": r["source"],
                "title": r["title"],
                "level": "",
                "state": "answered",
                "created": r["at"],
                "expires": None,
                "can_undo": False,
                "can_decide": False,
                "source": "inbox",
                "answered_by": "you",
                "answer": r["answer"],
                "inbox_id": r["item_id"],
            }
            for r in self.recent(limit)
        ]

    @staticmethod
    def _row(r: Any) -> dict[str, Any]:
        return dict(zip(COLS.replace(" ", "").split(","), tuple(r), strict=True))


def answers_for(channel: Any) -> InboxAnswers | None:
    """The store on the app channel's database; None without an app log."""
    log = getattr(channel, "log", None)
    return InboxAnswers(log.connection()) if log is not None else None
