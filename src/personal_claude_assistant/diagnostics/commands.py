"""`/errors [hours]` chat command and the doctor's "Errors" check (no model calls)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from typing import Any

from .redact import hide_personal
from .tracker import ErrorGroup, ErrorStore, _clip

DEFAULT_HOURS = 24


def _when(iso: str, now: datetime) -> str:
    ts = datetime.fromisoformat(iso).astimezone()
    return ts.strftime("%H:%M") if ts.date() == now.date() else ts.strftime("%d.%m. %H:%M")


def format_errors(groups: list[ErrorGroup], hours: float, now: datetime | None = None) -> str:
    now = now or datetime.now().astimezone()
    span = f"{hours:g} h"
    if not groups:
        return f"No errors in the last {span}. ✓"
    total = sum(g.count for g in groups)
    lines = [f"**Errors (last {span})** — {len(groups)} kinds, {total} events"]
    for g in groups:
        msg = _clip(" ".join(hide_personal(g.message).split()), 110)  # posted to chat
        lines.append(f"`#{g.id}` {g.component} ×{g.count} · {_when(g.last_seen, now)} — {msg}")
    return "\n".join(lines)


def parse_hours(arg: str) -> float:
    try:
        h = float(arg.strip().removesuffix("h")) if arg.strip() else DEFAULT_HOURS
    except ValueError:
        return DEFAULT_HOURS
    return min(max(h, 1), 24 * 30)


def errors_command(store: ErrorStore) -> Callable[[Any, str], Awaitable[str]]:
    """Router command handler `(msg, arg) -> reply`; register as `router.commands["errors"]`."""

    async def handle(msg: Any, arg: str) -> str:
        hours = parse_hours(arg)
        now = datetime.now().astimezone()
        return format_errors(store.since(now - timedelta(hours=hours), limit=15), hours, now)

    return handle


async def check_errors(store: ErrorStore, fail_above: int, hours: float = 24) -> Any:
    """Doctor check: ok unless more than `fail_above` errors were logged in the last `hours`."""
    from ..doctor.checks import Check

    groups = store.since(datetime.now().astimezone() - timedelta(hours=hours), limit=1000)
    total = sum(g.count for g in groups)
    detail = f"{total} errors in {len(groups)} kinds since yesterday" if total else "none since yesterday"
    if groups:
        detail += f" (most: {groups[0].component} ×{groups[0].count})"
    return Check("Errors", total <= fail_above, detail, "see /errors" if total > fail_above else "")
