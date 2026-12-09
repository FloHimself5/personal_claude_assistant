"""Compact agenda text: `09:00–10:00 Title (Calendar)`, all-day events first."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta

from .client import Event


def _d(x: datetime | date) -> date:
    return x.date() if isinstance(x, datetime) else x


def on_day(e: Event, day: date) -> bool:
    if _d(e.start) == day:
        return True
    if isinstance(e.start, datetime) and isinstance(e.end, datetime):
        midnight = datetime.combine(day, time(), e.start.tzinfo)
        return e.start < midnight < e.end
    return _d(e.start) <= day < _d(e.end)


def line(e: Event, *, ids: bool = False, cal: bool = True, day: date | None = None) -> str:
    if e.all_day:
        last = _d(e.end) - timedelta(days=1)
        when = "all day" if last <= _d(e.start) else f"all day until {last:%d.%m.}"
    else:
        assert isinstance(e.start, datetime) and isinstance(e.end, datetime)
        s = e.start.strftime("%H:%M") if day is None or e.start.date() == day else "…"
        end = e.end.strftime("%H:%M") if day is None or e.end.date() == day else "…"
        when = f"{s}–{end}"
    text = f"{when} {e.title}"
    if cal:
        text += f" ({e.calendar})"
    if ids and e.location:
        text += f" @ {e.location}"
    if ids:
        text += f" [{e.id}]"
    return text


def day_lines(events: list[Event], day: date, **kw: bool) -> list[str]:
    """Lines for one day: all-day first, then by start (input sorted by start)."""
    todays = [e for e in events if on_day(e, day)]
    return [line(e, day=day, **kw) for e in sorted(todays, key=lambda e: not e.all_day)]


def agenda(events: list[Event], start: date, end: date, *, ids: bool = False) -> str:
    """Days start..end (inclusive) with their events; empty days skipped."""
    out: list[str] = []
    d = start
    while d <= end:
        lines = day_lines(events, d, ids=ids)
        if lines:
            out.append(f"{d:%a %d.%m.}")
            out.extend(f"  {x}" for x in lines)
        d += timedelta(days=1)
    return "\n".join(out) or "No events."
