# ruff: noqa: E501
"""mail_auto.db: parcels on their way (A13), your folder moves (A16) and what was proposed already.

No mail text is stored: a parcel row is a key (hash), the shop name and a date; a move row is the sender
address (needed for the rule) and the folder name."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..util.db import connect


class AutoStore:
    def __init__(self, path: Path | str = ":memory:") -> None:
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = connect(str(path))
        self.db.executescript(
            """CREATE TABLE IF NOT EXISTS deliveries (
                key TEXT PRIMARY KEY, shop TEXT NOT NULL, expected TEXT NOT NULL DEFAULT '',
                created TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'open');
            CREATE TABLE IF NOT EXISTS moves (
                mail_id INTEGER NOT NULL, sender TEXT NOT NULL, folder TEXT NOT NULL,
                PRIMARY KEY (mail_id, folder));
            CREATE TABLE IF NOT EXISTS marks (key TEXT PRIMARY KEY);"""
        )
        self.db.commit()

    def close(self) -> None:
        self.db.close()

    # -- deliveries ------------------------------------------------------------------------------
    def delivery(self, key: str) -> dict[str, Any] | None:
        r = self.db.execute(
            "SELECT key, shop, expected, created, state FROM deliveries WHERE key = ?", (key,)
        ).fetchone()
        return dict(zip(("key", "shop", "expected", "created", "state"), r, strict=True)) if r else None

    def put_delivery(self, key: str, shop: str, expected: str, created: str) -> None:
        self.db.execute(
            "INSERT INTO deliveries (key, shop, expected, created) VALUES (?,?,?,?) ON CONFLICT (key) DO UPDATE"
            " SET shop = excluded.shop, expected = excluded.expected, state = 'open'",
            (key, shop, expected, created),
        )
        self.db.commit()

    def set_delivery(self, key: str, **fields: Any) -> bool:
        if not fields:
            return False
        sets = ", ".join(f"{k} = ?" for k in fields)
        cur = self.db.execute(f"UPDATE deliveries SET {sets} WHERE key = ?", (*fields.values(), key))
        self.db.commit()
        return cur.rowcount > 0

    def drop_delivery(self, key: str) -> bool:
        cur = self.db.execute("DELETE FROM deliveries WHERE key = ?", (key,))
        self.db.commit()
        return cur.rowcount > 0

    def open_deliveries(self) -> list[dict[str, Any]]:
        rows = self.db.execute(
            "SELECT key, shop, expected, created FROM deliveries WHERE state = 'open' ORDER BY expected, created"
        )
        return [dict(zip(("key", "shop", "expected", "created"), r, strict=True)) for r in rows]

    def expire(self, today: str, stale_before: str) -> int:
        """Parcels past their day (expected < today) or without a day and older than `stale_before`."""
        cur = self.db.execute(
            "DELETE FROM deliveries WHERE (expected != '' AND expected < ?) OR (expected = '' AND created < ?)"
            " OR state != 'open'",
            (today, stale_before),
        )
        self.db.commit()
        return cur.rowcount

    # -- moves -----------------------------------------------------------------------------------
    def add_move(self, mail_id: int, sender: str, folder: str) -> int:
        """Records one move; returns how many mails from `sender` went to `folder`."""
        self.db.execute("INSERT OR IGNORE INTO moves VALUES (?,?,?)", (mail_id, sender.lower(), folder))
        self.db.commit()
        r = self.db.execute(
            "SELECT COUNT(*) FROM moves WHERE sender = ? AND folder = ?", (sender.lower(), folder)
        ).fetchone()
        return int(r[0])

    # -- marks (proposed once) -------------------------------------------------------------------
    def mark(self, key: str) -> bool:
        """True the first time `key` is marked."""
        cur = self.db.execute("INSERT OR IGNORE INTO marks VALUES (?)", (key,))
        self.db.commit()
        return cur.rowcount > 0

    def unmark(self, key: str) -> None:
        self.db.execute("DELETE FROM marks WHERE key = ?", (key,))
        self.db.commit()
