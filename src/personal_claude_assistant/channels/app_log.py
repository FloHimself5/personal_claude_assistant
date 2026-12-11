"""SQLite log behind the companion-app channel: messages (history), recent events (SSE resume), files."""

from __future__ import annotations

import json
import secrets
import sqlite3
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from personal_claude_assistant.util.db import connect as locked_connect

SCHEMA = """
CREATE TABLE IF NOT EXISTS app_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id TEXT NOT NULL,
    role TEXT NOT NULL,
    text TEXT NOT NULL,
    body TEXT NOT NULL DEFAULT '{}',
    client_msg_id TEXT,
    created REAL NOT NULL,
    edited REAL,
    deleted INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS app_messages_chat ON app_messages (chat_id, id);
CREATE TABLE IF NOT EXISTS app_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id TEXT NOT NULL,
    type TEXT NOT NULL,
    data TEXT NOT NULL,
    ts REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS app_events_chat ON app_events (chat_id, id);
CREATE TABLE IF NOT EXISTS app_feedback (
    message_id INTEGER PRIMARY KEY,
    rating INTEGER NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS app_files (
    id TEXT PRIMARY KEY,
    path TEXT NOT NULL,
    name TEXT NOT NULL,
    size INTEGER NOT NULL,
    created REAL NOT NULL
);
"""


