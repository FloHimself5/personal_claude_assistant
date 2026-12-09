"""Pure rendering of the Discord status board (Discord markdown, phone-readable, no I/O)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from ..todos.format import group_todos
from ..todos.store import Todo, parse_due
from ..usage.credits import money
from ..usage.plan import PlanView, WindowView

MAX_CHARS = 1800
BAR_WIDTH = 10
SHORT = {"five_hour": "5h", "seven_day": "7d"}


@dataclass
class TaskLine:
    job_id: str
    agent: str
    task: str
    status: str


@dataclass
class BoardData:
    now: datetime  # timezone-aware local
    started_at: datetime
    plan: PlanView
    cost_today: float = 0.0
    budget: float | None = None
    cache_share: float | None = None
    active: list[TaskLine] = field(default_factory=list)
    last_finished: TaskLine | None = None
    todos: list[Todo] = field(default_factory=list)
    credits: dict | None = None  # usage.credits.estimate() result


def bar(percent: float | None, width: int = BAR_WIDTH) -> str:
    """Text bar like `▰▰▰▱▱▱▱▱▱▱ 31%`; `—` when unknown."""
    if percent is None:
        return "▱" * width + " —"
    p = max(0.0, min(100.0, percent))
    filled = round(p / 100 * width)
    if p > 0 and filled == 0:
        filled = 1
    return "▰" * filled + "▱" * (width - filled) + f" {p:.0f}%"


def short(text: str, n: int = 50) -> str:
    text = " ".join(text.split())
    return text if len(text) <= n else text[: n - 1] + "…"


def fmt_reset(ts: int | None, now: datetime) -> str:
    if ts is None:
        return ""
    dt = datetime.fromtimestamp(ts, now.tzinfo)
    if dt.date() == now.date():
        return f"{dt:%H:%M}"
    return f"{dt:%a %H:%M}"


def fmt_uptime(started: datetime, now: datetime) -> str:
    mins = max(0, int((now - started).total_seconds() // 60))
    if mins < 60:
        return f"{mins}m"
    hours = mins // 60
    return f"{hours // 24}d {hours % 24}h" if hours >= 48 else f"{hours}h"


def _window_line(w: WindowView, now: datetime) -> str:
    label = SHORT.get(w.name, w.label)
    if w.stale_window:
        return f"`{label}` {bar(None)} · window rolled over"
    line = f"`{label}` {bar(w.percent)}"
    reset = fmt_reset(w.resets_at, now)
    return f"{line} · resets {reset}" if reset and w.percent is not None else line


def _plan_section(data: BoardData) -> list[str]:
    out = ["**📊 Plan usage**"]
    if not data.plan.has_data:
        return [*out, "no data yet"]
    out += [_window_line(w, data.now) for w in data.plan.windows]
    as_of = max((w.as_of for w in data.plan.windows if w.as_of), default=None)
    if as_of:
        out.append(f"-# as of {datetime.fromtimestamp(as_of, data.now.tzinfo):%H:%M}")
    out += [f"⚠️ {w}" for w in data.plan.warnings]
    return out


def _today_section(data: BoardData) -> list[str]:
    budget = f" / ${data.budget:.2f} budget" if data.budget else ""
    cache = f" · cache {data.cache_share * 100:.0f}%" if data.cache_share is not None else ""
    out = ["**💸 Today**", f"${data.cost_today:.2f} API-equiv{budget}{cache}"]
    c = data.credits
    if c and (c["topups_total"] > 0 or c["calibration"] or c["using_now"]):
        cur = c["currency"]
        left = (
            f"≈ {money(c['remaining_estimate'], cur)} left"
            if c["topups_total"] or c["calibration"]
            else "in use"
        )
        used = f" (≈ {money(c['spent_estimate'], cur)} used this period)"
        out.append(f"💳 Credits {left}{used}{' · in use now' if c['using_now'] and 'left' in left else ''}")
    return out


def _task_line(t: TaskLine) -> str:
    return f"`{t.job_id}` {t.agent}: {short(t.task, 45)}"


def _tasks_section(data: BoardData) -> list[str]:
    out = ["**🤖 Tasks**"]
    for t in data.active[:5]:
        out.append(f"{'⏳' if t.status == 'waiting' else '▶️'} {_task_line(t)}")
    if len(data.active) > 5:
        out.append(f"+{len(data.active) - 5} more")
    if data.last_finished:
        t = data.last_finished
        icon = {"done": "✅", "failed": "❌", "cancelled": "🚫", "interrupted": "⏸️"}.get(t.status, "•")
        out.append(f"{icon} last: {_task_line(t)}")
    if len(out) == 1:
        out.append("none")
    return out


def _todo_text(t: Todo) -> str:
    due = ""
    if t.due:
        dt = parse_due(t.due)
        due = f" ({dt:%a %d.%m.}{f' {dt:%H:%M}' if ' ' in t.due else ''})"
    return f"{short(t.text, 48)}{due}"


def _todos_section(data: BoardData) -> list[str]:
    out = ["**✅ Todos**"]
    groups = group_todos(data.todos, data.now)
    for name in ("Overdue", "Today"):
        items = groups[name]
        for t in items[:6]:
            out.append(f"{'🔴' if name == 'Overdue' else '🟡'} {_todo_text(t)}")
        if len(items) > 6:
            out.append(f"+{len(items) - 6} more {name.lower()}")
    upcoming = sorted(groups["Next 7 days"] + groups["Later"], key=lambda t: parse_due(t.due or ""))
    out += [f"• {_todo_text(t)}" for t in upcoming[:3]]
    if len(out) == 1:
        out.append("nothing due")
    return out


def render_board(data: BoardData) -> str:
    footer = f"-# updated {data.now:%H:%M} · bot up {fmt_uptime(data.started_at, data.now)}"
    sections = [
        _plan_section(data),
        _today_section(data),
        _tasks_section(data),
        _todos_section(data),
    ]
    text = "\n\n".join("\n".join(s) for s in sections) + "\n\n" + footer
    if len(text) > MAX_CHARS:
        text = text[: MAX_CHARS - len(footer) - 5].rstrip() + "…\n\n" + footer
    return text
