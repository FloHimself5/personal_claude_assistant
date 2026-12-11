"""What a user sees when a system notice of their instance goes to the admin (R10).

Error notes (`tracker.note_text`) start with the component (``⚠️ calendar_g: …``). When that component is a
feature the user uses, they get one plain line ("Calendar is not working right now. Alex has been told.");
pure server faults that hit the chat say "Jarvis is being fixed"; everything else stays with the admin."""

from __future__ import annotations

FEATURES = {
    "calendar_g": "Calendar",
    "connections": "A connection",
    "driving": "Driving times",
    "expenses": "Expenses",
    "health": "Health data",
    "kitchen": "The kitchen",
    "library": "Files",
    "location": "Location",
    "mail_listener": "Mail",
    "media": "Voice and photos",
    "portfolio": "The portfolio",
    "reminders": "Reminders",
    "routines": "The briefing",
    "smarthome": "The lights",
    "spotify": "Music",
    "todos": "Todos",
    "transit": "Transit",
    "warnings": "Weather warnings",
}
"""Error component -> how the user knows that feature."""

SERVER_FAULTS = frozenset({"core", "channels", "app_api"})
"""Components whose errors hit the chat itself."""


def component_of_note(text: str) -> str:
    """``⚠️ calendar_g: token expired (×6) · error #3`` -> ``calendar_g`` ("" when not an error note)."""
    head, sep, _ = text.removeprefix("⚠️").strip().partition(":")
    return head.strip() if sep and " " not in head.strip() else ""


def user_text(note: str, admin: str) -> str:
    """The user's plain line for an error note routed to the admin ("" = tell the user nothing)."""
    who = admin or "The admin"
    comp = component_of_note(note)
    if comp in FEATURES:
        return f"{FEATURES[comp]} is not working right now. {who} has been told."
    if comp in SERVER_FAULTS:
        return f"Jarvis is being fixed. {who} has been told."
    return ""
