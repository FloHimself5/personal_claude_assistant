"""Client-id dedupe for writes the phone may replay from its offline queue.

`first_time(key)` is True once per key within the TTL (24 h); later calls return False. Keys live in
memory and, when a sqlite connection is given, in a small `client_ids` table so a restart between a
half-failed flush and its retry does not double-add."""

import sqlite3
import threading
import time
from collections.abc import Callable

TTL_S = 24 * 3600
MAX_ID_LEN = 100


class ClientIds:
    def __init__(
        self, db: sqlite3.Connection | None = None, clock: Callable[[], float] = time.time, ttl: float = TTL_S
    ) -> None:
        self._db, self._clock, self._ttl = db, clock, ttl
        self._mem: dict[str, float] = {}
        self._lock = threading.Lock()
        if db is not None:
            db.execute("CREATE TABLE IF NOT EXISTS client_ids (key TEXT PRIMARY KEY, ts REAL NOT NULL)")
            db.commit()

    def first_time(self, scope: str, client_id: object) -> bool:
        """Record `scope:client_id`; False when it was already seen within the TTL. No id -> always True."""
        if not isinstance(client_id, str) or not client_id.strip():
            return True
        key, now = f"{scope}:{client_id[:MAX_ID_LEN]}", self._clock()
        with self._lock:
            self._mem = {k: t for k, t in self._mem.items() if now - t < self._ttl}
            if key in self._mem:
                return False
            if self._db is not None:
                self._db.execute("DELETE FROM client_ids WHERE ts < ?", (now - self._ttl,))
                row = self._db.execute("SELECT 1 FROM client_ids WHERE key = ?", (key,)).fetchone()
                if row:
                    self._mem[key] = now
                    self._db.commit()
                    return False
                self._db.execute("INSERT INTO client_ids (key, ts) VALUES (?, ?)", (key, now))
                self._db.commit()
            self._mem[key] = now
            return True

    def forget(self, scope: str, client_id: object) -> None:
        """The write behind `first_time` failed: a retry with the same id is a first time again."""
        if not isinstance(client_id, str):
            return
        key = f"{scope}:{client_id[:MAX_ID_LEN]}"
        with self._lock:
            self._mem.pop(key, None)
            if self._db is not None:
                self._db.execute("DELETE FROM client_ids WHERE key = ?", (key,))
                self._db.commit()
