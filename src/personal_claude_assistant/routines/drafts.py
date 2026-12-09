"""Proactive email drafts: "Draft reply" buttons for the briefing's needs_reply items."""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta
from typing import Any

from ..delegation.report import reply_label

log = logging.getLogger(__name__)

MAX_BUTTONS = 3
LABEL_MAX = 80
DRAFT_MODE = "draft"


def button_label(item: dict[str, str]) -> str:
    text = f"✍️ Draft reply: {reply_label(item)}"
    return text if len(text) <= LABEL_MAX else text[: LABEL_MAX - 1] + "…"


def draft_task(item: dict[str, str], busy: str | None) -> str:
    """Delegate text for one needs_reply item (busy blocks only when the calendar is available)."""
    lines = [
        f"Draft a reply to uid {item['uid']} in the INBOX "
        f"(from {item.get('from', '?')}, subject {item.get('subject', '?')!r}).",
        "Save it with save_draft (reply_to_uid), never send. Follow style.md.",
    ]
    if why := item.get("why"):
        lines.append(f"Why it needs a reply: {why}")
    if busy:
        lines.append(f"Context: the user's busy times (next 7 days; free otherwise): {busy}")
    return "\n".join(lines)


def _d(x: datetime | date) -> date:
    return x.date() if isinstance(x, datetime) else x


async def busy_blocks(calendar: Any, now: datetime, days: int = 7) -> str | None:
    """Compact busy blocks (no titles) from today through `days` days; None without a calendar."""
    if calendar is None:
        return None
    tokens = getattr(calendar, "tokens", None)
    if tokens is not None and not getattr(tokens, "available", lambda: True)():
        return None
    tz = getattr(calendar, "tz", None)
    start = datetime(now.year, now.month, now.day, tzinfo=tz)
    try:
        events = await calendar.events(start, start + timedelta(days=days + 1))
    except Exception as e:
        log.warning("calendar unavailable for draft context: %s", e)
        return None
    by_day: dict[date, list[str]] = {}
    for e in events:
        if e.all_day:
            by_day.setdefault(_d(e.start), []).append("all day")
        else:
            by_day.setdefault(_d(e.start), []).append(f"{e.start:%H:%M}–{e.end:%H:%M}")
    if not by_day:
        return "no appointments"
    return "; ".join(f"{d:%a %d.%m.} {', '.join(v)}" for d, v in sorted(by_day.items()))
