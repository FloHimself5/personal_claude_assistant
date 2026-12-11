# ruff: noqa: E501
"""SQLite store for the checkups list (`checkups.db`): name, interval in months, last visit, calendar keywords."""

from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from ..util.db import connect as locked_connect

KINDS = ("health", "other")
MAX_MONTHS = 240


def add_months(d: date, months: int) -> date:
    m = d.month - 1 + months
    y, m = d.year + m // 12, m % 12 + 1
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


@dataclass(frozen=True)
class Checkup:
    id: int
    name: str
    every_months: int
    last_done: date | None
    kind: str = "health"
    match: str = ""
    """Comma-separated calendar words that tell a past visit (default: the name)."""
    todo_id: int | None = None
    """The "Book ..." todo created for the current due date."""
    todo_for: str = ""
    """The due date that todo was made for (a new visit moves the due date, so a new todo may follow)."""

    @property
    def next_due(self) -> date | None:
        return add_months(self.last_done, self.every_months) if self.last_done else None

    @property
    def words(self) -> list[str]:
        raw = self.match or self.name
        return [w.strip().lower() for w in raw.split(",") if w.strip()]


def _clean(name: str) -> str:
    name = " ".join(name.split())[:80]
    if not name:
        raise ValueError("need a name")
    return name


def _months(v: object) -> int:
    if not isinstance(v, int) or isinstance(v, bool) or not 1 <= v <= MAX_MONTHS:
        raise ValueError(f"every_months must be 1..{MAX_MONTHS}")
    return v


def parse_day(v: object) -> date | None:
    if v in (None, ""):
        return None
    try:
        return v if isinstance(v, date) else date.fromisoformat(str(v))
    except ValueError as e:
        raise ValueError("date must be YYYY-MM-DD") from e


class CheckupStore:
    COLS = "id,name,every_months,last_done,kind,match,todo_id,todo_for"

    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = locked_connect(path)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS checkups (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,"
            " every_months INTEGER NOT NULL, last_done TEXT, kind TEXT NOT NULL DEFAULT 'health',"
            " match TEXT NOT NULL DEFAULT '', todo_id INTEGER, todo_for TEXT NOT NULL DEFAULT '')"
        )
        self._db.commit()

    def close(self) -> None:
        self._db.close()

    @staticmethod
    def _row(r) -> Checkup:
        return Checkup(r[0], r[1], r[2], date.fromisoformat(r[3]) if r[3] else None, r[4], r[5], r[6], r[7])

    def add(
        self, name: str, every_months: int, last_done: object = None, kind: str = "health", match: str = ""
    ) -> Checkup:
        if kind not in KINDS:
            raise ValueError("kind must be health or other")
        last = parse_day(last_done)
        cur = self._db.execute(
            "INSERT INTO checkups (name, every_months, last_done, kind, match) VALUES (?,?,?,?,?)",
            (_clean(name), _months(every_months), last.isoformat() if last else None, kind, match.strip()),
        )
        self._db.commit()
        return self.get(cur.lastrowid or 0)  # type: ignore[return-value]

    def get(self, cid: int) -> Checkup | None:
        r = self._db.execute(f"SELECT {self.COLS} FROM checkups WHERE id=?", (cid,)).fetchone()
        return self._row(r) if r else None

    def all(self) -> list[Checkup]:
        rows = self._db.execute(f"SELECT {self.COLS} FROM checkups ORDER BY id").fetchall()
        return [self._row(r) for r in rows]

    def find(self, ref: str) -> Checkup | None:
        """By id ("3", "#3") or by (part of) the name; None when missing or ambiguous."""
        ref = ref.strip().lstrip("#").lower()
        if ref.isdigit():
            return self.get(int(ref))
        hits = [c for c in self.all() if ref and (ref in c.name.lower() or c.name.lower() in ref)]
        exact = [c for c in hits if c.name.lower() == ref]
        return exact[0] if len(exact) == 1 else (hits[0] if len(hits) == 1 else None)

    def update(self, cid: int, **fields: object) -> Checkup | None:
        if self.get(cid) is None:
            return None
        sets: dict[str, object] = {}
        if fields.get("name") is not None:
            sets["name"] = _clean(str(fields["name"]))
        if fields.get("every_months") is not None:
            sets["every_months"] = _months(fields["every_months"])
        if fields.get("last_done") is not None:
            d = parse_day(fields["last_done"])
            sets["last_done"] = d.isoformat() if d else None
        if fields.get("kind") is not None:
            if fields["kind"] not in KINDS:
                raise ValueError("kind must be health or other")
            sets["kind"] = fields["kind"]
        if fields.get("match") is not None:
            sets["match"] = str(fields["match"]).strip()
        if sets:
            q = ", ".join(f"{k}=?" for k in sets)
            self._db.execute(f"UPDATE checkups SET {q} WHERE id=?", (*sets.values(), cid))
            self._db.commit()
        return self.get(cid)

    def set_todo(self, cid: int, todo_id: int | None, due_for: str = "") -> None:
        self._db.execute("UPDATE checkups SET todo_id=?, todo_for=? WHERE id=?", (todo_id, due_for, cid))
        self._db.commit()

    def remove(self, cid: int) -> bool:
        cur = self._db.execute("DELETE FROM checkups WHERE id=?", (cid,))
        self._db.commit()
        return cur.rowcount > 0
