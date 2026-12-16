"""Todo formatting: compact tool output and the /todos overview."""

from __future__ import annotations

from datetime import datetime, timedelta

from ..core.interfaces import LIST_COLLAPSED_AFTER, Card, CardRow
from .store import SLIP_DAYS, Todo, parse_due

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
    if t.priority != "none":
        s += f" !{t.priority}"
    if t.project:
        s += f" #{t.project}"
    if t.repeat != "none":
        s += f" [{t.repeat}]"
    if t.kind == "someday":
        s += " [someday]"
    if t.show_from:
        s += f" [hidden until {t.show_from[:10]}]"
    if t.status == "done":
        s += " [done]"
    return s


def format_compact(todos: list[Todo], mark_slipped: bool = False) -> str:
    """One line per todo; `mark_slipped` adds " [slipped]" to open ones more than 3 days overdue."""
    now = datetime.now()
    lines = [_line(t) + (" [slipped]" if mark_slipped and is_slipped(t, now) else "") for t in todos]
    return "\n".join(lines) if lines else "No todos."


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


FOCUS = 3
_PRIO_RANK = {"high": 3, "normal": 2, "low": 1, "none": 0}


def is_overdue(t: Todo, now: datetime) -> bool:
    if not t.due:
        return False
    dt = parse_due(t.due)
    return dt.date() < now.date() or (" " in t.due and dt < now)


def is_slipped(t: Todo, now: datetime, days: int = SLIP_DAYS) -> bool:
    """Open and more than `days` days past its due day. Bills keep their deadline and never slip."""
    if t.status != "open" or not t.due or t.kind == "bill":
        return False
    return (now.date() - parse_due(t.due).date()).days > days


def focus_todos(todos: list[Todo], now: datetime, n: int = FOCUS) -> tuple[list[Todo], int]:
    """The top `n` open todos (overdue > priority > due today > reminder) and how many more are open."""
    now = now.replace(tzinfo=None)
    today = now.date().isoformat()

    def key(t: Todo) -> tuple:
        return (
            not is_overdue(t, now),
            -_PRIO_RANK.get(t.priority, 0),
            not (t.due or "").startswith(today),
            t.remind_at or "9999",
            t.due or "9999",
            t.id,
        )

    ranked = sorted((t for t in todos if t.status == "open"), key=key)
    return ranked[:n], max(0, len(ranked) - n)


def _focus_line(t: Todo, now: datetime) -> str:
    s = f"#{t.id} {t.text}"
    if t.priority == "high":
        s += " !"
    if t.due:
        s += f" ({'overdue ' if is_overdue(t, now) else ''}{_fmt_due(t.due)})"
    if t.project:
        s += f" #{t.project}"
    if t.repeat != "none":
        s += f" [{t.repeat}]"
    return s


def format_card(todos: list[Todo], now: datetime) -> tuple[str, list[Todo]]:
    """Compact chat card: the focus todos plus "and N more". Returns (text, the listed todos)."""
    now = now.replace(tzinfo=None)
    top, more = focus_todos(todos, now)
    if not top:
        return "No open todos.", []
    text = "Focus:\n" + "\n".join(_focus_line(t, now) for t in top)
    return (text + f"\nand {more} more (/todos all)" if more else text), top


def _row_meta(t: Todo, now: datetime) -> str:
    bits = []
    if t.due:
        bits.append(("overdue " if is_overdue(t, now) else "") + _fmt_due(t.due))
    if t.project:
        bits.append(f"#{t.project}")
    if t.repeat != "none":
        bits.append(t.repeat)
    return " · ".join(bits)


def list_card(todos: list[Todo], now: datetime, title: str = "Todos") -> Card | None:
    """Compact list card of all open todos: rows grouped by day, one Done action each, 5 shown + show all."""
    now = now.replace(tzinfo=None)
    rows = [
        CardRow(
            f"#{t.id} {t.text}" + (" !" if t.priority == "high" else ""),
            _row_meta(t, now),
            group=name,
            action=f"todo.done:{t.id}",
        )
        for name, items in group_todos([t for t in todos if t.status == "open"], now).items()
        for t in items
    ]
    if not rows:
        return None
    return Card(title=title, kind="list", rows=rows, collapsed_after=LIST_COLLAPSED_AFTER)