class AppLog:
    def __init__(self, path: Path, keep_events: int = 200, clock: Callable[[], float] = time.time) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = locked_connect(path)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.executescript(SCHEMA)
        self._db.commit()
        self.keep_events = keep_events
        self.clock = clock

    # ---- messages ---------------------------------------------------------------------------

    def add_message(
        self, chat_id: str, role: str, text: str, body: dict[str, Any], client_msg_id: str | None = None
    ) -> int:
        cur = self._db.execute(
            "INSERT INTO app_messages (chat_id, role, text, body, client_msg_id, created) "
            "VALUES (?,?,?,?,?,?)",
            (chat_id, role, text, json.dumps(body), client_msg_id, self.clock()),
        )
        self._db.commit()
        return int(cur.lastrowid or 0)

    def connection(self) -> sqlite3.Connection:
        """The shared `app.db` connection (small side tables, e.g. the inbox snooze state)."""
        return self._db

    def message(self, chat_id: str, message_id: int | str) -> dict[str, Any] | None:
        try:
            mid = int(message_id)
        except (TypeError, ValueError):
            return None
        row = self._db.execute(
            "SELECT * FROM app_messages WHERE id = ? AND chat_id = ? AND deleted = 0", (mid, chat_id)
        ).fetchone()
        return _row(row) if row else None

    def by_client_id(self, chat_id: str, client_msg_id: str) -> dict[str, Any] | None:
        row = self._db.execute(
            "SELECT * FROM app_messages WHERE chat_id = ? AND client_msg_id = ?", (chat_id, client_msg_id)
        ).fetchone()
        return _row(row) if row else None

    def update_message(
        self, chat_id: str, message_id: int, text: str | None = None, body: dict[str, Any] | None = None
    ) -> None:
        msg = self.message(chat_id, message_id)
        if msg is None:
            return
        self._db.execute(
            "UPDATE app_messages SET text = ?, body = ?, edited = ? WHERE id = ?",
            (
                msg["text"] if text is None else text,
                json.dumps(msg["body"] if body is None else body),
                self.clock(),
                message_id,
            ),
        )
        self._db.commit()

    def delete_message(self, chat_id: str, message_id: int) -> bool:
        cur = self._db.execute(
            "UPDATE app_messages SET deleted = 1 WHERE id = ? AND chat_id = ? AND deleted = 0",
            (message_id, chat_id),
        )
        self._db.commit()
        return cur.rowcount == 1

    def history(self, chat_id: str, before: int | None = None, limit: int = 50) -> list[dict[str, Any]]:
        """Newest `limit` messages (older than `before`), returned oldest first."""
        rows = self._db.execute(
            "SELECT * FROM app_messages WHERE chat_id = ? AND deleted = 0 AND id < ? "
            "ORDER BY id DESC LIMIT ?",
            (chat_id, before if before is not None else 2**62, limit),
        ).fetchall()
        return [_row(r) for r in reversed(rows)]

    def turns_since(self, since: float) -> list[dict[str, Any]]:
        """User and assistant messages created since `since`, oldest first (for the nightly self-check)."""
        rows = self._db.execute(
            "SELECT id, chat_id, role, text, created FROM app_messages "
            "WHERE created >= ? AND deleted = 0 AND role IN ('user', 'assistant') ORDER BY id",
            (since,),
        ).fetchall()
        return [dict(r) for r in rows]

    # ---- feedback (thumbs on replies) -------------------------------------------------------

    def set_feedback(self, chat_id: str, message_id: int | str, rating: int, note: str = "") -> bool:
        """Thumbs on an assistant reply (+1 / -1; 0 clears it). False when there is no such reply."""
        m = self.message(chat_id, message_id)
        if m is None or m["role"] != "assistant":
            return False
        if rating == 0:
            self._db.execute("DELETE FROM app_feedback WHERE message_id = ?", (m["id"],))
        else:
            self._db.execute(
                "INSERT OR REPLACE INTO app_feedback (message_id, rating, note, created) VALUES (?,?,?,?)",
                (m["id"], rating, note, self.clock()),
            )
        self._db.commit()
        return True

    def rating(self, message_id: int | str) -> int:
        row = self._db.execute(
            "SELECT rating FROM app_feedback WHERE message_id = ?", (int(message_id),)
        ).fetchone()
        return int(row[0]) if row else 0

    def feedback_since(self, since: float, rating: int = -1) -> list[dict[str, Any]]:
        """Rated turns since `since`, oldest first: {id, rating, note, reply, request} where `request` is the
        user message right before the reply (None-safe: empty string)."""
        rows = self._db.execute(
            "SELECT f.message_id, f.rating, f.note, m.text, m.chat_id FROM app_feedback f "
            "JOIN app_messages m ON m.id = f.message_id "
            "WHERE f.created >= ? AND f.rating = ? AND m.deleted = 0 "
            "ORDER BY f.message_id",
            (since, rating),
        ).fetchall()
        out = []
        for r in rows:
            prev = self._db.execute(
                "SELECT text FROM app_messages "
                "WHERE chat_id = ? AND id < ? AND role = 'user' AND deleted = 0 "
                "ORDER BY id DESC LIMIT 1",
                (r["chat_id"], r["message_id"]),
            ).fetchone()
            out.append(
                {
                    "id": r["message_id"],
                    "rating": r["rating"],
                    "note": r["note"],
                    "reply": r["text"],
                    "request": prev[0] if prev else "",
                }
            )
        return out

    # ---- events -----------------------------------------------------------------------------

    def add_event(self, chat_id: str, type_: str, data: dict[str, Any]) -> int:
        cur = self._db.execute(
            "INSERT INTO app_events (chat_id, type, data, ts) VALUES (?,?,?,?)",
            (chat_id, type_, json.dumps(data), self.clock()),
        )
        eid = int(cur.lastrowid or 0)
        self._db.execute(
            "DELETE FROM app_events WHERE chat_id = ? AND id <= ?", (chat_id, eid - self.keep_events)
        )
        self._db.commit()
        return eid

    def events_after(self, chat_id: str, after: int) -> list[dict[str, Any]]:
        rows = self._db.execute(
            "SELECT id, type, data, ts FROM app_events WHERE chat_id = ? AND id > ? ORDER BY id",
            (chat_id, after),
        ).fetchall()
        return [
            {"id": r["id"], "type": r["type"], "data": json.loads(r["data"]), "ts": r["ts"]} for r in rows
        ]

    def oldest_event_id(self, chat_id: str) -> int | None:
        row = self._db.execute("SELECT MIN(id) FROM app_events WHERE chat_id = ?", (chat_id,)).fetchone()
        return row[0]

    def last_event_id(self) -> int:
        row = self._db.execute("SELECT MAX(id) FROM app_events").fetchone()
        return int(row[0] or 0)

    # ---- files ------------------------------------------------------------------------------

    def add_file(self, path: Path) -> dict[str, Any]:
        fid = secrets.token_urlsafe(12)
        size = path.stat().st_size if path.exists() else 0
        self._db.execute(
            "INSERT INTO app_files (id, path, name, size, created) VALUES (?,?,?,?,?)",
            (fid, str(path), path.name, size, self.clock()),
        )
        self._db.commit()
        return {"id": fid, "name": path.name, "size": size}

    def file(self, file_id: str) -> dict[str, Any] | None:
        row = self._db.execute("SELECT * FROM app_files WHERE id = ?", (file_id,)).fetchone()
        return dict(row) if row else None

    # ---- kv (signing secret) ----------------------------------------------------------------

    def secret(self) -> bytes:
        self._db.execute("CREATE TABLE IF NOT EXISTS app_kv (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        row = self._db.execute("SELECT value FROM app_kv WHERE key = 'file_secret'").fetchone()
        if row:
            return bytes.fromhex(row[0])
        value = secrets.token_bytes(32)
        self._db.execute("INSERT INTO app_kv (key, value) VALUES ('file_secret', ?)", (value.hex(),))
        self._db.commit()
        return value

    def close(self) -> None:
        self._db.close()


def _row(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    d["body"] = json.loads(d["body"] or "{}")
    return d
