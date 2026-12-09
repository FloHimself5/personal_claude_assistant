"""SQLite-backed chat session store (SDK session id, usage, turns, frozen prompt, per-chat prefs)."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

_NEW_COLUMNS = {
    "system_prompt": "TEXT",
    "input_tokens": "INTEGER NOT NULL DEFAULT 0",
    "cache_read_tokens": "INTEGER NOT NULL DEFAULT 0",
    "output_tokens": "INTEGER NOT NULL DEFAULT 0",
    "last_input_tokens": "INTEGER NOT NULL DEFAULT 0",
}


@dataclass
class SessionInfo:
    session_key: str
    sdk_session_id: str | None
    cost_usd: float
    turns: int
    created_at: str
    updated_at: str
    system_prompt: str | None = None
    input_tokens: int = 0
    cache_read_tokens: int = 0
    output_tokens: int = 0
    last_input_tokens: int = 0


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
        have = {r[1] for r in self._db.execute("PRAGMA table_info(sessions)")}
        for col, decl in _NEW_COLUMNS.items():
            if col not in have:
                self._db.execute(f"ALTER TABLE sessions ADD COLUMN {col} {decl}")
        self._db.execute("CREATE TABLE IF NOT EXISTS chat_prefs (session_key TEXT PRIMARY KEY, model TEXT)")
        self._db.commit()

    def get(self, key: str) -> SessionInfo | None:
        row = self._db.execute(
            "SELECT session_key, sdk_session_id, cost_usd, turns, created_at, updated_at, system_prompt, "
            "COALESCE(input_tokens, 0), COALESCE(cache_read_tokens, 0), COALESCE(output_tokens, 0), "
            "COALESCE(last_input_tokens, 0) FROM sessions WHERE session_key = ?",
            (key,),
        ).fetchone()
        return SessionInfo(*row) if row else None

    def list_sessions(self) -> list[SessionInfo]:
        keys = [r[0] for r in self._db.execute("SELECT session_key FROM sessions ORDER BY updated_at DESC")]
        return [i for k in keys if (i := self.get(k))]

    def record_turn(
        self,
        key: str,
        sdk_session_id: str | None,
        cost_usd: float | None,
        usage: dict | None = None,
        system_prompt: str | None = None,
    ) -> None:
        now = _now()
        u = usage or {}
        out = int(u.get("output_tokens") or 0)
        read = int(u.get("cache_read_input_tokens") or 0)
        total_in = int(u.get("input_tokens") or 0) + int(u.get("cache_creation_input_tokens") or 0) + read
        self._db.execute(
            """INSERT INTO sessions (session_key, sdk_session_id, cost_usd, turns, created_at, updated_at,
                system_prompt, input_tokens, cache_read_tokens, output_tokens, last_input_tokens)
            VALUES (?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(session_key) DO UPDATE SET
                sdk_session_id = excluded.sdk_session_id,
                cost_usd = cost_usd + excluded.cost_usd,
                turns = turns + 1,
                updated_at = excluded.updated_at,
                system_prompt = COALESCE(system_prompt, excluded.system_prompt),
                input_tokens = COALESCE(input_tokens, 0) + excluded.input_tokens,
                cache_read_tokens = COALESCE(cache_read_tokens, 0) + excluded.cache_read_tokens,
                output_tokens = COALESCE(output_tokens, 0) + excluded.output_tokens,
                last_input_tokens = excluded.last_input_tokens""",
            (key, sdk_session_id, cost_usd or 0.0, now, now, system_prompt, total_in, read, out, total_in),
        )
        self._db.commit()

    def get_model(self, key: str) -> str | None:
        row = self._db.execute("SELECT model FROM chat_prefs WHERE session_key = ?", (key,)).fetchone()
        return row[0] if row else None

    def set_model(self, key: str, model: str | None) -> None:
        if model is None:
            self._db.execute("DELETE FROM chat_prefs WHERE session_key = ?", (key,))
        else:
            self._db.execute(
                "INSERT INTO chat_prefs (session_key, model) VALUES (?, ?) "
                "ON CONFLICT(session_key) DO UPDATE SET model = excluded.model",
                (key, model),
            )
        self._db.commit()

    def reset(self, key: str) -> None:
        self._db.execute("DELETE FROM sessions WHERE session_key = ?", (key,))
        self._db.commit()

    def close(self) -> None:
        self._db.close()
