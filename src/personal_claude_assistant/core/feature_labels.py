"""Plain labels and areas for the registered features, shared by the admin console and the chat overview
(overview/). EN labels; `feature_label(name, lang)` and `group_label(group, lang)` add German."""

from __future__ import annotations

# The six "spaces" shared with the Android Apps tab (ui/Spaces.kt), plus System for infrastructure.
FEATURE_GROUPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Household", ("kitchen", "mealplan", "lists", "expenses", "lidl", "smarthome", "smarthome_auto", "plugs",
                   "smarthome_groups", "smarthome_glide", "recipe_drafts", "reminders", "care",
                   "routines_care", "routines", "kiosk_wake", "kiosk_rooms", "kiosk_ring",
                   "wall_todos", "party")),
    ("Papers", ("library", "files", "vault", "mail_listener", "mail_triage", "mail_auto", "paperwork",
                "contracts")),
    ("Us & people", ("us", "birthdays", "messages", "calendar", "jokes", "household")),
    ("Me", ("health", "health_weekly", "checkups", "workouts", "learning", "learned", "interests", "notes",
            "ideas", "memo", "capture", "todos_upkeep", "spotify", "media", "tts")),
    ("On the go", ("driving", "commute", "location", "transit", "parking", "travel_auto", "warnings")),
    ("Jarvis", ("delegation", "inbox", "autonomy", "overview", "context", "credits", "fastpath",
                "usersettings", "nightshift", "feedback", "regression", "claude_login", "dashboard",
                "admin_console", "devbridge", "connections", "device_actions", "findphone", "app", "notify",
                "notifications", "discord_board", "desktop", "instance")),
    ("System", ("security", "backup", "power", "logging", "debugger", "doctor", "connectivity", "diagnostics",
                "usage", "update_canary")),
)  # fmt: skip
FEATURE_LABELS = {
    "routines": "Morning briefing", "kitchen": "Kitchen and shopping", "mealplan": "Meal plan",
    "smarthome": "Smart home", "plugs": "Smart plugs", "kiosk_wake": "Kiosk wake word",
    "kiosk_rooms": "Kiosk room pictures", "kiosk_ring": "Find a phone at the kiosk",
    "wall_todos": "To-dos on the kiosk",
    "transit": "Public transport", "driving": "Driving times",
    "mail_listener": "Mail listener", "mail_triage": "Mail triage", "tts": "Voice replies",
    "discord_board": "Discord board", "device_actions": "Phone actions", "health_weekly": "Weekly health",
    "usersettings": "Settings from chat", "nightshift": "Night shift", "claude_login": "Claude login",
    "update_canary": "Update canary", "admin_console": "Admin console", "warnings": "Weather warnings",
    "lidl": "Lidl receipts", "us": "Shared space", "app": "Phone app", "delegation": "Sub-agents",
    "context": "Day facts", "devbridge": "Developer inbox", "credits": "Credits",
    "fastpath": "Fast path", "notify": "Web push", "findphone": "Find my phone",
    "todos_upkeep": "To-do upkeep", "power": "Power and outages", "party": "Party lights",
    "smarthome_glide": "Colour glide",
}  # fmt: skip
GROUP_ORDER = [g for g, _ in FEATURE_GROUPS] + ["Plugins", "Other"]


def feature_group(name: str) -> str:
    if name.startswith("plugins."):
        return "Plugins"
    return next((g for g, names in FEATURE_GROUPS if name in names), "Other")


GROUP_DE = {
    "Household": "Haushalt", "Papers": "Papiere", "Us & people": "Wir & Leute", "Me": "Ich",
    "On the go": "Unterwegs", "Jarvis": "Jarvis", "System": "System", "Plugins": "Plugins",
    "Other": "Sonstiges",
}  # fmt: skip
LABELS_DE = {
    "routines": "Morgenbriefing", "kitchen": "Küche und Einkauf", "mealplan": "Essensplan",
    "smarthome": "Smart Home", "plugs": "Smarte Steckdosen", "kiosk_wake": "Kiosk-Weckwort",
    "kiosk_rooms": "Kiosk-Raumbilder", "kiosk_ring": "Handy finden am Kiosk",
    "wall_todos": "Aufgaben am Kiosk",
    "transit": "Nahverkehr", "driving": "Fahrzeiten", "reminders": "Erinnerungen",
    "mail_listener": "Mail-Überwachung", "mail_triage": "Mail-Sortierung", "tts": "Sprachantworten",
    "device_actions": "Handy-Aktionen", "findphone": "Handy finden",
    "health_weekly": "Wochen-Gesundheit", "health": "Gesundheit",
    "usersettings": "Einstellungen per Chat", "nightshift": "Nachtschicht", "warnings": "Wetterwarnungen",
    "lidl": "Lidl-Kassenbons", "us": "Gemeinsamer Bereich", "app": "Handy-App", "delegation": "Sub-Agenten",
    "context": "Tagesfakten", "devbridge": "Entwickler-Postfach", "location": "Standort",
    "calendar": "Kalender", "notes": "Notizen", "power": "Strom und Ausfälle",
    "lists": "Listen", "workouts": "Training", "birthdays": "Geburtstage", "expenses": "Ausgaben",
    "contracts": "Verträge", "paperwork": "Papierkram", "learning": "Sprachenlernen", "jokes": "Witze",
    "backup": "Backup", "security": "Sicherheit", "autonomy": "Automatik", "overview": "Übersicht",
    "party": "Partylicht", "smarthome_glide": "Farbverlauf",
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
