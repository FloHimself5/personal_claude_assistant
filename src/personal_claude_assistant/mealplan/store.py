"""SQLite store of meal plans: one row per week (Monday), the days as JSON, plus the partner questions sent
through the messages share point.

Own plan: ``data/mealplan.db``. Members of the ``mealplan`` share point use one
``<root>/shared/mealplan/mealplan.db`` (``me`` set). There the cook is stored as an instance name and
translated on the way in and out (``admin`` = the reader, ``partner`` = the other one), "already posted" is
kept per member, and every read-change-write runs in ``transaction()``, so two instances never overwrite each
other's change to another day of the same week."""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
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
    answer TEXT,
    owner TEXT NOT NULL DEFAULT ''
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


BUSY_TIMEOUT_MS = 5000


NOT_SHARED = " (recipe is not in the shared kitchen)"
"""Ends the reason of a day whose recipe could not be brought along (mealplan/merge.py)."""
PUBLIC_REASONS = ("uses up ", "everything at home", "your pick", "eating out", "leftovers", "cook double",
                  "no quick recipe", "not enough recipes")  # fmt: skip


def public_reasons(d: dict[str, Any]) -> list[str]:
    """The reasons without anything from the planner's own calendar: the partner must not read there which
    appointment made the evening busy."""
    if d.get("kind") == "out":
        return ["eating out"]
    out = []
    for r in d.get("reasons") or []:
        if r.startswith("quick:"):
            out.append("quick: busy evening")
        elif r.startswith(PUBLIC_REASONS) or r.endswith(NOT_SHARED):
            out.append(r)
    return out


def day_to_shared(d: dict[str, Any], me: str, partner: str) -> dict[str, Any]:
    """`d` (as `me` sees it) with the cook as an instance name and the asker filled in."""
    out = {**d, "reasons": public_reasons(d)}
    who = str(out.get("cook_who") or "")
    if out.get("cook") == "admin":
        out["cook_who"] = me
    elif out.get("cook") == "partner":
        out["cook_who"] = who if who and who != me else partner
    else:
        out["cook_who"] = ""
    if out.get("partner") is None:
        out["asked_by"] = ""
    elif not out.get("asked_by"):
        out["asked_by"] = me
    return out


def day_from_shared(d: dict[str, Any], me: str) -> dict[str, Any]:
    out = dict(d)
    if out.get("cook") in ("admin", "partner"):
        out["cook"] = "admin" if out.get("cook_who") == me else "partner"
    return out


