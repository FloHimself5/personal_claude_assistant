"""Weekly-review line for the admin: notes other household members added to the shared ideas file."""

from __future__ import annotations

from datetime import datetime, timedelta

from .store import Idea

ANNOYANCE = "annoyance"


def weekly_digest(ideas: list[Idea], me: str, now: datetime, days: int = 7) -> str:
    """'New notes this week: Sam 3 (1 annoyance), you 2' or "" when nobody else wrote anything.

    Legacy entries (no author) are not counted; the admin's own notes appear only as `you`, as context
    next to others' notes."""
    since = (now - timedelta(days=days)).strftime("%Y-%m-%d %H:%M")
    mine = me.casefold()
    per: dict[str, list[int]] = {}
    own = 0
    for i in ideas:
        if i.ts < since or not i.by:
            continue
        if i.by.casefold() == mine:
            own += 1
            continue
        row = per.setdefault(i.by, [0, 0])
        row[0] += 1
        row[1] += ANNOYANCE in i.tags
    if not per:
        return ""
    parts = [
        f"{name} {total}" + (f" ({ann} annoyance{'s' if ann != 1 else ''})" if ann else "")
        for name, (total, ann) in per.items()
    ]
    if own:
        parts.append(f"you {own}")
    return "New notes this week: " + ", ".join(parts)
