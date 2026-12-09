"""SQLite-backed chat session store (SDK session id, usage, turns)."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path


@dataclass
class SessionInfo:
    session_key: str
    sdk_session_id: str | None
    cost_usd: float
    turns: int
    created_at: str
    updated_at: str


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class SessionStore:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute(
            """CREATE TABLE IF NOT EXISTS sessions (
                session_key TEXT PRIMARY KEY,
                sdk_session_id TEXT,
                cost_usd REAL NOT NULL DEFAULT 0,
                turns INTEGER NOT NULL DEFAULT 0,
                created_at TEXT,
                updated_at TEXT
            )"""
        )
        self._db.commit()

    def get(self, key: str) -> SessionInfo | None:
        row = self._db.execute(
            "SELECT session_key, sdk_session_id, cost_usd, turns, created_at, updated_at "
            "FROM sessions WHERE session_key = ?",
            (key,),
        ).fetchone()
        return SessionInfo(*row) if row else None

    def record_turn(self, key: str, sdk_session_id: str | None, cost_usd: float | None) -> None:
        now = _now()
        self._db.execute(
            """INSERT INTO sessions (session_key, sdk_session_id, cost_usd, turns, created_at, updated_at)
            VALUES (?, ?, ?, 1, ?, ?)
            ON CONFLICT(session_key) DO UPDATE SET
                sdk_session_id = excluded.sdk_session_id,
                cost_usd = cost_usd + excluded.cost_usd,
                turns = turns + 1,
                updated_at = excluded.updated_at""",
            (key, sdk_session_id, cost_usd or 0.0, now, now),
        )
        self._db.commit()

    def reset(self, key: str) -> None:
        self._db.execute("DELETE FROM sessions WHERE session_key = ?", (key,))
        self._db.commit()

    def close(self) -> None:
        self._db.close()
