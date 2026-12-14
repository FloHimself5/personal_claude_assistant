"""Pure formatting of the per-turn `[glance: …]` block: open todos and the next calendar events.

Lets Jarvis answer ordinary questions without a todo/calendar tool round trip."""

from __future__ import annotations

from datetime import date, datetime, time
from typing import Any

from ..util.text import short

_NO_BRACKETS = str.maketrans("[]", "()")


def _short(text: Any, n: int) -> str:
    """Cut to n, without square brackets: a title written by someone else (a calendar invitation) must not
    close the `[glance: …]` block and continue as if it were the user's own text."""
    return short(str(text or "").translate(_NO_BRACKETS), n)


MAX_TODOS = 5
MAX_EVENTS = 2
MAX_CHARS = 400
TODO_CHARS = 40
EVENT_CHARS = 30


def _due(due: str, now: datetime) -> str:
    try:
        when = datetime.strptime(due, "%Y-%m-%d %H:%M") if " " in due else datetime.strptime(due, "%Y-%m-%d")
    except ValueError:
        return due
    d = when.date()
    day = "today" if d == now.date() else "tomorrow" if (d - now.date()).days == 1 else f"{d:%d.%m.}"
    if d < now.date():
        day = f"overdue {d:%d.%m.}"
    return f"{day} {when:%H:%M}" if " " in due else day


def todo_part(todos: list[Any], now: datetime, limit: int = MAX_TODOS) -> str:
    items = []
    for t in todos[:limit]:
        s = _short(t.text, TODO_CHARS)
        items.append(f"{s} (due {_due(t.due, now)})" if t.due else s)
    more = len(todos) - limit
    if more > 0:
        items.append(f"+{more} more")
    return "todos: " + "; ".join(items) if items else ""


def _start(e: Any, now: datetime) -> datetime:
    s = e.start
    if isinstance(s, datetime):
        return _local(s, now)
    return datetime.combine(s, time.min, now.tzinfo)


def _local(dt: datetime, now: datetime) -> datetime:
    return dt.astimezone(now.tzinfo) if now.tzinfo and dt.tzinfo else dt


def _upcoming(e: Any, now: datetime) -> bool:
    """Not over yet: timed events still running or ahead, all-day events from today on."""
    if isinstance(e.start, datetime):
        end = e.end if isinstance(e.end, datetime) else e.start
        return _local(end, now) > now
    return isinstance(e.start, date) and e.start >= now.date()


def event_part(events: list[Any], now: datetime) -> str:
    seen: set[str] = set()
    items = []
    for e in sorted((e for e in events if _upcoming(e, now)), key=lambda e: _start(e, now)):
        if e.id in seen:
            continue
        seen.add(e.id)
        start = _start(e, now)
        day = "today" if start.date() == now.date() else "tomorrow"
        when = f"{day} {start:%H:%M}" if isinstance(e.start, datetime) else f"{day} all-day"
        items.append(f"{_short(e.title or 'event', EVENT_CHARS)} {when}")
        if len(items) == MAX_EVENTS:
            break
    return "next: " + "; ".join(items) if items else ""


def format_glance(now: datetime, todos: list[Any], events: list[Any], place: str | None = None) -> str | None:
    """`[glance: at home | todos: …; next: …]`, parts omitted when empty, None when nothing; ≤ MAX_CHARS."""
    nxt = event_part(events, now)
    at = f"at {_short(place, 25)}" if place else ""
    for limit in range(MAX_TODOS, -1, -1):  # drop todos (counted as "+n more") until it fits
        body = " | ".join(p for p in (at, todo_part(todos, now, limit), nxt) if p)
        if len(body) + 10 <= MAX_CHARS:
            break
    return f"[glance: {body}]" if body else None
