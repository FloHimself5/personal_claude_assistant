"""Web Push subscriptions in SQLite."""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class PushStore:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._lock = threading.Lock()  # sends run in worker threads
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute(
            """CREATE TABLE IF NOT EXISTS push_subscriptions (
                endpoint TEXT PRIMARY KEY,
                keys TEXT NOT NULL,
                label TEXT NOT NULL DEFAULT '',
                created TEXT NOT NULL,
                last_ok TEXT,
                failures INTEGER NOT NULL DEFAULT 0
            )"""
        )
        self._db.commit()

    def add(self, endpoint: str, keys: dict[str, str], label: str = "") -> None:
        with self._lock:
            self._db.execute(
                "INSERT INTO push_subscriptions (endpoint, keys, label, created) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(endpoint) DO UPDATE SET keys=excluded.keys, label=excluded.label, failures=0",
                (endpoint, json.dumps(keys), label, _now()),
            )
            self._db.commit()

    def remove(self, endpoint: str) -> bool:
        with self._lock:
            cur = self._db.execute("DELETE FROM push_subscriptions WHERE endpoint=?", (endpoint,))
            self._db.commit()
            return cur.rowcount > 0

    def list(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._db.execute(
                "SELECT endpoint, keys, label, created, last_ok, failures FROM push_subscriptions "
                "ORDER BY created"
            ).fetchall()
        return [
            {
                "endpoint": r[0],
                "keys": json.loads(r[1]),
                "label": r[2],
                "created": r[3],
                "last_ok": r[4],
                "failures": r[5],
            }
            for r in rows
        ]

    def mark_ok(self, endpoint: str) -> None:
        with self._lock:
            self._db.execute(
                "UPDATE push_subscriptions SET last_ok=?, failures=0 WHERE endpoint=?", (_now(), endpoint)
            )
            self._db.commit()

    def mark_failed(self, endpoint: str) -> None:
        with self._lock:
            self._db.execute(
                "UPDATE push_subscriptions SET failures=failures+1 WHERE endpoint=?", (endpoint,)
            )
            self._db.commit()

    def close(self) -> None:
        self._db.close()
