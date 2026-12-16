"""Weekly to-do review (opt-in): slipped items, Inbox items and the oldest open ones, as one short message
with reschedule / keep / archive buttons. A template, no model call; German or English."""

from __future__ import annotations

from datetime import datetime

from ..todos.format import is_slipped
from ..todos.store import Todo, TodoStore
from .brief import Action

OLDEST = 3
TEXTS = {
    "en": {
        "title": "Weekly to-do review",
        "slipped": "Slipped (3+ days late): {n}",
        "inbox": "To confirm (from mail, trips, birthdays): {n}",
        "oldest": "Oldest open: {n}",
        "none": "Nothing to review this week.",
        "more": "+{n} more",
        "buttons": {
            "tomorrow": "Tomorrow",
            "next week": "Next week",
            "someday": "Someday",
            "drop": "Drop",
            "keep": "Keep",
            "skip": "Skip",
            "archive": "Archive",
        },
    },
    "de": {
        "title": "Wochenrueckblick Aufgaben",
        "slipped": "Liegengeblieben (3+ Tage ueberfaellig): {n}",
        "inbox": "Zu bestaetigen (aus Mail, Reisen, Geburtstagen): {n}",
        "oldest": "Aelteste offene: {n}",
        "none": "Diese Woche gibt es nichts zu pruefen.",
        "more": "+{n} weitere",
        "buttons": {
            "tomorrow": "Morgen",
            "next week": "Naechste Woche",
            "someday": "Irgendwann",
            "drop": "Verwerfen",
            "keep": "Behalten",
            "skip": "Weg damit",
            "archive": "Archivieren",
        },
    },
}


def _names(rows: list[Todo], more: str, limit: int = 3) -> str:
    out = "; ".join(t.text[:50] for t in rows[:limit])
    return out + (f" ({more.format(n=len(rows) - limit)})" if len(rows) > limit else "")


def compose_review(store: TodoStore, now: datetime, lang: str = "de") -> tuple[str, list[Action]] | None:
    """`(text, actions)`, or None when there is nothing to review."""
    x = TEXTS.get(lang, TEXTS["en"])
    b = x["buttons"]
    open_ = store.list("open")
    slipped = sorted((t for t in open_ if is_slipped(t, now)), key=lambda t: t.due or "")
    inbox = store.list(inbox=True)
    slipped_ids = {t.id for t in slipped}
    oldest = sorted((t for t in open_ if t.id not in slipped_ids), key=lambda t: t.created_at or "")[:OLDEST]
    if not (slipped or inbox or oldest):
        return None
    lines = [x["title"]]
    actions: list[Action] = []
    if slipped:
        lines.append(f"{x['slipped'].format(n=len(slipped))}: {_names(slipped, x['more'])}")
        t = slipped[0]
        tag = t.text[:22]
        for when in ("tomorrow", "next week", "someday"):
            actions.append(Action(f"{b[when]}: {tag}", "todo_move", {"id": t.id, "when": when}))
        actions.append(Action(f"{b['drop']}: {tag}", "todo_drop", {"id": t.id}))
    if inbox:
        lines.append(f"{x['inbox'].format(n=len(inbox))}: {_names(inbox, x['more'])}")
        t = inbox[0]
        tag = t.text[:22]
        actions.append(Action(f"{b['keep']}: {tag}", "todo_accept", {"id": t.id}))
        actions.append(Action(f"{b['skip']}: {tag}", "todo_drop", {"id": t.id}))
    if oldest:
        lines.append(f"{x['oldest'].format(n=len(oldest))}: {_names(oldest, x['more'])}")
        t = oldest[0]
        actions.append(Action(f"{b['archive']}: {t.text[:22]}", "todo_drop", {"id": t.id}))
    return "\n".join(lines), actions
