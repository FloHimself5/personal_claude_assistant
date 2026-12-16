"""The companion app's "Today" timeline (``GET /api/v1/today``).

One time-ordered list of today's items from services that already exist: calendar events (+ a leave-by
row from transit, else driving), open todos due today or overdue, delegated jobs waiting for the user or
whose report needs a decision, the briefing and other routines scheduled today. Each source is optional
and degrades to nothing; the result is cached for ``ttl`` seconds.

Item: ``{time: ISO|null, kind, title, detail, done, action?: {label, kind: chat|url|action, value}}``.
Action kinds: ``chat`` prefills the composer, ``action`` sends ``value`` as a chat command right away,
``url`` opens a link. Untimed items (all-day, overdue, waiting) come first, then by time.

``week``: notable items of the next ``WEEK_DAYS`` days (tomorrow on) for the app's "This week" card:
``{date: ISO day, time: "HH:MM"|null, kind, title, detail}`` from the calendar, dated todos and feature hooks
(``Feature.week_items``: meal plan, birthdays, paperwork deadlines, Us dates). ``weather``: today's forecast
(``{city, min, max, rain_pct, sky}``) or null, cached for ``WEATHER_TTL`` seconds."""

from __future__ import annotations

import asyncio
import logging
import re
import time as _time
from collections.abc import Awaitable, Callable
from datetime import date, datetime, timedelta
from typing import Any
from urllib.parse import quote

from ..context.glance import _local, _start
from ..delegation.report import Report
from ..routines.schedule import parse_schedule
from ..util.text import short

log = logging.getLogger(__name__)

TTL = 60.0
LEAVE_BY_EVENTS = 2
"""Upcoming located events per build that get a leave-by row (transit/driving calls are not free)."""
JOB_LOOKBACK = 20
TEXT = 80
WEEK_DAYS = 7
"""Days after today covered by ``week``."""
WEEK_MAX = 40
WEATHER_TTL = 1800.0

_LEAVE = re.compile(r"leave by (\d{1,2}):(\d{2})")


def _short(text: Any, n: int = TEXT) -> str:
    return short(text or "", n)


def _action(label: str, kind: str, value: str) -> dict[str, str]:
    return {"label": label, "kind": kind, "value": value}


def _item(
    when: datetime | None,
    kind: str,
    title: str,
    detail: str = "",
    action: dict[str, str] | None = None,
    done: bool = False,
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "time": when.isoformat() if when is not None else None,
        "kind": kind,
        "title": _short(title),
        "detail": _short(detail, 120),
        "done": done,
    }
    if action is not None:
        out["action"] = action
    return out


def _maps(destination: str, mode: str) -> str:
    return f"https://www.google.com/maps/dir/?api=1&destination={quote(destination)}&travelmode={mode}"


def _hm(dt: datetime, now: datetime) -> str:
    return dt.astimezone(now.tzinfo).strftime("%H:%M") if dt.tzinfo else dt.strftime("%H:%M")


