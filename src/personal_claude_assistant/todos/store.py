"""SQLite todo store (table `todos` in state.db). Due dates are local time strings."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from personal_claude_assistant.util.db import connect as locked_connect

HORIZONS = ("short", "long")
STATUSES = ("open", "done")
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


_COLS = "id, text, horizon, due, status, created_at, done_at"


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
        self._db.commit()

    def close(self) -> None:
        self._db.close()

    def get(self, todo_id: int) -> Todo | None:
        row = self._db.execute(f"SELECT {_COLS} FROM todos WHERE id=?", (todo_id,)).fetchone()
        return Todo(*row) if row else None

    def add(self, text: str, horizon: str = "short", due: str | None = None) -> Todo:
        text, horizon, due = _text(text), _horizon(horizon), _due(due)
        cur = self._db.execute(
            "INSERT INTO todos (text, horizon, due, created_at) VALUES (?,?,?,?)",
            (text, horizon, due, _now()),
        )
        self._db.commit()
        todo = self.get(cur.lastrowid or 0)
        assert todo
        return todo

    def list(self, status: str | None = "open", horizon: str | None = None) -> list[Todo]:
        where, args = [], []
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
    ) -> Todo | None:
        if self.get(todo_id) is None:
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
        return self.get(todo_id)

    def delete(self, todo_id: int) -> bool:
        cur = self._db.execute("DELETE FROM todos WHERE id=?", (todo_id,))
        self._db.commit()
        return cur.rowcount > 0
