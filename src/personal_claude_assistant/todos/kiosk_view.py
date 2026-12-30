"""The wall kiosk's to-do selection: household-safe, due today or overdue, short and few.

Never shown: archived or snoozed rows (the store's default view), Inbox items, automation-created items,
private-tagged ones, notes / ideas / tests / errors and bills. Slipped items (see `is_slipped`) are not
listed with the rest: they come back as a count plus a few titles for a collapsed section."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from .format import group_todos, is_slipped
from .store import AUTOMATION_SOURCES, INBOX_SOURCES, SLIP_DAYS, Todo

TILE_MAX = 3
PANEL_MAX = 7
SLIPPED_MAX = 5
TITLE_CHARS = 60
HIDDEN_KINDS = ("note", "idea", "test", "error", "bill")
PRIVATE_PROJECTS = ("private", "privat", "personal", "persoenlich")


def short_title(text: str, limit: int = TITLE_CHARS) -> str:
    one = " ".join(text.split())
    return one if len(one) <= limit else one[: limit - 1].rstrip() + "…"


def household_safe(t: Todo) -> bool:
    if t.status != "open" or t.archived_at is not None:
        return False
    if t.source in AUTOMATION_SOURCES or t.source in INBOX_SOURCES:
        return False
    if t.kind in HIDDEN_KINDS:
        return False
    return (t.project or "").strip().lower() not in PRIVATE_PROJECTS


def select(rows: list[Todo], now: datetime) -> tuple[list[Todo], list[Todo]]:
    """(due today or overdue, slipped) of the household-safe ones, each in the order they are shown."""
    groups = group_todos([t for t in rows if household_safe(t)], now)
    slipped = [t for t in groups["Overdue"] if is_slipped(t, now)]
    ids = {t.id for t in slipped}
    return [t for t in [*groups["Overdue"], *groups["Today"]] if t.id not in ids], slipped


def kiosk_todos(rows: list[Todo], now: datetime) -> dict[str, Any]:
    """`{items (<= 7, overdue first), today, slipped, slipped_items}`; `today` counts every eligible item
    due today or overdue, so `today` = the listed ones + `more`; the slipped ones are in neither."""
    due, slipped = select(rows, now)
    overdue_ids = {t.id for t in group_todos(due, now)["Overdue"]}
    items = [
        {
            "id": t.id,
            "text": short_title(t.text),
            "done": False,
            "overdue": t.id in overdue_ids,
            "today": t.id not in overdue_ids,
        }
        for t in due[:PANEL_MAX]
    ]
    return {
        "items": items,
        "open": len(due),
        "today": len(due),
        "more": max(0, len(due) - PANEL_MAX),
        "slipped": len(slipped),
        "slipped_items": [short_title(t.text) for t in slipped[:SLIPPED_MAX]],
        "kiosk": True,
    }


def kiosk_todos_text(rows: list[Todo], now: datetime) -> str:
    """What a kiosk may say: the rows of its screen; the counts cover household-safe items only. Slipped ones
    are a count without titles, as on the screen until somebody opens them."""
    view = kiosk_todos(rows, now)
    lines = [f"- {i['text']} ({'overdue' if i['overdue'] else 'today'})" for i in view["items"]]
    if not lines:
        lines = ["Nothing due today."]
    if more := view["open"] - len(view["items"]):
        lines.append(f"and {more} more due")
    if view["slipped"]:
        lines.append(f"{view['slipped']} slipped (more than {SLIP_DAYS} days late)")
    return "\n".join(lines)
