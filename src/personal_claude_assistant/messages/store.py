"""SQLite store of messages between Jarvis instances (``<root>/shared/messages/messages.db``).

Every member instance opens the same file (WAL, 5 s busy timeout). Times are UTC ISO strings
(``YYYY-MM-DDTHH:MM:SS+00:00``) so they compare as text. The sender's own receipt lines are tracked with
``delivered_noted``/``read_noted``.

``kind`` is ``text`` (a message card), ``todo`` (added to the recipient's todo list, optional ``due``) or
``system`` (a user instance's system notice for the admin instance, see core/notify.py) or ``ask`` (a
question card with fixed answer buttons, e.g. the meal plan's "Pasta on Tuesday?")."""

from __future__ import annotations

import sqlite3
import threading
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

BUSY_TIMEOUT_MS = 5000
MAX_TEXT = 4000

_TABLE, _INDEXES = (
    """
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    from_instance TEXT NOT NULL,
    to_instance TEXT NOT NULL,
    text TEXT NOT NULL,
    created TEXT NOT NULL,
    deliver_at TEXT,
    delivered_at TEXT,
    read_at TEXT,
    reply_to INTEGER,
    delivered_noted INTEGER NOT NULL DEFAULT 0,
    read_noted INTEGER NOT NULL DEFAULT 0,
    kind TEXT NOT NULL DEFAULT 'text',
    due TEXT
);
""",
    """
CREATE INDEX IF NOT EXISTS messages_to ON messages(to_instance, delivered_at);
CREATE INDEX IF NOT EXISTS messages_from ON messages(from_instance, delivered_noted, read_noted);
""",
)
_MIGRATIONS = {"kind": "TEXT NOT NULL DEFAULT 'text'", "due": "TEXT"}
KINDS = ("text", "todo", "system", "ask", "date")


def iso(dt: datetime) -> str:
    return dt.astimezone(UTC).isoformat(timespec="seconds")


def now_iso() -> str:
    return iso(datetime.now(UTC))


@dataclass
class Message:
    id: int
    from_instance: str
    to_instance: str
    text: str
    created: str
    deliver_at: str | None = None
    delivered_at: str | None = None
    read_at: str | None = None
    reply_to: int | None = None
    kind: str = "text"
    due: str | None = None


_COLS = (
    "id, from_instance, to_instance, text, created, deliver_at, delivered_at, read_at, reply_to, kind, due"
)


class MessageStore:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(path, check_same_thread=False, timeout=BUSY_TIMEOUT_MS / 1000)
        self._db.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.executescript(_TABLE)
        self._migrate()
        self._db.executescript(_INDEXES)
        self._db.commit()

    def _migrate(self) -> None:
        """Add columns newer than an existing messages.db (another member may race us: ignore dups)."""
        have = {r[1] for r in self._db.execute("PRAGMA table_info(messages)")}
        for col, decl in _MIGRATIONS.items():
            if col not in have:
                try:
                    self._db.execute(f"ALTER TABLE messages ADD COLUMN {col} {decl}")
                except sqlite3.OperationalError as e:
                    if "duplicate column" not in str(e):
                        raise

    def close(self) -> None:
        self._db.close()

    def _rows(self, sql: str, args: tuple = ()) -> list[Message]:
        with self._lock:
            return [Message(*r) for r in self._db.execute(sql, args).fetchall()]

    def _write(self, sql: str, args: tuple = ()) -> int:
        with self._lock:
            cur = self._db.execute(sql, args)
            self._db.commit()
            return cur.lastrowid if sql.lstrip().upper().startswith("INSERT") else cur.rowcount

    def add(
        self,
        from_instance: str,
        to_instance: str,
        text: str,
        deliver_at: datetime | None = None,
        reply_to: int | None = None,
        kind: str = "text",
        due: str | None = None,
    ) -> Message:
        text = text.strip()
        if not text:
            raise ValueError("empty message")
        if len(text) > MAX_TEXT:
            raise ValueError(f"message too long (max {MAX_TEXT} characters)")
        if kind not in KINDS:
            raise ValueError(f"unknown kind {kind!r}")
        at = iso(deliver_at) if deliver_at is not None else None
        mid = self._write(
            "INSERT INTO messages (from_instance, to_instance, text, created, deliver_at, reply_to, kind, "
            "due) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (from_instance, to_instance, text, now_iso(), at, reply_to, kind, due),
        )
        got = self.get(mid)
        assert got is not None
        return got

    def get(self, mid: int) -> Message | None:
        rows = self._rows(f"SELECT {_COLS} FROM messages WHERE id = ?", (mid,))
        return rows[0] if rows else None

    def due(self, to_instance: str, now: str | None = None) -> list[Message]:
        """Undelivered messages for `to_instance` whose time has come (oldest first)."""
        return self._rows(
            f"SELECT {_COLS} FROM messages WHERE to_instance = ? AND delivered_at IS NULL "
            "AND (deliver_at IS NULL OR deliver_at <= ?) ORDER BY id",
            (to_instance, now or now_iso()),
        )

    def mark_delivered(self, mid: int) -> None:
        self._write(
            "UPDATE messages SET delivered_at = ? WHERE id = ? AND delivered_at IS NULL", (now_iso(), mid)
        )

    def mark_read(self, mid: int) -> bool:
        return bool(
            self._write("UPDATE messages SET read_at = ? WHERE id = ? AND read_at IS NULL", (now_iso(), mid))
        )

    def unread(self, to_instance: str) -> list[Message]:
        """Delivered, not yet read messages for `to_instance`."""
        return self._rows(
            f"SELECT {_COLS} FROM messages WHERE to_instance = ? AND delivered_at IS NOT NULL "
            "AND read_at IS NULL ORDER BY id",
            (to_instance,),
        )

    def latest_received(self, to_instance: str) -> Message | None:
        """The newest delivered message sent to `to_instance` by another instance."""
        rows = self._rows(
            f"SELECT {_COLS} FROM messages WHERE to_instance = ? AND from_instance != ? "
            "AND delivered_at IS NOT NULL AND kind != 'system' ORDER BY id DESC LIMIT 1",
            (to_instance, to_instance),
        )
        return rows[0] if rows else None

    def receipts(self, from_instance: str) -> tuple[list[Message], list[Message]]:
        """(newly delivered, newly read) messages sent by `from_instance` whose receipt line is due."""
        base = f"SELECT {_COLS} FROM messages WHERE from_instance = ? AND "
        args = (from_instance,)
        delivered = self._rows(base + "delivered_at IS NOT NULL AND delivered_noted = 0 ORDER BY id", args)
        read = self._rows(base + "read_at IS NOT NULL AND read_noted = 0 ORDER BY id", args)
        return delivered, read

    def note(self, mid: int, what: str) -> None:
        col = {"delivered": "delivered_noted", "read": "read_noted"}[what]
        self._write(f"UPDATE messages SET {col} = 1 WHERE id = ?", (mid,))

    def recent(self, instance: str, limit: int = 10) -> list[Message]:
        """Latest messages sent or received by `instance` (newest first)."""
        return self._rows(
            f"SELECT {_COLS} FROM messages WHERE from_instance = ? OR to_instance = ? "
            "ORDER BY id DESC LIMIT ?",
            (instance, instance, limit),
        )

    def replies(self, mid: int) -> list[Message]:
        """Messages answering `mid` (oldest first)."""
        return self._rows(f"SELECT {_COLS} FROM messages WHERE reply_to = ? ORDER BY id", (mid,))