class MealPlanStore:
    def __init__(self, path: Path, me: str = "", partner: str = "") -> None:
        """`me`: this instance's name when the db is the shared one ("" = the instance's own plan);
        `partner`: the other member (stored when `me` plans the partner as the cook)."""
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path, self.me, self.partner = path, me, partner
        self._depth = 0
        self._db = connect(str(path), timeout=BUSY_TIMEOUT_MS / 1000)
        if me:
            self.use_wal()
        self._db.executescript(_SCHEMA)
        with self.transaction():  # two instances may open an older db at the same moment
            if "owner" not in {r[1] for r in self._db.execute("PRAGMA table_info(asks)")}:
                self._db.execute("ALTER TABLE asks ADD COLUMN owner TEXT NOT NULL DEFAULT ''")

    def use_wal(self) -> None:
        """Two processes write this file: like the shared kitchen db, WAL and a busy timeout."""
        self._db.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
        self._db.execute("PRAGMA journal_mode=WAL")

    @property
    def shared(self) -> bool:
        return bool(self.me)

    def close(self) -> None:
        self._db.close()

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """Read-change-write as one step, across threads and instances (nestable; never await inside)."""
        with self._db.lock:
            if self._depth:
                self._depth += 1
                try:
                    yield
                finally:
                    self._depth -= 1
                return
            self._db.execute("BEGIN IMMEDIATE")
            self._depth = 1
            try:
                yield
                self._db.commit()
            except BaseException:
                self._db.rollback()
                raise
            finally:
                self._depth = 0

    # ---- plans -------------------------------------------------------------------------------
    def _plan(self, row: Any) -> Plan:
        week, status, raw, short_by, posted = row
        days = json.loads(raw)
        if self.shared:
            days = [day_from_shared(d, self.me) for d in days]
            posted = self.meta(self._posted_key(week)) is not None
        return Plan(week, status, [Day.from_json(d) for d in days], int(short_by), bool(posted))

    def get(self, week: str) -> Plan | None:
        with self._db.lock:
            row = self._db.execute(
                "SELECT week, status, days, short_by, posted FROM plans WHERE week=?", (week,)
            ).fetchone()
            return self._plan(row) if row else None

    def weeks(self) -> list[str]:
        return [w for (w,) in self._db.execute("SELECT week FROM plans ORDER BY week")]

    def save(self, plan: Plan) -> Plan:
        days = [d.json() for d in plan.days]
        if self.shared:
            days = [day_to_shared(d, self.me, self.partner) for d in days]
        now = _now()
        with self.transaction():
            self._db.execute(
                "INSERT INTO plans (week, status, days, short_by, posted, created, updated) "
                "VALUES (?,?,?,?,?,?,?) ON CONFLICT(week) DO UPDATE SET status=excluded.status, "
                "days=excluded.days, short_by=excluded.short_by, posted=excluded.posted, "
                "updated=excluded.updated",
                (plan.week, plan.status, json.dumps(days), plan.short_by, int(plan.posted), now, now),
            )
            if self.shared and plan.posted:
                self.mark_posted(plan.week)
        return plan

    def put_raw(self, week: str, status: str, days: list[dict[str, Any]], short_by: int) -> None:
        """Write already translated days (mealplan/merge.py)."""
        now = _now()
        with self.transaction():
            self._db.execute(
                "INSERT INTO plans (week, status, days, short_by, posted, created, updated) "
                "VALUES (?,?,?,?,0,?,?) ON CONFLICT(week) DO UPDATE SET status=excluded.status, "
                "days=excluded.days, short_by=excluded.short_by, updated=excluded.updated",
                (week, status, json.dumps(days), short_by, now, now),
            )

    def _posted_key(self, week: str, member: str = "") -> str:
        return f"posted:{member or self.me}:{week}"

    def mark_posted(self, week: str, member: str = "") -> None:
        """This week's card was shown (shared plan: to `member`, default the reader)."""
        if self.shared or member:
            self.set_meta(self._posted_key(week, member), "1")
            return
        with self.transaction():
            self._db.execute("UPDATE plans SET posted=1 WHERE week=?", (week,))

    # ---- partner questions -------------------------------------------------------------------
    def add_ask(self, msg_id: int, week: str, iso: str, owner: str = "") -> None:
        with self.transaction():
            self._db.execute(
                "INSERT OR REPLACE INTO asks (msg_id, week, date, owner) VALUES (?,?,?,?)",
                (msg_id, week, iso, owner or self.me),
            )

    def open_asks(self) -> list[tuple[int, str, str]]:
        """This instance's unanswered questions."""
        sql = "SELECT msg_id, week, date FROM asks WHERE answer IS NULL AND owner=?"
        return list(self._db.execute(sql, (self.me,)))

    def asks_in(self, week: str) -> int:
        sql = "SELECT COUNT(*) FROM asks WHERE week=? AND owner=?"
        return int(self._db.execute(sql, (week, self.me)).fetchone()[0])

    def answer(self, msg_id: int, answer: str) -> None:
        with self.transaction():
            self._db.execute("UPDATE asks SET answer=? WHERE msg_id=?", (answer, msg_id))

    # ---- small state -------------------------------------------------------------------------
    def meta(self, key: str) -> str | None:
        row = self._db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row[0] if row else None

    def set_meta(self, key: str, value: str) -> None:
        with self.transaction():
            self._db.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?,?)", (key, value))

    def claim(self, key: str, value: str) -> bool:
        """Set `key` to `value`; False when it already has it (another instance was first)."""
        with self.transaction():
            if self.meta(key) == value:
                return False
            self.set_meta(key, value)
            return True
