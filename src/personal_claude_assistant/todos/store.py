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
MIN_TEXT = 3
KINDS = ("task", "bill", "errand", "chore", "follow_up", "someday", "note", "idea", "test", "error")
"""`kind`: the first five are real to-dos; `someday` has no date; the last three mark archived non-to-dos."""
AUTOMATION_SOURCES = ("mail_auto", "travel_auto", "birthday", "routine", "routines", "system")
INBOX_SOURCES = ("mail_auto", "travel_auto", "birthday", "system")
"""Automation sources whose to-dos wait in the Inbox until accepted (`routine` is a user click: no inbox)."""
BILL_LEAD_DAYS = 5
DEDUPE_DAYS = 30
SLIP_DAYS = 3
DONE_ARCHIVE_DAYS = 7
EXPIRE_AFTER_DUE_DAYS = 14
EXPIRE_UNDATED_DAYS = 30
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
    source: str | None = None  # chat|voice|app|kiosk|capture|mail_auto|travel_auto|birthday|routine|...
    kind: str | None = None  # see KINDS
    show_from: str | None = None  # snoozed: hidden from default lists until then (local string)
    archived_at: str | None = None  # UTC ISO; set = archived (never hard-deleted by the upkeep)
    dedupe_key: str | None = None
    updated_at: str | None = None  # UTC ISO
    accepted_at: str | None = None  # UTC ISO; an inbox source stays in the Inbox while this is unset
    due_day: int | None = None  # monthly: the day of the month it is meant for (31 while `due` is Feb 28)
    remind_day: int | None = None  # the same for `remind_at`


