# ruff: noqa: E501
"""Checkups due (A25): the list, the due check and the autonomy kinds. All local; no model tokens.

- ``checkups.book_todo`` (default "silent"): a checkup due within `lead_days` (or overdue) gets a todo
  "Book <name> appointment" (due on the checkup's due date). No notification beyond the todo / My day item.
  Undo removes the todo.
- ``checkups.learn_done`` (default "silent", harmless): a past calendar event whose title holds the checkup's
  name (or its match words) sets "last done" to that day; one line in the done-log.

Both respect the level "off" (nothing is created or learned then; the list itself stays editable)."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from datetime import date, datetime, timedelta
from typing import Any

from ..config import CheckupsConfig
from ..core.autonomy import ActionKind, register_kind
from ..core.autonomy_service import autonomy
from .store import Checkup, CheckupStore

log = logging.getLogger(__name__)

BOOK = "checkups.book_todo"
LEARN = "checkups.learn_done"
KINDS = {
    BOOK: ActionKind(
        BOOK, reversible=True, max_level="silent", default_level="silent", title="Book-a-checkup todos"
    ),
    LEARN: ActionKind(
        LEARN,
        reversible=False,
        harmless=True,
        max_level="silent",
        default_level="silent",
        title="Learn checkup visits from the calendar",
    ),
}
TODAY_DAYS = 7
"""A checkup shows on My day when it is overdue or due within this many days."""
USAGE = (
    "/checkups: list · /checkups add <name> every <n> months [last YYYY-MM-DD] · /checkups done <id|name> "
    "[YYYY-MM-DD] · /checkups rm <id>"
)


def state_of(c: Checkup, today: date, lead_days: int) -> tuple[str, int | None]:
    """(unknown | ok | soon | overdue, days until due)."""
    due = c.next_due
    if due is None:
        return "unknown", None
    left = (due - today).days
    return ("overdue" if left < 0 else "soon" if left <= lead_days else "ok"), left


def interval_text(months: int) -> str:
    if months % 12 == 0:
        y = months // 12
        return "every year" if y == 1 else f"every {y} years"
    return f"every {months} months"


class CheckupService:
    def __init__(
        self,
        cfg: CheckupsConfig,
        store: CheckupStore,
        todos: Any = None,
        calendar: Any = None,
        now: Callable[[], datetime] = datetime.now,
    ) -> None:
        self.cfg, self.store, self.todos, self.calendar, self.now = cfg, store, todos, calendar, now
        register_kind(KINDS[BOOK], self._book_do, self._book_undo)
        register_kind(KINDS[LEARN])

    # ---- the list -------------------------------------------------------------------------------

    def row(self, c: Checkup, today: date) -> dict[str, Any]:
        state, left = state_of(c, today, self.cfg.lead_days)
        return {
            "id": c.id,
            "name": c.name,
            "kind": c.kind,
            "every_months": c.every_months,
            "last_done": c.last_done.isoformat() if c.last_done else None,
            "next_due": c.next_due.isoformat() if c.next_due else None,
            "days_left": left,
            "state": state,
            "match": c.match,
        }

    def rows(self) -> list[dict[str, Any]]:
        today = self.now().date()
        return sorted(
            (self.row(c, today) for c in self.store.all()),
            key=lambda r: (r["next_due"] is None, r["next_due"] or "", r["id"]),
        )

    def add(
        self, name: str, every_months: int, last_done: object = None, kind: str = "health", match: str = ""
    ) -> Checkup:
        return self.store.add(name, every_months, last_done, kind, match)

    def edit(self, ref: str | int, **fields: object) -> Checkup:
        c = self.store.find(str(ref))
        if c is None:
            raise LookupError(f"No checkup matches {ref!r}.")
        out = self.store.update(c.id, **fields)
        assert out is not None
        return out

    def done(self, ref: str | int, day: object = None) -> Checkup:
        """The visit happened on `day` (default today): the due date moves on, the open "Book" todo is closed."""
        c = self.store.find(str(ref))
        if c is None:
            raise LookupError(f"No checkup matches {ref!r}.")
        d = self.store.update(c.id, last_done=day or self.now().date())
        assert d is not None
        self._close_todo(d)
        return d

    def remove(self, ref: str | int) -> bool:
        c = self.store.find(str(ref))
        return c is not None and self.store.remove(c.id)

    def _close_todo(self, c: Checkup) -> None:
        if c.todo_id is not None and self.todos is not None:
            t = self.todos.get(c.todo_id)
            if t is not None and t.status == "open":
                self.todos.update(c.todo_id, status="done")
        self.store.set_todo(c.id, None, "")

    def list_text(self) -> str:
        rows = self.rows()
        if not rows:
            return "No checkups yet. " + USAGE
        icon = {"unknown": "?", "ok": "-", "soon": "!", "overdue": "!!"}
        lines = []
        for r in rows:
            when = (
                "no visit recorded"
                if r["state"] == "unknown"
                else f"due {r['next_due']}" + (" (overdue)" if r["state"] == "overdue" else "")
            )
            lines.append(
                f"{icon[r['state']]} #{r['id']} {r['name']} ({interval_text(r['every_months'])}): {when}"
            )
        return "Checkups:\n" + "\n".join(lines)

    async def command(self, msg: Any, arg: str) -> str:
        verb, _, rest = arg.strip().partition(" ")
        verb, rest = verb.lower(), rest.strip()
        try:
            if verb in ("", "list"):
                return self.list_text()
            if verb == "add":
                name, _, tail = rest.partition(" every ")
                n, _, unit_tail = tail.strip().partition(" ")
                unit, _, extra = unit_tail.partition(" last ")
                months = int(n) * (12 if unit.lower().startswith("year") else 1)
                c = self.add(name, months, extra.strip() or None)
                return f"Added #{c.id}: {c.name}, {interval_text(c.every_months)}."
            if verb == "done":
                ref, _, day = rest.rpartition(" ")
                if not (ref and day[:1].isdigit()):  # no day at the end: all of it is the name
                    ref, day = rest, ""
                c = self.done(ref, day or None)
                return f"Noted: {c.name} done {c.last_done}, next {c.next_due}."
            if verb in ("rm", "remove", "del"):
                return "Removed." if self.remove(rest) else "No such checkup."
        except (ValueError, LookupError) as e:
            return f"Error: {e}"
        return USAGE

    # ---- My day / This week ---------------------------------------------------------------------

    def today_items(self, now: datetime) -> list[dict[str, Any]]:
        out = []
        for r in self.rows():
            if r["state"] in ("overdue", "soon") and r["days_left"] <= TODAY_DAYS:
                late = r["state"] == "overdue"
                out.append(
                    {
                        "time": "",
                        "kind": "checkup",
                        "title": f"Checkup due: {r['name']}",
                        "detail": f"overdue since {r['next_due']}" if late else f"due {r['next_due']}",
                        "done": False,
                    }
                )
        return out

    def week_items(self, start: date, days: int) -> list[dict[str, Any]]:
        end = start + timedelta(days=max(days, 0) - 1)
        return [
            {
                "date": r["next_due"],
                "time": None,
                "kind": "checkup",
                "title": f"Checkup due: {r['name']}",
                "detail": "book an appointment",
            }
            for r in self.rows()
            if r["next_due"] and start.isoformat() <= r["next_due"] <= end.isoformat()
        ]

    # ---- automations ----------------------------------------------------------------------------

    def _book_do(self, p: dict[str, Any]) -> dict[str, Any]:
        c = self.store.get(int(p["id"]))
        if c is None or self.todos is None:
            return {"undo": {"id": 0}}
        text = f"Book {c.name} appointment"
        t, dup = self.todos.add_checked(text, due=p.get("due") or None, source="checkup")
        self.store.set_todo(c.id, t.id, str(p.get("due") or ""))
        return {"undo": {"id": c.id, "todo": 0 if dup else t.id}}  # an older to-do of the user stays

    def _book_undo(self, p: dict[str, Any]) -> None:
        if p.get("todo") and self.todos is not None:
            self.todos.delete(int(p["todo"]))
        if p.get("id") and (c := self.store.get(int(p["id"]))) is not None:
            self.store.set_todo(c.id, None, c.todo_for)  # asked for this due date: not again tomorrow

    def _todo_open(self, c: Checkup) -> bool:
        if c.todo_id is None or self.todos is None:
            return False
        t = self.todos.get(c.todo_id)
        return (
            t is not None
            and t.status == "open"
            and c.todo_for == (c.next_due.isoformat() if c.next_due else "")
        )

    async def book_due(self) -> int:
        """Todos for the checkups due soon; returns how many were created."""
        auto = autonomy()
        if auto is None or self.todos is None or not auto.policy.decide(BOOK).allowed:
            return 0
        today, n = self.now().date(), 0
        for c in self.store.all():
            state, _ = state_of(c, today, self.cfg.lead_days)
            if state not in ("soon", "overdue") or c.next_due is None or self._todo_open(c):
                continue
            if c.todo_for == c.next_due.isoformat():
                continue  # a todo for this due date was made (and done or deleted): not again
            out = await auto.propose(
                BOOK,
                {"id": c.id, "due": c.next_due.isoformat()},
                title=f"Checkup due: todo to book {c.name}",
                source="checkups",
            )
            n += out.state == "done"
        return n

    async def learn_from_calendar(self) -> int:
        """A past calendar event that names a checkup sets its last visit; returns how many were updated."""
        auto = autonomy()
        if self.calendar is None or auto is None or not auto.policy.decide(LEARN).allowed:
            return 0
        available = getattr(self.calendar, "available", None)
        if available is not None and not available():  # no calendar connected yet: nothing to learn from
            return 0
        today = self.now().date()
        tz = getattr(self.calendar, "tz", None)
        start = datetime.combine(today - timedelta(days=self.cfg.calendar_days), datetime.min.time(), tz)
        end = datetime.combine(today, datetime.min.time(), tz)  # events up to yesterday; today stays manual
        try:
            events = await self.calendar.events(start, end)
        except Exception:
            log.exception("checkups: calendar history unavailable")
            return 0
        n = 0
        for c in self.store.all():
            best: date | None = None
            for e in events:
                title = (getattr(e, "title", "") or "").lower()
                day = e.start.date() if isinstance(e.start, datetime) else e.start
                if day >= today or not any(w in title for w in c.words):
                    continue
                if (c.last_done is None or day > c.last_done) and (best is None or day > best):
                    best = day
            if best is not None:
                self.store.update(c.id, last_done=best)
                self._close_todo(self.store.get(c.id))  # type: ignore[arg-type]
                await auto.note(
                    LEARN, f"{c.name}: last visit {best:%d.%m.%Y} found in the calendar", "checkups"
                )
                n += 1
        return n

    async def check(self) -> None:
        try:
            await self.learn_from_calendar()
            await self.book_due()
        except Exception:
            log.exception("checkups: due check failed")

    async def run(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            await self.check()
            try:
                await asyncio.wait_for(stop.wait(), self.cfg.check_hours * 3600)
            except TimeoutError:
                pass