def sort_items(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Untimed first (stable), then by time."""
    return sorted(items, key=lambda i: (i["time"] is not None, i["time"] or ""))


# ---- calendar ----------------------------------------------------------------------------------


def event_items(events: list[Any], now: datetime) -> list[dict[str, Any]]:
    """Today's events (deduplicated); timed ones that ended are marked done."""
    out, seen = [], set()
    for e in events:
        if e.id in seen:
            continue
        seen.add(e.id)
        start = _start(e, now)
        loc = (getattr(e, "location", "") or "").strip()
        act = _action("Map", "url", _maps(loc, "transit")) if loc else None
        if not isinstance(e.start, datetime):
            if not (e.start <= now.date() < (e.end if isinstance(e.end, date) else e.start + timedelta(1))):
                continue
            out.append(
                _item(None, "event", e.title or "event", " · ".join(filter(None, ["all day", loc])), act)
            )
            continue
        if start.date() != now.date():
            continue
        end = _local(e.end, now) if isinstance(e.end, datetime) else start
        span = f"{_hm(start, now)}–{_hm(end, now)}" if end > start else _hm(start, now)
        out.append(
            _item(start, "event", e.title or "event", " · ".join(filter(None, [span, loc])), act, end <= now)
        )
    return out


def trip_item(event: Any, trip: Any, now: datetime) -> dict[str, Any] | None:
    leave = trip.dt("leave_by")
    if leave is None:
        return None
    ride = trip.dt("ride_departure")
    parts = [f"{trip.line} {_hm(ride, now)}".strip() if ride else (trip.line or "walk")]
    if trip.delay_min and trip.delay_min > 0:
        parts.append(f"+{trip.delay_min} min")
    if trip.cancelled:
        parts.append("cancelled")
    loc = (event.location or "").strip()
    return _item(
        leave.astimezone(now.tzinfo),
        "leave",
        f"Leave for {event.title or 'event'}",
        " · ".join(parts),
        _action("Route", "url", _maps(loc, "transit")) if loc else None,
        leave <= now,
    )


def car_item(event: Any, line: str, now: datetime) -> dict[str, Any] | None:
    m = _LEAVE.search(line)
    if m is None:
        return None
    leave = now.replace(hour=int(m[1]), minute=int(m[2]), second=0, microsecond=0)
    detail = line.split("—", 1)[-1].strip() if "—" in line else line
    loc = (event.location or "").strip()
    return _item(
        leave,
        "leave",
        f"Leave for {event.title or 'event'}",
        f"Car · {detail}",
        _action("Route", "url", _maps(loc, "driving")) if loc else None,
        leave <= now,
    )


# ---- week ------------------------------------------------------------------------------------


def week_item(day: date, clock: str | None, kind: str, title: str, detail: str = "") -> dict[str, Any]:
    return {
        "date": day.isoformat(),
        "time": clock,
        "kind": kind,
        "title": _short(title),
        "detail": _short(detail, 120),
    }


def week_event_items(events: list[Any], now: datetime, days: int = WEEK_DAYS) -> list[dict[str, Any]]:
    """Events starting in the next ``days`` days (tomorrow on); a multi-day all-day event once, on its first
    day in range."""
    first, last = now.date() + timedelta(1), now.date() + timedelta(days)
    out, seen = [], set()
    for e in events:
        if e.id in seen:
            continue
        seen.add(e.id)
        if isinstance(e.start, datetime):
            start = _start(e, now)
            day, clock = start.date(), _hm(start, now)
        else:
            end = e.end if isinstance(e.end, date) else e.start + timedelta(1)
            if end <= first:
                continue
            day, clock = max(e.start, first), None
        if first <= day <= last:
            loc = (getattr(e, "location", "") or "").strip()
            out.append(week_item(day, clock, "event", e.title or "event", loc))
    return out


def week_todo_items(todos: list[Any], now: datetime, days: int = WEEK_DAYS) -> list[dict[str, Any]]:
    """Open todos due in the next ``days`` days (tomorrow on)."""
    first, last = now.date() + timedelta(1), now.date() + timedelta(days)
    out = []
    for t in todos:
        if not t.due:
            continue
        timed = " " in t.due
        try:
            due = datetime.strptime(t.due, "%Y-%m-%d %H:%M" if timed else "%Y-%m-%d")
        except ValueError:
            continue
        if first <= due.date() <= last:
            out.append(week_item(due.date(), f"{due:%H:%M}" if timed else None, "todo", t.text, "due"))
    return out


def sort_week(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """By day, untimed first within a day, then by time; capped at ``WEEK_MAX``."""
    return sorted(items, key=lambda i: (i["date"], i["time"] is not None, i["time"] or ""))[:WEEK_MAX]


# ---- todos -------------------------------------------------------------------------------------


def todo_items(todos: list[Any], now: datetime) -> list[dict[str, Any]]:
    """Open todos due today (timed ones at their time) or overdue (untimed, first)."""
    out = []
    for t in todos:
        if not t.due:
            continue
        timed = " " in t.due
        try:
            due = datetime.strptime(t.due, "%Y-%m-%d %H:%M" if timed else "%Y-%m-%d")
        except ValueError:
            continue
        act = _action("Done", "action", f"/done {t.id}")
        if due.date() < now.date():
            from ..todos.format import is_slipped

            late = f"slipped, due {due:%d.%m.}" if is_slipped(t, now) else f"overdue since {due:%d.%m.}"
            out.append(_item(None, "todo", t.text, late, act))
        elif due.date() == now.date():
            when = due.replace(tzinfo=now.tzinfo) if timed else None
            out.append(_item(when, "todo", t.text, "due today", act))
    return out


def slipped_block(todos: list[Any], now: datetime, limit: int = 5) -> dict[str, Any]:
    """`{count, items: [{id, text, due, days}]}`: open todos more than 3 days overdue (bills never slip).
    Separate from `overdue`, which keeps its meaning for the app; triage via POST /todos/{id}/reschedule."""
    from ..todos.format import is_slipped
    from ..todos.store import parse_due

    rows = [t for t in todos if is_slipped(t, now)]
    return {
        "count": len(rows),
        "items": [
            {"id": t.id, "text": t.text, "due": t.due, "days": (now.date() - parse_due(t.due).date()).days}
            for t in rows[:limit]
        ],
    }


def focus_block(todos: list[Any], now: datetime) -> dict[str, Any]:
    """`{focus: top 3 open todos (overdue > priority > due today > reminder), more: how many others}`."""
    from ..todos.api import todo_dicts
    from ..todos.format import focus_todos

    top, more = focus_todos(todos, now)
    return {"focus": todo_dicts(top), "more": more}


# ---- jobs --------------------------------------------------------------------------------------


def job_items(jobs: list[Any], now: datetime) -> list[dict[str, Any]]:
    """Jobs waiting for an answer, and today's finished jobs whose report asks the user something."""
    out = []
    for j in jobs:
        try:
            updated = datetime.fromisoformat(j.updated_at).astimezone(now.tzinfo)
        except (TypeError, ValueError):
            updated = None
        if j.status == "waiting":
            it = _item(
                None, "job", f"{j.agent} is waiting for you", j.task, _action("Open", "chat", "/tasks")
            )
            out.append({**it, "inbox_id": f"job:{j.id}"})
            continue
        if updated is None or updated.date() != now.date() or j.status not in ("done", "failed"):
            continue
        report = Report.from_json(j.report_json)
        if report is None or not report.needs_user:
            continue
        more = f" (+{len(report.needs_user) - 1})" if len(report.needs_user) > 1 else ""
        out.append(
            _item(
                updated,
                "decision",
                f"{j.agent}: {report.headline or 'needs a decision'}",
                report.needs_user[0] + more,
                _action("Reply", "chat", f"About the {j.agent} job: "),
            )
        )
    return out


# ---- routines ----------------------------------------------------------------------------------


def routine_items(service: Any, now: datetime) -> list[dict[str, Any]]:
    """Builtins (briefing first-class) and chat routines with a slot today; ran ones are marked done."""
    naive = now.replace(tzinfo=None)
    store = service.store
    out = []

    def ran(key: str, slot: datetime) -> bool:
        last = store.last_slot(key)
        return last is not None and last >= slot

    for b in service.builtins():
        if b.hidden:
            continue
        for slot in b.schedule.slots_on(naive.date()):
            done = ran(f"builtin:{b.key}", slot)
            when = slot.replace(tzinfo=now.tzinfo)
            if b.key == "briefing":
                detail = "sent" if done else "scheduled"
                out.append(
                    _item(
                        when,
                        "briefing",
                        b.label,
                        detail,
                        _action("Run now", "action", "/routine run briefing"),
                        done,
                    )
                )
            else:
                out.append(
                    _item(
                        when,
                        "routine",
                        b.label,
                        b.when,
                        _action("Run now", "action", f"/routine run {b.key}"),
                        done,
                    )
                )
    for r in store.list():
        try:
            slots = parse_schedule(r.schedule).slots_on(naive.date())
        except ValueError:
            continue
        created = datetime.fromisoformat(r.created_at)
        for slot in slots:
            if slot < created:
                continue
            act = _action("Run now", "action", f"/routine run {r.id}")
            out.append(
                _item(
                    slot.replace(tzinfo=now.tzinfo),
                    "routine",
                    r.name,
                    r.instruction,
                    act,
                    ran(f"chat:{r.id}", slot),
                )
            )
    return out


# ---- feed --------------------------------------------------------------------------------------


class TodayFeed:
    """Builds and caches the timeline. Sources (all optional): ``todos`` (TodoStore), ``calendar``
    (``events(start, end)``), ``transit`` (``trip_for_event``), ``driving`` (``event_line``), ``jobs``
    (JobStore ``list(limit=)``), ``routines`` (RoutineService: ``builtins()``, ``store``)."""

    def __init__(
        self,
        *,
        todos: Any | None = None,
        calendar: Any | None = None,
        transit: Any | None = None,
        driving: Any | None = None,
        jobs: Any | None = None,
        routines: Any | None = None,
        extras: list[Callable[[datetime], list[dict[str, Any]]]] | None = None,
        week_extras: list[Callable[[date, int], list[dict[str, Any]]]] | None = None,
        weather: Callable[[], Awaitable[dict[str, Any] | None]] | None = None,
        now_fn: Callable[[], datetime] | None = None,
        clock: Callable[[], float] = _time.monotonic,
        ttl: float = TTL,
    ) -> None:
        self.todos, self.calendar, self.transit, self.driving = todos, calendar, transit, driving
        self.jobs, self.routines = jobs, routines
        self.extras = list(extras or [])
        """Feature hooks `(now) -> items` (``Feature.today_items``)."""
        self.week_extras = list(week_extras or [])
        """Feature hooks `(first day, days) -> week items` (``Feature.week_items``)."""
        self.weather = weather
        self._weather: tuple[float, dict[str, Any] | None] | None = None
        self._now = now_fn or (lambda: datetime.now().astimezone())
        self._clock, self.ttl = clock, ttl
        self._cached: tuple[float, dict[str, Any]] | None = None
        self._lock = asyncio.Lock()

    async def get(self, *, force: bool = False) -> dict[str, Any]:
        async with self._lock:
            hit = self._cached
            if hit is not None and not force and self._clock() - hit[0] < self.ttl:
                return hit[1]
            data = await self._build()
            self._cached = (self._clock(), data)
            return data

    async def _build(self) -> dict[str, Any]:
        now = self._now()
        items: list[dict[str, Any]] = []
        week: list[dict[str, Any]] = []
        sources: dict[str, bool] = {}
        # the two network sources run side by side; neither raises (both log and degrade)
        cal_items, weather = await asyncio.gather(self._calendar(now, sources, week), self._forecast())
        items += cal_items
        if self.todos is not None:
            try:
                week += week_todo_items(self.todos.list("open"), now)
            except Exception:
                log.exception("today: week todos unavailable")
        first = now.date() + timedelta(1)
        for hook in self.week_extras:
            try:
                week += hook(first, WEEK_DAYS)
            except Exception:
                log.exception("today: feature week items unavailable")
        focus: dict[str, Any] = {"focus": [], "more": 0}
        if self.todos is not None:
            try:
                focus = focus_block(self.todos.list("open"), now)
            except Exception:
                log.exception("today: focus todos unavailable")
        slipped: dict[str, Any] = {"count": 0, "items": []}
        if self.todos is not None:
            try:
                slipped = slipped_block(self.todos.list("open"), now)
            except Exception:
                log.exception("today: slipped todos unavailable")
        for name, src, fn in (
            ("todos", self.todos, lambda: todo_items(self.todos.list("open"), now)),
            ("jobs", self.jobs, lambda: job_items(self.jobs.list(limit=JOB_LOOKBACK), now)),
            ("routines", self.routines, lambda: routine_items(self.routines, now)),
        ):
            sources[name] = False
            if src is None:
                continue
            try:
                items += fn()
                sources[name] = True
            except Exception:
                log.exception("today: %s unavailable", name)
        for extra in self.extras:
            try:
                items += extra(now)
            except Exception:
                log.exception("today: feature items unavailable")
        return {
            "generated": now.isoformat(),
            "date": now.date().isoformat(),
            "focus": focus["focus"],
            "more": focus["more"],
            "slipped": slipped,
            "items": sort_items(items),
            "week": sort_week(week),
            "weather": weather,
            "sources": sources,
        }

    async def _forecast(self) -> dict[str, Any] | None:
        """Today's weather, cached for ``WEATHER_TTL`` (a failure too: no retry storm while offline)."""
        if self.weather is None:
            return None
        hit = self._weather
        if hit is not None and self._clock() - hit[0] < WEATHER_TTL:
            return hit[1]
        try:
            w = await self.weather()
        except Exception as e:
            log.warning("today: weather unavailable: %s", type(e).__name__)
            w = None
        self._weather = (self._clock(), w)
        return w

    async def _calendar(
        self, now: datetime, sources: dict[str, bool], week: list[dict[str, Any]] | None = None
    ) -> list[dict[str, Any]]:
        cal = self.calendar
        sources["calendar"] = False
        if cal is None or not getattr(getattr(cal, "tokens", None), "available", lambda: True)():
            return []
        try:
            start = now.replace(hour=0, minute=0, second=0, microsecond=0)
            events = await cal.events(start, start + timedelta(days=1 + WEEK_DAYS))
        except Exception as e:
            log.warning("today: calendar unavailable: %s", type(e).__name__)
            return []
        sources["calendar"] = True
        if week is not None:
            week += week_event_items(events, now)
        items = event_items(events, now)
        located = sorted(
            (
                e
                for e in events
                if isinstance(e.start, datetime)
                and (getattr(e, "location", "") or "").strip()
                and _start(e, now) > now
                and _start(e, now).date() == now.date()
            ),
            key=lambda e: _start(e, now),
        )
        for e in located[:LEAVE_BY_EVENTS]:  # one after the other: the transit plans share one stored dict
            if row := await self._leave_row(e, now):
                items.append(row)
        return items

    async def _leave_row(self, event: Any, now: datetime) -> dict[str, Any] | None:
        if self.transit is not None:
            try:
                trip = await self.transit.trip_for_event(event)
            except Exception as e:
                log.warning("today: transit unavailable: %s", type(e).__name__)
                trip = None
            if trip is not None and (row := trip_item(event, trip, now)):
                return row
        if self.driving is not None:
            try:
                line = await self.driving.event_line(event)
            except Exception as e:
                log.warning("today: driving unavailable: %s", type(e).__name__)
                line = None
            if line:
                return car_item(event, line, now)
        return None
