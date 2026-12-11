# ruff: noqa: E501
"""mail_triage.db: sorted mail headers (no bodies), per-folder cursors, hashed known senders, my message ids."""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS mails (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    folder TEXT NOT NULL, validity INTEGER NOT NULL, uid INTEGER NOT NULL,
    sender TEXT NOT NULL DEFAULT '', name TEXT NOT NULL DEFAULT '', subject TEXT NOT NULL DEFAULT '',
    date TEXT NOT NULL DEFAULT '', category TEXT NOT NULL, reason TEXT NOT NULL DEFAULT '',
    unread INTEGER NOT NULL DEFAULT 1, message_id TEXT NOT NULL DEFAULT '',
    unsub TEXT NOT NULL DEFAULT '', unsub_post TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL DEFAULT '', state TEXT NOT NULL DEFAULT '',
    UNIQUE (folder, validity, uid)
);
CREATE INDEX IF NOT EXISTS mails_cat ON mails (category, state);
CREATE TABLE IF NOT EXISTS cursors (folder TEXT PRIMARY KEY, validity INTEGER NOT NULL, high INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS known (hash TEXT PRIMARY KEY, source TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS my_ids (message_id TEXT PRIMARY KEY);
"""
OPEN = ""
"""State of a mail still shown in its section; others: done, replied, archived."""
STATES = (OPEN, "done", "replied", "archived")


class TriageStore:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.lock = threading.Lock()
        with self.lock:
            self.db.executescript(SCHEMA)

    def close(self) -> None:
        with self.lock:
            self.db.close()

    # -- cursors -------------------------------------------------------------------------------
    def cursor(self, folder: str) -> tuple[int, int] | None:
        with self.lock:
            r = self.db.execute("SELECT validity, high FROM cursors WHERE folder = ?", (folder,)).fetchone()
        return (int(r[0]), int(r[1])) if r else None

    def set_cursor(self, folder: str, validity: int, high: int) -> None:
        with self.lock, self.db:
            self.db.execute(
                "INSERT INTO cursors VALUES (?, ?, ?) ON CONFLICT (folder) DO UPDATE SET validity = ?, high = ?",
                (folder, validity, high, validity, high),
            )

    # -- known senders -------------------------------------------------------------------------
    def add_known(self, hashes: list[str], source: str) -> int:
        with self.lock, self.db:
            before = self.db.total_changes
            self.db.executemany("INSERT OR IGNORE INTO known VALUES (?, ?)", [(h, source) for h in hashes])
            return self.db.total_changes - before

    def replace_known(self, hashes: list[str], source: str) -> int:
        """Makes `source` exactly `hashes` (a contact removed on the phone stops being known)."""
        with self.lock, self.db:
            self.db.execute("DELETE FROM known WHERE source = ?", (source,))
            self.db.executemany("INSERT OR IGNORE INTO known VALUES (?, ?)", [(h, source) for h in hashes])
        return len(hashes)

    def is_known(self, h: str) -> bool:
        with self.lock:
            return self.db.execute("SELECT 1 FROM known WHERE hash = ?", (h,)).fetchone() is not None

    def add_my_ids(self, ids: list[str]) -> None:
        with self.lock, self.db:
            self.db.executemany("INSERT OR IGNORE INTO my_ids VALUES (?)", [(i,) for i in ids if i])

    def is_my_id(self, message_id: str) -> bool:
        with self.lock:
            return (
                self.db.execute("SELECT 1 FROM my_ids WHERE message_id = ?", (message_id,)).fetchone()
                is not None
            )

    # -- mails ---------------------------------------------------------------------------------
    def add(self, row: dict[str, Any]) -> int:
        """The new entry's id; 0 when it was there already."""
        cols = list(row)
        with self.lock, self.db:
            cur = self.db.execute(
                f"INSERT OR IGNORE INTO mails ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                [row[c] for c in cols],
            )
            return int(cur.lastrowid or 0) if cur.rowcount > 0 else 0

    def open_by_message_id(self, message_id: str) -> dict[str, Any] | None:
        """The entry still shown in its section for this Message-ID (looked up before a relocate)."""
        if not message_id:
            return None
        with self.lock:
            r = self.db.execute(
                "SELECT * FROM mails WHERE message_id = ? AND state = '' LIMIT 1", (message_id,)
            ).fetchone()
        return dict(r) if r else None

    def by_category(self, category: str, limit: int = 2000) -> list[dict[str, Any]]:
        """Entries of a category in every state (also archived / done), newest first."""
        with self.lock:
            rows = self.db.execute(
                "SELECT * FROM mails WHERE category = ? ORDER BY date DESC, id DESC LIMIT ?",
                (category, limit),
            )
            return [dict(r) for r in rows]

    def get(self, mail_id: int) -> dict[str, Any] | None:
        with self.lock:
            r = self.db.execute("SELECT * FROM mails WHERE id = ?", (mail_id,)).fetchone()
        return dict(r) if r else None

    def list(self, category: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
        q, args = "SELECT * FROM mails WHERE state = ''", []
        if category:
            q += " AND category = ?"
            args.append(category)
        q += " ORDER BY date DESC, id DESC LIMIT ?"
        args.append(limit)
        with self.lock:
            return [dict(r) for r in self.db.execute(q, args)]

    def counts(self) -> dict[str, int]:
        with self.lock:
            rows = self.db.execute("SELECT category, COUNT(*) FROM mails WHERE state = '' GROUP BY category")
            return {str(c): int(n) for c, n in rows}

    def update(self, mail_id: int, **fields: Any) -> None:
        if not fields:
            return
        sets = ", ".join(f"{k} = ?" for k in fields)
        with self.lock, self.db:
            self.db.execute(f"UPDATE mails SET {sets} WHERE id = ?", [*fields.values(), mail_id])

    def relocate(self, message_id: str, folder: str, validity: int, uid: int) -> bool:
        """A sorted mail moved to another folder (same Message-ID): point the entry at its new place."""
        if not message_id:
            return False
        with self.lock, self.db:
            cur = self.db.execute(
                "UPDATE OR IGNORE mails SET folder = ?, validity = ?, uid = ? WHERE message_id = ? AND state = ''",
                (folder, validity, uid, message_id),
            )
            return cur.rowcount > 0

    def uids(self, folder: str, validity: int) -> list[int]:
        with self.lock:
            rows = self.db.execute(
                "SELECT uid FROM mails WHERE folder = ? AND validity = ?", (folder, validity)
            )
            return [int(r[0]) for r in rows]

    def drop(self, folder: str, validity: int, uids: list[int]) -> int:
        """Entries whose mail left the folder (moved, deleted)."""
        with self.lock, self.db:
            before = self.db.total_changes
            self.db.executemany(
                "DELETE FROM mails WHERE folder = ? AND validity = ? AND uid = ?",
                [(folder, validity, u) for u in uids],
            )
            return self.db.total_changes - before

    def prune(self, before_iso: str) -> int:
        with self.lock, self.db:
            return self.db.execute("DELETE FROM mails WHERE date != '' AND date < ?", (before_iso,)).rowcount
