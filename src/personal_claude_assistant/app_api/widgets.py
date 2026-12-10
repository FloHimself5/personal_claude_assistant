"""Compact data for the companion app's home-screen widgets (``GET /api/v1/widgets``).

Three blocks: ``next_up`` (next calendar event + leave-by/delay from the transit service), ``todos`` (top 5
open, overdue first) and ``job_hunt`` (one pipeline line). Every source is optional and degrades to null;
the whole result is cached for ``ttl`` seconds so widget refreshes never hammer calendar/transit APIs."""

from __future__ import annotations

import asyncio
import logging
import time as _time
from collections.abc import Awaitable, Callable
from datetime import date, datetime, timedelta
from typing import Any

from ..context.glance import _start, _upcoming
from ..todos.format import group_todos

log = logging.getLogger(__name__)

TTL = 300.0
MAX_TODOS = 5
TEXT_CHARS = 60

PipelineLine = Callable[[date], Awaitable[str | None]]


def _short(text: str, n: int = TEXT_CHARS) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= n else text[: n - 1] + "…"


def _hm(dt: datetime | None, now: datetime) -> str | None:
    return dt.astimezone(now.tzinfo).strftime("%H:%M") if dt is not None else None


def _day(d: date, now: datetime) -> str:
    delta = (d - now.date()).days
    return "today" if delta == 0 else "tomorrow" if delta == 1 else f"{d:%a %d.%m.}"


def next_event(events: list[Any], now: datetime) -> Any | None:
    """Next timed event that hasn't ended; an all-day event of today only when no timed one is left."""
    upcoming = sorted((e for e in events if _upcoming(e, now)), key=lambda e: _start(e, now))
    timed = [e for e in upcoming if isinstance(e.start, datetime)]
    if timed:
        return timed[0]
    return upcoming[0] if upcoming else None


def next_up_block(event: Any | None, trip: Any | None, now: datetime) -> dict[str, Any] | None:
    if event is None:
        return None
    all_day = not isinstance(event.start, datetime)
    start = _start(event, now)
    out: dict[str, Any] = {
        "title": _short(event.title or "event"),
        "start": start.isoformat(),
        "day": _day(start.date(), now),
        "time": None if all_day else start.strftime("%H:%M"),
        "all_day": all_day,
        "location": _short(getattr(event, "location", "") or "", 40),
        "leave_by": None,
        "ride": None,
        "delay_min": None,
        "cancelled": False,
    }
    if trip is not None:
        out["leave_by"] = _hm(trip.dt("leave_by"), now)
        out["ride"] = _short(f"{trip.line} {_hm(trip.dt('ride_departure'), now) or ''}".strip(), 40) or "walk"
        out["delay_min"] = trip.delay_min if trip.delay_min and trip.delay_min > 0 else None
        out["cancelled"] = bool(trip.cancelled)
    return out


def todos_block(todos: list[Any], now: datetime, limit: int = MAX_TODOS) -> dict[str, Any]:
    groups = group_todos(todos, now)
    ordered = [(g, t) for g, ts in groups.items() for t in ts]
    items = [
        {"id": t.id, "text": _short(t.text), "due": t.due, "overdue": g == "Overdue", "today": g == "Today"}
        for g, t in ordered[:limit]
    ]
    return {"items": items, "open": len(todos), "overdue": len(groups["Overdue"])}


class WidgetFeed:
    """Builds and caches the widget JSON. Sources: todos (TodoStore), calendar (GoogleCalendarClient-like:
    ``events(start, end)``), transit (``TransitService.trip_for_event``), job_hunt (async line by date)."""

    def __init__(
        self,
        todos: Any,
        *,
        calendar: Any | None = None,
        transit: Any | None = None,
        job_hunt: PipelineLine | None = None,
        now_fn: Callable[[], datetime] | None = None,
        clock: Callable[[], float] = _time.monotonic,
        ttl: float = TTL,
    ) -> None:
        self.todos, self.calendar, self.transit, self.job_hunt = todos, calendar, transit, job_hunt
        self._now = now_fn or (lambda: datetime.now().astimezone())
        self._clock, self.ttl = clock, ttl
        self._cached: tuple[float, dict[str, Any]] | None = None
        self._lock = asyncio.Lock()

    def invalidate(self) -> None:
        self._cached = None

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
        next_up, job = await asyncio.gather(self._next_up(now), self._job_line(now))
        try:
            todos = todos_block(self.todos.list("open"), now)
        except Exception:
            log.exception("widgets: todos unavailable")
            todos = None
        return {"generated": now.isoformat(), "next_up": next_up, "todos": todos, "job_hunt": job}

    async def _next_up(self, now: datetime) -> dict[str, Any] | None:
        cal = self.calendar
        if cal is None or not getattr(getattr(cal, "tokens", None), "available", lambda: True)():
            return None
        try:
            start = now.replace(hour=0, minute=0, second=0, microsecond=0)
            event = next_event(await cal.events(start, start + timedelta(days=2)), now)
        except Exception as e:
            log.warning("widgets: calendar unavailable: %s", type(e).__name__)
            return None
        trip = None
        if event is not None and self.transit is not None:
            trip = await self.transit.trip_for_event(event)
        return next_up_block(event, trip, now)

    async def _job_line(self, now: datetime) -> dict[str, Any] | None:
        if self.job_hunt is None:
            return None
        try:
            line = await self.job_hunt(now.date())
        except Exception:
            log.exception("widgets: job hunt line unavailable")
            return None
        return {"line": _short(line.removeprefix("job hunt: "), 120)} if line else None


def pipeline_line(registry: dict[str, Any], refs: list[str]) -> PipelineLine | None:
    """Job-hunt line from ``routines.exports_facts``: the briefing line, else bucket counts; None = off."""
    if not refs or not registry:
        return None
    from ..routines import pipeline

    async def line(today: date) -> str | None:
        p = await asyncio.to_thread(pipeline.load, registry, refs)
        if p is None or p.empty:
            return None
        if text := pipeline.briefing_line(p, today):
            return text
        c = pipeline.counts(p)
        parts = [f"{c[b]} {b}" for b in pipeline.BUCKETS if c.get(b)]
        return " · ".join(parts) or None

    return line