class TodoRejected(ValueError):
    """Text that is not a to-do. `code`: error | idea | test | short; the message says where it belongs."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


_ERROR_RE = re.compile(
    r"(error\s*#\d+|traceback|\b\w*exception\b|\b\w*error:|\bssl\w*error\b|\bhttp\s*[45]\d{2}\b"
    r"|file \".*\", line \d+)",
    re.I,
)
_IDEA_RE = re.compile(r"^\s*(idea|idee)\s*[:\-]", re.I)
_TEST_RE = re.compile(r"^\s*test\s*(step\b|case\b|checklist\b|#?\d|:|-)", re.I)
_DATE_NOISE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b|\b\d{1,2}\.\d{1,2}\.(?:\d{2,4})?|\b\d{1,2}:\d{2}\b")


def classify_text(text: str, source: str | None = None) -> tuple[str, str] | None:
    """(code, message) when `text` is not a to-do (error text, an idea, a test step, too short), else None.
    Test steps pass for `source="dev"`."""
    t = " ".join(text.split())
    if source and len(t) < MIN_TEXT:  # callers that name their source (all real ones) get the length check
        return "short", "That title is too short to be a to-do; use a few words that say what to do."
    if _IDEA_RE.match(t):
        return "idea", "That is an idea, not a to-do: save it with idea_add instead."
    if _ERROR_RE.search(t):
        return "error", "That looks like a system error, not a to-do: look into it with investigate instead."
    if source != "dev" and _TEST_RE.match(t):
        return "test", "That looks like a test step, not a to-do; nothing was added."
    return None


def dedupe_key(text: str) -> str:
    """Case-folded text without dates, times and punctuation: two adds of the same task share it."""
    t = _DATE_NOISE.sub(" ", text.casefold())
    return " ".join(re.sub(r"[^\w\s]", " ", t).split())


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


def _add_months(d: date, n: int, day: int | None = None) -> date:
    m = d.month - 1 + n
    y, m = d.year + m // 12, m % 12 + 1
    return d.replace(year=y, month=m, day=min(day or d.day, calendar.monthrange(y, m)[1]))


def next_occurrence(value: str, repeat: str, day: int | None = None) -> str:
    """The next due/remind string after `value` ("YYYY-MM-DD[ HH:MM]") for a repeat rule; month ends clamp.
    `day`: the day of the month a monthly one is meant for, when `value` was clamped itself."""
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
        nxt = datetime.combine(_add_months(dt.date(), 1, day), dt.time())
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


_COLS = (
    "id, text, horizon, due, status, created_at, done_at, project, priority, repeat, remind_at,"
    " source, kind, show_from, archived_at, dedupe_key, updated_at, accepted_at,"
    " due_day, remind_day"
)
_MIGRATIONS = {
    "project": "TEXT NULL",
    "priority": "TEXT NOT NULL DEFAULT 'none'",
    "repeat": "TEXT NOT NULL DEFAULT 'none'",
    "remind_at": "TEXT NULL",
    "source": "TEXT NULL",
    "kind": "TEXT NULL",
    "show_from": "TEXT NULL",
    "archived_at": "TEXT NULL",
    "dedupe_key": "TEXT NULL",
    "updated_at": "TEXT NULL",
    "accepted_at": "TEXT NULL",
    "due_day": "INTEGER NULL",
    "remind_day": "INTEGER NULL",
}


def _day_of(value: str) -> int:
    return parse_due(value).day


def _date_of(value: str | None) -> str | None:
    return value[:10] if value else None


def in_inbox(t: Todo) -> bool:
    """An open, unarchived to-do from an automation that the user has not accepted yet."""
    return (
        t.source in INBOX_SOURCES and t.accepted_at is None and t.archived_at is None and t.status == "open"
    )


_INBOX_SQL = "(source IN ({m}) AND accepted_at IS NULL)".format(m=",".join("?" * len(INBOX_SOURCES)))


def _show_from(value: str | None) -> str | None:
    if value is None or not value.strip():
        return None
    value = value.strip()
    parse_due(value)
    return value


def _kind(value: str | None) -> str | None:
    if value is None or not value.strip():
        return None
    v = value.strip().lower()
    if v not in KINDS:
        raise ValueError(f"Invalid kind: use {', '.join(KINDS)}.")
    return v


def _source(value: str | None) -> str | None:
    v = " ".join((value or "").split())[:40].lower()
    return v or None


KEEP_CLIENT_IDS_DAYS = 60
"""How long the ids of the phone's queued adds are known."""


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
                    if col == "accepted_at":  # rows that exist now were already on the list: not inbox items
                        self._db.execute("UPDATE todos SET accepted_at=COALESCE(created_at, ?)", (_now(),))
                except sqlite3.OperationalError as e:
                    if "duplicate column" not in str(e):
                        raise
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS todo_client_ids (key TEXT PRIMARY KEY, todo_id INTEGER NOT NULL,"
            " ts TEXT NOT NULL, created INTEGER NOT NULL DEFAULT 0)"
        )
        if "created" not in {r[1] for r in self._db.execute("PRAGMA table_info(todo_client_ids)")}:
            self._db.execute("ALTER TABLE todo_client_ids ADD COLUMN created INTEGER NOT NULL DEFAULT 0")
        self._db.execute("UPDATE todos SET updated_at=COALESCE(done_at, created_at) WHERE updated_at IS NULL")
        for tid, text in self._db.execute("SELECT id, text FROM todos WHERE dedupe_key IS NULL").fetchall():
            self._db.execute("UPDATE todos SET dedupe_key=? WHERE id=?", (dedupe_key(text), tid))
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
        source: str | None = None,
        kind: str | None = None,
        show_from: str | None = None,
    ) -> Todo:
        """Create a to-do (or return the open duplicate: see `add_checked`). `TodoRejected` for non-to-dos."""
        return self.add_checked(
            text, horizon, due, project, priority, repeat, remind_at, source, kind, show_from
        )[0]

    def add_checked(
        self,
        text: str,
        horizon: str = "short",
        due: str | None = None,
        project: str | None = None,
        priority: str | None = None,
        repeat: str | None = None,
        remind_at: str | None = None,
        source: str | None = None,
        kind: str | None = None,
        show_from: str | None = None,
    ) -> tuple[Todo, bool]:
        """`(todo, duplicate)`: an open, unarchived to-do with the same normalised text created in the last
        30 days (and the same due day, if both have one) is returned instead of adding another."""
        text, horizon, due = _text(text), _horizon(horizon), _due(due)
        src = _source(source)
        if (bad := classify_text(text, src)) is not None:
            raise TodoRejected(*bad)
        key = dedupe_key(text)
        if key and (dup := self._find_duplicate(key, due)):
            return dup, True
        todo = self._insert(
            text, horizon, due, project, priority, repeat, remind_at, src, _kind(kind), show_from, key
        )
        return todo, False

    def _find_duplicate(self, key: str, due: str | None) -> Todo | None:
        since = (datetime.now(UTC) - timedelta(days=DEDUPE_DAYS)).isoformat(timespec="seconds")
        rows = self._db.execute(
            f"SELECT {_COLS} FROM todos WHERE status='open' AND archived_at IS NULL AND dedupe_key=?"
            " AND created_at>=? ORDER BY id",
            (key, since),
        )
        for r in rows:
            t = Todo(*r)
            if not (due and t.due and due[:10] != t.due[:10]):
                return t
        return None

    def _insert(
        self,
        text: str,
        horizon: str,
        due: str | None,
        project: str | None,
        priority: str | None,
        repeat: str | None,
        remind_at: str | None,
        source: str | None,
        kind: str | None,
        show_from: str | None,
        key: str,
        due_day: int | None = None,
        remind_day: int | None = None,
    ) -> Todo:
        prio, rep = _enum(priority, PRIORITIES, "priority"), _enum(repeat, REPEATS, "repeat")
        now = _now()
        show = _show_from(show_from)
        accepted = now
        if source in INBOX_SOURCES:
            if kind == "bill":  # bills are accepted at once and appear 5 days before the deadline
                if due and not show:
                    day = parse_due(due) - timedelta(days=BILL_LEAD_DAYS)
                    show = f"{day:%Y-%m-%d} 00:00" if day.date() > datetime.now().date() else None
            else:
                accepted = None
        cur = self._db.execute(
            "INSERT INTO todos (text, horizon, due, created_at, project, priority, repeat, remind_at,"
            " source, kind, show_from, dedupe_key, updated_at, accepted_at,"
            " due_day, remind_day)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                text,
                horizon,
                due,
                now,
                _project(project),
                prio,
                rep,
                _remind(remind_at),
                source,
                kind,
                show,
                key,
                now,
                accepted,
                due_day,
                remind_day,
            ),
        )
        self._db.commit()
        todo = self.get(cur.lastrowid or 0)
        assert todo
        return todo

    def client_todo(self, client_id: str) -> int | None:
        """The to-do id a client (offline outbox) add with this id created, if remembered."""
        row = self._db.execute(
            "SELECT todo_id FROM todo_client_ids WHERE key=?", (client_id[:100],)
        ).fetchone()
        return row[0] if row else None

    def remember_client(self, client_id: str, todo_id: int, created: bool = False) -> None:
        """`created`: the add made this to-do (False: it returned one that was there already)."""
        now = datetime.now(UTC)
        self._db.execute(
            "DELETE FROM todo_client_ids WHERE ts<?",
            ((now - timedelta(days=KEEP_CLIENT_IDS_DAYS)).isoformat(timespec="seconds"),),
        )
        self._db.execute(
            "INSERT OR REPLACE INTO todo_client_ids (key, todo_id, ts, created) VALUES (?,?,?,?)",
            (client_id[:100], todo_id, now.isoformat(timespec="seconds"), int(created)),
        )
        self._db.commit()

    def cancel_client(self, client_id: str) -> bool:
        """Undo the add with this id; True when a to-do was removed. The id stays known (as to-do 0), so a
        copy of the add that arrives later is ignored."""
        row = self._db.execute(
            "SELECT todo_id, created FROM todo_client_ids WHERE key=?", (client_id[:100],)
        ).fetchone()
        gone = bool(row and row[1]) and self.delete(row[0])
        self.remember_client(client_id, 0)
        return gone

    def projects(self) -> list[dict[str, Any]]:
        """`[{name, open}]` for every project that has an open todo, by name."""
        rows = self._db.execute(
            "SELECT project, COUNT(*) FROM todos WHERE status='open' AND archived_at IS NULL"
            " AND project IS NOT NULL"
            " GROUP BY project COLLATE NOCASE ORDER BY project COLLATE NOCASE"
        )
        return [{"name": n, "open": c} for n, c in rows]

    def list(
        self,
        status: str | None = "open",
        horizon: str | None = None,
        project: str | None = None,
        include_hidden: bool = False,
        now: datetime | None = None,
        inbox: bool = False,
    ) -> list[Todo]:
        """Default view: not archived, not snoozed (`show_from` in the future) and not waiting in the Inbox.
        `status="archived"` lists the archive; `include_hidden=True` also returns snoozed rows;
        `inbox=True` lists only the open Inbox items (automation to-dos not yet accepted)."""
        where, args = [], []
        if project:
            where.append("project=? COLLATE NOCASE")
            args.append(_project(project))
        if status == "archived":
            where.append("archived_at IS NOT NULL")
        else:
            where.append("archived_at IS NULL")
            if status:
                where.append("status=?")
                args.append(status)
        if horizon:
            where.append("horizon=?")
            args.append(horizon)
        if inbox:
            where.append(_INBOX_SQL)
            args.extend(INBOX_SOURCES)
            where.append("status='open'")
        elif status != "archived":
            where.append(f"NOT {_INBOX_SQL}")
            args.extend(INBOX_SOURCES)
        if not include_hidden and status != "archived" and not inbox:
            where.append("(show_from IS NULL OR show_from<=?)")
            args.append(f"{(now or datetime.now()):%Y-%m-%d %H:%M}")
        sql = f"SELECT {_COLS} FROM todos WHERE " + " AND ".join(where) + " ORDER BY due IS NULL, due, id"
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
        kind: str | None = UNSET,
        show_from: str | None = UNSET,
        archived: bool | None = None,
    ) -> Todo | None:
        """`kind`/`show_from` (None clears) and `archived` (True archives, False restores) are optional."""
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
            if _date_of(args[-1]) != _date_of(before.due):  # moved: a monthly one follows the new day
                sets.append("due_day=NULL")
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
            if _date_of(args[-1]) != _date_of(before.remind_at):
                sets.append("remind_day=NULL")
        if kind is not UNSET:
            sets.append("kind=?")
            args.append(_kind(kind))
        if show_from is not UNSET:
            sets.append("show_from=?")
            args.append(_show_from(show_from))
        if archived is not None:
            sets.append("archived_at=?")
            args.append(_now() if archived else None)
        if status is not None:
            if status not in STATUSES:
                raise ValueError("Invalid status: use open or done.")
            sets.append("status=?")
            args.append(status)
            sets.append("done_at=?")
            args.append(_now() if status == "done" else None)
        if sets:
            sets.append("updated_at=?")
            args.append(_now())
            self._db.execute(f"UPDATE todos SET {', '.join(sets)} WHERE id=?", (*args, todo_id))
            self._db.commit()
        now = self.get(todo_id)
        if status == "done" and before.status == "open" and now and now.repeat != "none":
            self.last_spawned = self._spawn_next(now)
        return now

    def _spawn_next(self, t: Todo) -> Todo:
        """Completing a repeating todo creates the next one (due/reminder moved on by the rule)."""
        now = datetime.now()
        today = f"{now:%Y-%m-%d}"
        day = remind_day = None
        if t.repeat == "monthly":  # a short month clamps the date; the day it is meant for is kept
            day = t.due_day or _day_of(t.due or today)
            remind_day = t.remind_day or (_day_of(t.remind_at) if t.remind_at else None)
        due = next_occurrence(t.due or today, t.repeat, day)
        nxt = next_occurrence(t.remind_at, t.repeat, remind_day) if t.remind_at else None
        for _ in range(20000):  # completed late: skip occurrences already in the past
            if due[:10] > today:
                break
            due = next_occurrence(due, t.repeat, day)
            # the reminder keeps its distance to `due`
            nxt = next_occurrence(nxt, t.repeat, remind_day) if nxt else None
        for _ in range(20000):  # no due date to follow: the next time that is still ahead
            if t.due or not nxt or parse_due(nxt) > now:
                break
            nxt = next_occurrence(nxt, t.repeat, remind_day)
        return self._insert(
            t.text,
            t.horizon,
            due,
            t.project,
            t.priority,
            t.repeat,
            nxt,
            t.source,
            t.kind,
            None,
            dedupe_key(t.text),
            day,
            remind_day,
        )

    def accept(self, todo_id: int) -> Todo | None:
        """Take an Inbox item onto the list (idempotent)."""
        t = self.get(todo_id)
        if t is None:
            return None
        if t.accepted_at is None:
            self._db.execute(
                "UPDATE todos SET accepted_at=?, updated_at=? WHERE id=?", (_now(), _now(), todo_id)
            )
            self._db.commit()
        return self.get(todo_id)

    def drop(self, todo_id: int) -> Todo | None:
        """Archive an Inbox item (never a hard delete)."""
        return self.update(todo_id, archived=True)

    def reschedule(self, todo_id: int, due: str | None, kind: str | None = None) -> Todo | None:
        """Move `due` (None: no date), clear a snooze. A dated to-do is no longer `someday`; `kind="someday"`
        with no date parks it."""
        before = self.get(todo_id)
        if before is None:
            return None
        k = _kind(kind) if kind else (None if before.kind == "someday" and due else before.kind)
        return self.update(todo_id, due=due, kind=k, show_from=None)

    def expire_stale(self, now: datetime | None = None) -> dict[str, int]:
        """Upkeep (never deletes): archive done rows 7 days after completion and open automation-created rows
        14 days after their due date (30 days after creation when undated). Returns counts."""
        now = now or datetime.now()
        stamp = _now()
        done_cut = (datetime.now(UTC) - timedelta(days=DONE_ARCHIVE_DAYS)).isoformat(timespec="seconds")
        cur = self._db.execute(
            "UPDATE todos SET archived_at=?, updated_at=? WHERE status='done' AND archived_at IS NULL"
            " AND done_at IS NOT NULL AND done_at<=?",
            (stamp, stamp, done_cut),
        )
        done = cur.rowcount
        due_cut = f"{now - timedelta(days=EXPIRE_AFTER_DUE_DAYS):%Y-%m-%d}"
        new_cut = (datetime.now(UTC) - timedelta(days=EXPIRE_UNDATED_DAYS)).isoformat(timespec="seconds")
        marks = ",".join("?" * len(AUTOMATION_SOURCES))
        cur = self._db.execute(
            "UPDATE todos SET archived_at=?, updated_at=? WHERE status='open' AND archived_at IS NULL"
            f" AND source IN ({marks}) AND ((due IS NOT NULL AND substr(due,1,10)<?)"
            " OR (due IS NULL AND created_at<=?))",
            (stamp, stamp, *AUTOMATION_SOURCES, due_cut, new_cut),
        )
        self._db.commit()
        return {"done_archived": done, "expired": cur.rowcount}

    def delete(self, todo_id: int) -> bool:
        cur = self._db.execute("DELETE FROM todos WHERE id=?", (todo_id,))
        self._db.commit()
        return cur.rowcount > 0
