"""Dashboard sessions for paired app devices: one-time login nonces -> session cookies bound to a device.

The companion app never sees the dashboard master token. It asks ``POST /api/v1/dashboard-session``
(bearer) for a nonce, opens ``/app-login?t=<nonce>`` in its WebView and gets a random session cookie.
Nonces live in memory; sessions too, unless ``persist_to(path)`` attaches a SQLite table (``data/app.db``)
so a server restart doesn't sign the WebView out. Sessions die as soon as their device is revoked. Only
SHA-256 hashes of nonces and session tokens are kept.
"""

from __future__ import annotations

import hashlib
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from personal_claude_assistant.util.db import LockedConnection
from personal_claude_assistant.util.db import connect as locked_connect

NONCE_TTL = 60.0
SESSION_TTL = 7 * 86400.0
MAX_SESSIONS = 50
MAX_NONCES = 50

SCHEMA = """
CREATE TABLE IF NOT EXISTS dashboard_sessions (
    token_hash TEXT PRIMARY KEY,
    device_id INTEGER NOT NULL,
    expires REAL NOT NULL
);
"""


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


@dataclass
class WebSessions:
    clock: Callable[[], float] = time.time
    is_active: Callable[[int], bool] = lambda device_id: False
    """Whether the device is still paired (set to ``DeviceStore.is_active`` when the app API is on)."""
    nonces: dict[str, tuple[int, float]] = field(default_factory=dict)
    sessions: dict[str, tuple[int, float]] = field(default_factory=dict)
    _db: LockedConnection | None = field(default=None, repr=False)

    def persist_to(self, path: Path) -> None:
        """Keep sessions in SQLite at `path` (write-through) and load the unexpired ones stored there."""
        path.parent.mkdir(parents=True, exist_ok=True)
        db = locked_connect(path)
        db.execute("PRAGMA journal_mode=WAL")
        db.executescript(SCHEMA)
        db.execute("DELETE FROM dashboard_sessions WHERE expires < ?", (self.clock(),))
        db.commit()
        for h, dev, exp in db.execute("SELECT token_hash, device_id, expires FROM dashboard_sessions"):
            self.sessions[h] = (dev, exp)
        self._db = db

    def _drop(self, h: str) -> None:
        self.sessions.pop(h, None)
        if self._db is not None:
            self._db.execute("DELETE FROM dashboard_sessions WHERE token_hash = ?", (h,))
            self._db.commit()

    def close(self) -> None:
        if self._db is not None:
            self._db.close()
            self._db = None

    def _prune(self, table: dict[str, tuple[int, float]], cap: int) -> None:
        now = self.clock()
        drop = self._drop if table is self.sessions else table.pop
        for k in [k for k, (_, exp) in table.items() if exp < now]:
            drop(k)
        while len(table) >= cap:  # drop the ones expiring first
            drop(min(table, key=lambda k: table[k][1]))

    def issue_nonce(self, device_id: int) -> str:
        """A one-time login nonce for `device_id`, valid for NONCE_TTL seconds."""
        self._prune(self.nonces, MAX_NONCES)
        nonce = secrets.token_urlsafe(32)
        self.nonces[_hash(nonce)] = (device_id, self.clock() + NONCE_TTL)
        return nonce

    def redeem(self, nonce: str) -> str | None:
        """Consume `nonce` (valid, unexpired, device still paired) and return a new session token."""
        if not nonce:
            return None
        entry = self.nonces.pop(_hash(nonce), None)
        if entry is None:
            return None
        device_id, exp = entry
        if exp < self.clock() or not self.is_active(device_id):
            return None
        self._prune(self.sessions, MAX_SESSIONS)
        token = secrets.token_urlsafe(32)
        h, exp = _hash(token), self.clock() + SESSION_TTL
        self.sessions[h] = (device_id, exp)
        if self._db is not None:
            self._db.execute("INSERT OR REPLACE INTO dashboard_sessions VALUES (?,?,?)", (h, device_id, exp))
            self._db.commit()
        return token

    def check(self, token: str) -> bool:
        """True for a live session whose device is still paired (revoked devices lose theirs at once)."""
        if not token:
            return False
        h = _hash(token)
        entry = self.sessions.get(h)
        if entry is None:
            return False
        device_id, exp = entry
        if exp < self.clock() or not self.is_active(device_id):
            self._drop(h)
            return False
        return True
