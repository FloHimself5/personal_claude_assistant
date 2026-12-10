"""SQLite storage for chat-defined routines and the last slot each routine ran (dedupe)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from personal_claude_assistant.util.db import connect as locked_connect


@dataclass
class Routine:
    id: int
    name: str
    schedule: str
    instruction: str
    channel_name: str | None
    created_at: str
    """Naive local time; slots before it never run."""


_COLS = "id, name, schedule, instruction, channel_name, created_at"


class RoutineStore:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = locked_connect(path)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute(
            """CREATE TABLE IF NOT EXISTS routines (
                id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, schedule TEXT NOT NULL,
                instruction TEXT NOT NULL, channel_name TEXT, created_at TEXT NOT NULL
            )"""
        )
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS routine_runs (key TEXT PRIMARY KEY, last_slot TEXT NOT NULL)"
        )
        self._db.commit()

    def add(
        self,
        name: str,
        schedule: str,
        instruction: str,
        channel_name: str | None = None,
        now: datetime | None = None,
    ) -> Routine:
        created = (now or datetime.now()).isoformat(timespec="seconds")
        cur = self._db.execute(
            "INSERT INTO routines (name, schedule, instruction, channel_name, created_at) VALUES (?,?,?,?,?)",
            (name, schedule, instruction, channel_name, created),
        )
        self._db.commit()
        r = self.get(cur.lastrowid or 0)
        assert r
        return r

    def get(self, routine_id: int) -> Routine | None:
        row = self._db.execute(f"SELECT {_COLS} FROM routines WHERE id=?", (routine_id,)).fetchone()
        return Routine(*row) if row else None

    def list(self) -> list[Routine]:
        return [Routine(*r) for r in self._db.execute(f"SELECT {_COLS} FROM routines ORDER BY id")]

    def remove(self, routine_id: int) -> bool:
        cur = self._db.execute("DELETE FROM routines WHERE id=?", (routine_id,))
        self._db.execute("DELETE FROM routine_runs WHERE key=?", (f"chat:{routine_id}",))
        self._db.commit()
        return cur.rowcount > 0

    def last_slot(self, key: str) -> datetime | None:
        row = self._db.execute("SELECT last_slot FROM routine_runs WHERE key=?", (key,)).fetchone()
        return datetime.fromisoformat(row[0]) if row else None

    def set_last_slot(self, key: str, slot: datetime) -> None:
        self._db.execute(
            "INSERT OR REPLACE INTO routine_runs (key, last_slot) VALUES (?,?)",
            (key, slot.isoformat(timespec="seconds")),
        )
        self._db.commit()

    def close(self) -> None:
        self._db.close()
