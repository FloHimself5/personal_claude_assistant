"""SQLite store of meal plans (``data/mealplan.db``, per instance): one row per week (Monday), the days as
JSON, plus the partner questions sent through the messages share point."""

from __future__ import annotations

import json
import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..util.db import connect
from .planner import Day

_SCHEMA = """
CREATE TABLE IF NOT EXISTS plans (
    week TEXT PRIMARY KEY,
    status TEXT NOT NULL DEFAULT 'proposed',
    days TEXT NOT NULL,
    short_by INTEGER NOT NULL DEFAULT 0,
    posted INTEGER NOT NULL DEFAULT 0,
    created TEXT NOT NULL,
    updated TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS asks (
    msg_id INTEGER PRIMARY KEY,
    week TEXT NOT NULL,
    date TEXT NOT NULL,
    answer TEXT
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


@dataclass
class Plan:
    week: str
    status: str = "proposed"  # proposed | accepted
    days: list[Day] = field(default_factory=list)
    short_by: int = 0
    posted: bool = False

    def day(self, iso: str) -> Day:
        for d in self.days:
            if d.date == iso:
                return d
        raise LookupError(f"{iso} is not in the plan of the week {self.week}")


class MealPlanStore:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._db = connect(str(path))
        self._db.executescript(_SCHEMA)
        self._db.commit()

    def close(self) -> None:
        self._db.close()

    def _plan(self, row: Any) -> Plan:
        week, status, days, short_by, posted = row
        return Plan(week, status, [Day.from_json(d) for d in json.loads(days)], int(short_by), bool(posted))

    def get(self, week: str) -> Plan | None:
        with self._lock:
            row = self._db.execute(
                "SELECT week, status, days, short_by, posted FROM plans WHERE week=?", (week,)
            ).fetchone()
        return self._plan(row) if row else None

    def weeks(self) -> list[str]:
        with self._lock:
            return [w for (w,) in self._db.execute("SELECT week FROM plans ORDER BY week")]

    def save(self, plan: Plan) -> Plan:
        days = json.dumps([d.json() for d in plan.days])
        now = _now()
        with self._lock:
            self._db.execute(
                "INSERT INTO plans (week, status, days, short_by, posted, created, updated) "
                "VALUES (?,?,?,?,?,?,?) ON CONFLICT(week) DO UPDATE SET status=excluded.status, "
                "days=excluded.days, short_by=excluded.short_by, posted=excluded.posted, "
                "updated=excluded.updated",
                (plan.week, plan.status, days, plan.short_by, int(plan.posted), now, now),
            )
            self._db.commit()
        return plan

    # ---- partner questions -------------------------------------------------------------------
    def add_ask(self, msg_id: int, week: str, iso: str) -> None:
        with self._lock:
            self._db.execute(
                "INSERT OR REPLACE INTO asks (msg_id, week, date) VALUES (?,?,?)", (msg_id, week, iso)
            )
            self._db.commit()

    def open_asks(self) -> list[tuple[int, str, str]]:
        with self._lock:
            return list(self._db.execute("SELECT msg_id, week, date FROM asks WHERE answer IS NULL"))

    def asks_in(self, week: str) -> int:
        with self._lock:
            return int(self._db.execute("SELECT COUNT(*) FROM asks WHERE week=?", (week,)).fetchone()[0])

    def answer(self, msg_id: int, answer: str) -> None:
        with self._lock:
            self._db.execute("UPDATE asks SET answer=? WHERE msg_id=?", (answer, msg_id))
            self._db.commit()

    # ---- small state -------------------------------------------------------------------------
    def meta(self, key: str) -> str | None:
        with self._lock:
            row = self._db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row[0] if row else None

    def set_meta(self, key: str, value: str) -> None:
        with self._lock:
            self._db.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?,?)", (key, value))
            self._db.commit()
