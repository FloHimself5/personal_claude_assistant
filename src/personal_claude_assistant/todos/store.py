"""SQLite todo store (table `todos` in state.db). Due dates are local time strings."""

from __future__ import annotations

import calendar
import re
import sqlite3
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from personal_claude_assistant.util.db import connect as locked_connect

HORIZONS = ("short", "long")
STATUSES = ("open", "done")
PRIORITIES = ("none", "low", "normal", "high")
REPEATS = ("none", "daily", "weekly", "monthly", "weekdays")
MAX_PROJECT = 40
UNSET: Any = object()  # "leave unchanged" marker for update()
MAX_TEXT = 500
_DUE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}( \d{2}:\d{2})?$")


@dataclass
class Todo:
    id: int
    text: str
    horizon: str
    due: str | None
    status: str
    created_at: str
    done_at: str | None
    project: str | None = None
    priority: str = "none"
    repeat: str = "none"
    remind_at: str | None = None  # local "YYYY-MM-DD HH:MM"


def _enum(value: str | None, allowed: tuple[str, ...], name: str) -> str:
    v = (value or "none").strip().lower()
    if v not in allowed:
        raise ValueError(f"Invalid {name}: use {', '.join(allowed)}.")
    return v


def _project(value: str | None) -> str | None:
    v = " ".join((value or "").split()).lstrip("#").strip()[:MAX_PROJECT]
    return v or None


def _remind(value: str | None) -> str | None:
    if value is None or not value.strip():
        return None
    value = value.strip()
    if " " not in value:
        raise ValueError("Invalid remind_at: use YYYY-MM-DD HH:MM.")
    parse_due(value)
    return value


def _add_months(d: date, n: int) -> date:
    m = d.month - 1 + n
    y, m = d.year + m // 12, m % 12 + 1
    return d.replace(year=y, month=m, day=min(d.day, calendar.monthrange(y, m)[1]))


def next_occurrence(value: str, repeat: str) -> str:
    """The next due/remind string after `value` ("YYYY-MM-DD[ HH:MM]") for a repeat rule; month ends clamp."""
    dt = parse_due(value)
    if repeat == "daily":
        nxt = dt + timedelta(days=1)
    elif repeat == "weekly":
        nxt = dt + timedelta(days=7)
    elif repeat == "weekdays":
        nxt = dt + timedelta(days=1)
        while nxt.weekday() >= 5:
            nxt += timedelta(days=1)
    elif repeat == "monthly":
        nxt = datetime.combine(_add_months(dt.date(), 1), dt.time())
    else:
        raise ValueError("Not a repeating todo.")
    return f"{nxt:%Y-%m-%d %H:%M}" if " " in value else f"{nxt:%Y-%m-%d}"


def parse_due(value: str) -> datetime:
    """Strict parser for "YYYY-MM-DD" or "YYYY-MM-DD HH:MM" (naive local time)."""
    value = value.strip()
    if _DUE_RE.match(value):
        try:
            return datetime.strptime(value, "%Y-%m-%d %H:%M" if " " in value else "%Y-%m-%d")
        except ValueError:
            pass
    raise ValueError("Invalid due: use YYYY-MM-DD or YYYY-MM-DD HH:MM.")


def _due(value: str | None) -> str | None:
    if value is None or not value.strip():
        return None
    value = value.strip()
    parse_due(value)
    return value


def _horizon(value: str) -> str:
    if value not in HORIZONS:
        raise ValueError("Invalid horizon: use short or long.")
    return value


def _text(value: str) -> str:
    value = " ".join(value.split())[:MAX_TEXT]
    if not value:
        raise ValueError("Empty text.")
    return value


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


_COLS = "id, text, horizon, due, status, created_at, done_at, project, priority, repeat, remind_at"
_MIGRATIONS = {
    "project": "TEXT NULL",
    "priority": "TEXT NOT NULL DEFAULT 'none'",
    "repeat": "TEXT NOT NULL DEFAULT 'none'",
    "remind_at": "TEXT NULL",
}


