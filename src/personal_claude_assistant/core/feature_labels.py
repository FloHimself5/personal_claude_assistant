"""Plain labels and areas for the registered features, shared by the admin console and the chat overview
(overview/). EN labels; `feature_label(name, lang)` and `group_label(group, lang)` add German."""

from __future__ import annotations

FEATURE_GROUPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Daily life", ("routines", "reminders", "kitchen", "mealplan", "lists", "notes", "ideas", "birthdays",
                    "memo", "capture", "learned", "learning", "workouts", "care", "jokes")),
    ("Money and papers", ("expenses", "contracts", "paperwork", "lidl")),
    ("Home and travel", ("smarthome", "transit", "driving", "commute", "location", "parking", "warnings",
                         "spotify")),
    ("Services", ("calendar", "connections", "mail_listener", "mail_triage", "messages", "media", "tts",
                  "library", "files", "notify", "notifications", "app", "discord_board", "desktop",
                  "device_actions", "us")),
    ("Health", ("health", "health_weekly")),
    ("Assistant", ("delegation", "context", "credits", "fastpath", "usersettings", "nightshift", "feedback",
                   "regression", "claude_login")),
    ("System", ("dashboard", "admin_console", "instance", "security", "backup", "logging", "debugger",
                "doctor", "connectivity", "update_canary")),
)  # fmt: skip
FEATURE_LABELS = {
    "routines": "Morning briefing", "kitchen": "Kitchen and shopping", "mealplan": "Meal plan",
    "smarthome": "Smart home", "transit": "Public transport", "driving": "Driving times",
    "mail_listener": "Mail listener", "mail_triage": "Mail triage", "tts": "Voice replies",
    "discord_board": "Discord board", "device_actions": "Phone actions", "health_weekly": "Weekly health",
    "usersettings": "Settings from chat", "nightshift": "Night shift", "claude_login": "Claude login",
    "update_canary": "Update canary", "admin_console": "Admin console", "warnings": "Weather warnings",
    "lidl": "Lidl receipts", "us": "Shared space", "app": "Phone app", "delegation": "Sub-agents",
    "context": "Day facts", "credits": "Credits", "fastpath": "Fast path", "notify": "Web push",
}  # fmt: skip
GROUP_ORDER = [g for g, _ in FEATURE_GROUPS] + ["Plugins", "Other"]


def feature_group(name: str) -> str:
    if name.startswith("plugins."):
        return "Plugins"
    return next((g for g, names in FEATURE_GROUPS if name in names), "Other")


GROUP_DE = {
    "Daily life": "Alltag", "Money and papers": "Geld und Papiere", "Home and travel": "Zuhause und Reisen",
    "Services": "Dienste", "Health": "Gesundheit", "Assistant": "Assistent", "System": "System",
    "Plugins": "Plugins", "Other": "Sonstiges",
}  # fmt: skip
LABELS_DE = {
    "routines": "Morgenbriefing", "kitchen": "Küche und Einkauf", "mealplan": "Essensplan",
    "smarthome": "Smart Home", "transit": "Nahverkehr", "driving": "Fahrzeiten", "reminders": "Erinnerungen",
    "mail_listener": "Mail-Überwachung", "mail_triage": "Mail-Sortierung", "tts": "Sprachantworten",
    "device_actions": "Handy-Aktionen", "health_weekly": "Wochen-Gesundheit", "health": "Gesundheit",
    "usersettings": "Einstellungen per Chat", "nightshift": "Nachtschicht", "warnings": "Wetterwarnungen",
    "lidl": "Lidl-Kassenbons", "us": "Gemeinsamer Bereich", "app": "Handy-App", "delegation": "Sub-Agenten",
    "context": "Tagesfakten", "location": "Standort", "calendar": "Kalender", "notes": "Notizen",
    "lists": "Listen", "workouts": "Training", "birthdays": "Geburtstage", "expenses": "Ausgaben",
    "contracts": "Verträge", "paperwork": "Papierkram", "learning": "Sprachenlernen", "jokes": "Witze",
    "backup": "Backup", "security": "Sicherheit", "autonomy": "Automatik", "overview": "Übersicht",
}  # fmt: skip


def feature_label(name: str, lang: str = "en") -> str:
    if name.startswith("plugins."):
        base = name.split(".", 1)[1].replace("_", " ")
        return f"Plugin: {base}"
    if lang == "de" and name in LABELS_DE:
        return LABELS_DE[name]
    return FEATURE_LABELS.get(name) or name.replace("_", " ").capitalize()


def group_label(group: str, lang: str = "en") -> str:
    return GROUP_DE.get(group, group) if lang == "de" else group
