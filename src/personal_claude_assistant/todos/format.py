"""Todo formatting: compact tool output and the /todos overview."""

from __future__ import annotations

from datetime import datetime, timedelta

from .store import Todo, parse_due

_DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


def _fmt_due(due: str) -> str:
    dt = parse_due(due)
    s = f"{_DAYS[dt.weekday()]} {dt:%d.%m.}"
    return f"{s} {dt:%H:%M}" if " " in due else s


def _line(t: Todo) -> str:
    s = f"#{t.id} {t.text}"
    if t.horizon == "long":
        s += " [long]"
    if t.due:
        s += f" (due {_fmt_due(t.due)})"
    return s


def format_compact(todos: list[Todo]) -> str:
    return "\n".join(_line(t) for t in todos) if todos else "No todos."


GROUPS = ("Overdue", "Today", "Next 7 days", "Later", "No date — short-term", "No date — long-term")


def group_todos(todos: list[Todo], now: datetime) -> dict[str, list[Todo]]:
    now = now.replace(tzinfo=None)
    today = now.date()
    horizon_end = today + timedelta(days=7)
    groups: dict[str, list[Todo]] = {k: [] for k in GROUPS}
    for t in todos:
        if not t.due:
            groups["No date — long-term" if t.horizon == "long" else "No date — short-term"].append(t)
            continue
        dt = parse_due(t.due)
        timed = " " in t.due
        if dt.date() < today or (timed and dt.date() == today and dt < now):
            groups["Overdue"].append(t)
        elif dt.date() == today:
            groups["Today"].append(t)
        elif dt.date() <= horizon_end:
            groups["Next 7 days"].append(t)
        else:
            groups["Later"].append(t)
    return groups


def format_overview(todos: list[Todo], now: datetime) -> str:
    if not todos:
        return "No open todos."
    groups = group_todos(todos, now)
    return "\n\n".join(
        f"**{name}**\n" + "\n".join(_line(t) for t in items) for name, items in groups.items() if items
    )
