"""Client-id dedupe for writes the phone may replay from its offline queue.

Ask `get` before the write and call `record` once it is saved: a write that failed is then not taken for
done when the phone tries again. Ids are kept for `TTL_S` in memory and, when a sqlite connection is given,
in a small `client_ids` table, so they survive a restart."""

import json
import sqlite3
import threading
import time
from collections.abc import Callable
from typing import Any

TTL_S = 60 * 24 * 3600
"""A phone can be off for weeks; what it queued before must not be added twice after that."""
MAX_ID_LEN = 100


class ClientIds:
    def __init__(
        self, db: sqlite3.Connection | None = None, clock: Callable[[], float] = time.time, ttl: float = TTL_S
    ) -> None:
        self._db, self._clock, self._ttl = db, clock, ttl
        self._mem: dict[str, tuple[float, Any]] = {}
        self._lock = threading.Lock()
        if db is not None:
            db.execute("CREATE TABLE IF NOT EXISTS client_ids (key TEXT PRIMARY KEY, ts REAL NOT NULL)")
            if "ref" not in {r[1] for r in db.execute("PRAGMA table_info(client_ids)")}:
                db.execute("ALTER TABLE client_ids ADD COLUMN ref TEXT")
            db.commit()

    @staticmethod
    def _key(scope: str, client_id: object) -> str | None:
        if not isinstance(client_id, str) or not client_id.strip():
            return None
        return f"{scope}:{client_id[:MAX_ID_LEN]}"

    def get(self, scope: str, client_id: object) -> dict[str, Any] | None:
        """What `record` stored for `scope:client_id` (`{}` when only the id is known); None = never saved,
        too long ago, or no id."""
        key, now = self._key(scope, client_id), self._clock()
        if key is None:
            return None
        with self._lock:
            hit = self._mem.get(key)
            if hit is None and self._db is not None:
                q = "SELECT ts, ref FROM client_ids WHERE key = ?"
                row = self._db.execute(q, (key,)).fetchone()
                hit = (row[0], json.loads(row[1]) if row[1] else {}) if row else None
            return hit[1] if hit is not None and now - hit[0] < self._ttl else None

    def record(self, scope: str, client_id: object, ref: dict[str, Any] | None = None) -> None:
        """The write of `scope:client_id` is saved; `ref`: what a replay needs to give the same answer."""
        key, now = self._key(scope, client_id), self._clock()
        if key is None:
            return
        with self._lock:
            self._mem = {k: v for k, v in self._mem.items() if now - v[0] < self._ttl}
            self._mem[key] = (now, ref or {})
            if self._db is not None:
                self._db.execute("DELETE FROM client_ids WHERE ts < ?", (now - self._ttl,))
                self._db.execute(
                    "INSERT OR REPLACE INTO client_ids (key, ts, ref) VALUES (?, ?, ?)",
                    (key, now, json.dumps(ref) if ref else None),
                )
                self._db.commit()

    def first_time(self, scope: str, client_id: object) -> bool:
        """Record `scope:client_id`; False when it was already known. No id -> always True. Only for a write
        that is safe to repeat: the id counts as done although the write is still to come."""
        if self.get(scope, client_id) is not None:
            return False
        self.record(scope, client_id)
        return True