class TodoStore:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = locked_connect(path)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute(
            """CREATE TABLE IF NOT EXISTS todos (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                text TEXT NOT NULL,
                horizon TEXT NOT NULL CHECK (horizon IN ('short','long')),
                due TEXT NULL,
                status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open','done')),
                created_at TEXT,
                done_at TEXT
            )"""
        )
        have = {r[1] for r in self._db.execute("PRAGMA table_info(todos)")}
        for col, decl in _MIGRATIONS.items():
            if col not in have:
                try:
                    self._db.execute(f"ALTER TABLE todos ADD COLUMN {col} {decl}")
                except sqlite3.OperationalError as e:
                    if "duplicate column" not in str(e):
                        raise
        self.last_spawned: Todo | None = None
        """The next occurrence created by the latest `update` that completed a repeating todo."""
        self._db.commit()

    def close(self) -> None:
        self._db.close()

    def get(self, todo_id: int) -> Todo | None:
        row = self._db.execute(f"SELECT {_COLS} FROM todos WHERE id=?", (todo_id,)).fetchone()
        return Todo(*row) if row else None

    def add(
        self,
        text: str,
        horizon: str = "short",
        due: str | None = None,
        project: str | None = None,
        priority: str | None = None,
        repeat: str | None = None,
        remind_at: str | None = None,
    ) -> Todo:
        text, horizon, due = _text(text), _horizon(horizon), _due(due)
        prio, rep = _enum(priority, PRIORITIES, "priority"), _enum(repeat, REPEATS, "repeat")
        cur = self._db.execute(
            "INSERT INTO todos (text, horizon, due, created_at, project, priority, repeat, remind_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (text, horizon, due, _now(), _project(project), prio, rep, _remind(remind_at)),
        )
        self._db.commit()
        todo = self.get(cur.lastrowid or 0)
        assert todo
        return todo

    def projects(self) -> list[dict[str, Any]]:
        """`[{name, open}]` for every project that has an open todo, by name."""
        rows = self._db.execute(
            "SELECT project, COUNT(*) FROM todos WHERE status='open' AND project IS NOT NULL"
            " GROUP BY project COLLATE NOCASE ORDER BY project COLLATE NOCASE"
        )
        return [{"name": n, "open": c} for n, c in rows]

    def list(
        self, status: str | None = "open", horizon: str | None = None, project: str | None = None
    ) -> list[Todo]:
        where, args = [], []
        if project:
            where.append("project=? COLLATE NOCASE")
            args.append(_project(project))
        if status:
            where.append("status=?")
            args.append(status)
        if horizon:
            where.append("horizon=?")
            args.append(horizon)
        sql = f"SELECT {_COLS} FROM todos"
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY due IS NULL, due, id"
        return [Todo(*r) for r in self._db.execute(sql, args)]

    def update(
        self,
        todo_id: int,
        text: str | None = None,
        horizon: str | None = None,
        due: str | None = UNSET,
        status: str | None = None,
        project: str | None = UNSET,
        priority: str | None = None,
        repeat: str | None = None,
        remind_at: str | None = UNSET,
    ) -> Todo | None:
        before = self.get(todo_id)
        self.last_spawned = None
        if before is None:
            return None
        sets: list[str] = []
        args: list[Any] = []
        if text is not None:
            sets.append("text=?")
            args.append(_text(text))
        if horizon is not None:
            sets.append("horizon=?")
            args.append(_horizon(horizon))
        if due is not UNSET:
            sets.append("due=?")
            args.append(_due(due))
        if project is not UNSET:
            sets.append("project=?")
            args.append(_project(project))
        if priority is not None:
            sets.append("priority=?")
            args.append(_enum(priority, PRIORITIES, "priority"))
        if repeat is not None:
            sets.append("repeat=?")
            args.append(_enum(repeat, REPEATS, "repeat"))
        if remind_at is not UNSET:
            sets.append("remind_at=?")
            args.append(_remind(remind_at))
        if status is not None:
            if status not in STATUSES:
                raise ValueError("Invalid status: use open or done.")
            sets.append("status=?")
            args.append(status)
            sets.append("done_at=?")
            args.append(_now() if status == "done" else None)
        if sets:
            self._db.execute(f"UPDATE todos SET {', '.join(sets)} WHERE id=?", (*args, todo_id))
            self._db.commit()
        now = self.get(todo_id)
        if status == "done" and before.status == "open" and now and now.repeat != "none":
            self.last_spawned = self._spawn_next(now)
        return now

    def _spawn_next(self, t: Todo) -> Todo:
        """Completing a repeating todo creates the next one (due/reminder moved on by the rule)."""
        today = f"{datetime.now():%Y-%m-%d}"
        due = next_occurrence(t.due or today, t.repeat)
        for _ in range(20000):  # completed late: skip occurrences already in the past
            if due[:10] > today:
                break
            due = next_occurrence(due, t.repeat)
        nxt = next_occurrence(t.remind_at, t.repeat) if t.remind_at else None
        return self.add(t.text, t.horizon, due, t.project, t.priority, t.repeat, nxt)

    def delete(self, todo_id: int) -> bool:
        cur = self._db.execute("DELETE FROM todos WHERE id=?", (todo_id,))
        self._db.commit()
        return cur.rowcount > 0
