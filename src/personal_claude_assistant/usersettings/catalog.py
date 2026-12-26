# ruff: noqa: E501
"""The settings catalog: every user-facing setting Jarvis knows, with its tier, schema and where it lives.

Tiers:
- ``change``: low risk and reversible; Jarvis changes it at once and answers "set X to Y; undo?".
- ``ask``: Jarvis posts a confirm card first (Yes/No); the change runs on Yes.
- ``refer``: security- or privacy-relevant (permissions, pairing, accounts, location sharing, admin
  settings); Jarvis never changes it and only says where it is (deep link in the app, path on Discord).

Sides: ``app`` settings live on the phone (SharedPreferences) and change through the ``settings.set`` phone
command; ``server`` settings change live (``store`` = tts / notice) or through the per-instance overlay
``admin.overrides.yaml`` (``store`` = overlay; a restart applies them). ``admin_only`` settings are referred
to the admin on a user-role instance. Pure data and validation, no I/O (tests import it directly)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Literal

Tier = Literal["change", "ask", "refer"]
Side = Literal["app", "server"]
Kind = Literal["bool", "choice", "time", "times", "window", "number", "int", "none"]
Store = Literal["app", "tts", "notice", "overlay", "none"]

DEEP_LINK = "jarvis://open/"
ARROW = " → "
_HHMM = re.compile(r"^([01]?\d|2[0-3])[:.h]([0-5]\d)$")


@dataclass(frozen=True)
class Setting:
    key: str
    side: Side
    tier: Tier
    en: str
    de: str
    page: str
    """App deep-link target ``<page>[/<section>]`` (More page ids, ``connections/<card>``)."""
    path_en: tuple[str, ...]
    path_de: tuple[str, ...]
    kind: Kind = "bool"
    choices: tuple[str, ...] = ()
    lo: float = 0
    hi: float = 0
    store: Store = "none"
    target: str = ""
    """Overlay: the dotted config key; app: the phone's key (default: ``key``)."""
    admin_only: bool = False
    restart: bool = False
    feature: str = ""
    """Server feature this needs (name in the active features); "" = always."""
    words: tuple[str, ...] = field(default=())
    """Extra words (EN/DE) for matching a free-text name to this setting."""
    reason: str = ""
    """Why it is refer-only (shown with the pointer)."""

    def label(self, lang: str = "en") -> str:
        return self.de if lang == "de" else self.en

    @property
    def link(self) -> str:
        return DEEP_LINK + self.page

    def path(self, lang: str = "en") -> str:
        return ARROW.join(self.path_de if lang == "de" else self.path_en)


# Path prefixes (app navigation names, EN/DE as in strings.xml)
_S_EN, _S_DE = ("More", "Settings"), ("Mehr", "Einstellungen")
_NOTIF = (*_S_EN, "Notifications"), (*_S_DE, "Benachrichtigungen")
_APPEAR = (*_S_EN, "Appearance"), (*_S_DE, "Darstellung")
_CONN = (*_S_EN, "Connections"), (*_S_DE, "Verbindungen")
_HEALTH = ("More", "Health"), ("Mehr", "Gesundheit")
_SERVER = ("More", "System", "Instances"), ("Mehr", "System", "Instanzen")


def _p(base: tuple[tuple[str, ...], tuple[str, ...]], en: str = "", de: str = "") -> dict[str, Any]:
    pe, pd = base
    return {"path_en": (*pe, en) if en else pe, "path_de": (*pd, de) if de else pd}


FASTPATH_INTENTS = (
    "lights", "shopping", "timers", "reminders", "stock", "calendar", "notes", "lists", "workouts", "settings",
)  # fmt: skip
TOGGLE_FEATURES = {
    "jokes": ("Jokes", "Witze"),
    "learning": ("Language learning", "Sprachenlernen"),
    "notes": ("Notes", "Notizen"),
    "lists": ("Lists", "Listen"),
    "workouts": ("Workout tracking", "Training"),
    "birthdays": ("Birthday reminders", "Geburtstagserinnerungen"),
    "paperwork": ("Paperwork scanner", "Papierkram"),
    "expenses": ("Shared expenses", "Ausgaben"),
}
"""Features an admin may switch on/off from chat (asked first; on a user instance: refer to the admin)."""

_SETTINGS: list[Setting] = [
    # ---- app (phone) ----------------------------------------------------------------------------
    Setting("voice.autoplay", "app", "change", "Auto-play spoken replies", "Gesprochene Antworten automatisch abspielen",
            "notifications/voice", **_p(_NOTIF, "Auto-play spoken replies", "Gesprochene Antworten automatisch abspielen"),
            store="app", words=("autoplay", "auto play", "vorlesen", "abspielen")),
    Setting("wake.brief", "app", "change", "Morning brief on wake-up", "Morgenbriefing beim Aufwachen",
            "notifications/wake", **_p(_NOTIF, "Morning brief on wake-up", "Morgenbriefing beim Aufwachen"),
            store="app", words=("wake", "aufwachen", "wake-up")),
    Setting("theme.mode", "app", "change", "Look (dark = always dark, system = like the phone)", "Aussehen (dark = immer dunkel, system = wie das Telefon)",
            "appearance/theme", **_p(_APPEAR, "Look", "Aussehen"), kind="choice", choices=("system", "light", "dark"), store="app",
            words=("dark mode", "light mode", "dunkelmodus", "dunkler modus", "heller modus", "theme", "design", "look", "aussehen")),
    Setting("theme.accent", "app", "change", "Accent colour", "Akzentfarbe", "appearance/accent",
            **_p(_APPEAR, "Accent", "Akzent"), kind="choice",
            choices=("instance", "blue", "pink", "green", "purple", "orange", "teal"), store="app",
            words=("accent", "colour", "color", "farbe", "palette")),
    Setting("map.style", "app", "change", "Map style", "Kartenstil", "map_style",
            path_en=(*_S_EN, "Map style"), path_de=(*_S_DE, "Kartenstil"), kind="choice",
            choices=("auto", "osm", "classic", "dark", "hot", "topo"), store="app", words=("map", "karte")),
    Setting("app.language", "app", "ask", "App language", "App-Sprache", "language",
            path_en=(*_S_EN, "Language"), path_de=(*_S_DE, "Sprache"), kind="choice", choices=("en", "de"),
            store="app", words=("language", "sprache", "english", "deutsch", "englisch", "german")),
    Setting("updates.notify", "app", "change", "Notify about app updates", "Über App-Updates benachrichtigen",
            "update", path_en=("More", "App update"), path_de=("Mehr", "App-Update"), store="app",
            words=("update", "updates")),
    Setting("health.write_workouts", "app", "ask", "Write workouts to Health Connect",
            "Trainings in Health Connect schreiben", "health/training", **_p(_HEALTH, "Training", "Training"),
            store="app", words=("health connect",)),
    Setting("ring.allow_others", "app", "refer", "Let others ring my phone", "Andere dürfen mein Handy klingeln lassen",
            "notifications/ring", **_p(_NOTIF, "Let others ring my phone", "Andere dürfen mein Handy klingeln lassen"),
            reason="it decides who may make your phone ring; only you should switch it on", words=("ring", "klingeln")),
    Setting("notifications.background", "app", "refer", "Background connection", "Hintergrundverbindung",
            "notifications/background", **_p(_NOTIF, "Background connection", "Hintergrundverbindung"),
            reason="it carries Jarvis's own commands to the phone; switching it off from chat would cut that line"),
    Setting("notifications.permission", "app", "refer", "Notification permission and channels",
            "Benachrichtigungsrechte und -kanäle", "notifications/channels",
            **_p(_NOTIF, "Notification channels", "Benachrichtigungskanäle"), kind="none",
            reason="an Android permission; only you can grant it", words=("permission", "berechtigung", "kanal")),
    Setting("tabs.pinned", "app", "refer", "Bottom bar tabs", "Tabs in der Leiste", "customize",
            path_en=(*_S_EN, "Customize tabs"), path_de=(*_S_DE, "Tabs anpassen"), kind="none",
            reason="pinning and ordering is quickest by hand", words=("tabs", "tab", "leiste")),
    Setting("assistant.default", "app", "refer", "Digital assistant (long-press power)", "Digitaler Assistent",
            "assistant", path_en=(*_S_EN, "Digital assistant"), path_de=(*_S_DE, "Digitaler Assistent"),
            kind="none", reason="a system setting of Android", words=("assistant", "assistent", "power button")),
    Setting("pairing", "app", "refer", "Pairing (server link)", "Kopplung (Server)", "connections",
            **_p(_CONN, "Server", "Server"), kind="none", reason="pairing grants access to this instance",
            words=("pair", "koppeln", "kopplung", "server")),
    Setting("location.sharing", "app", "refer", "Location tracking and sharing", "Standort und Teilen",
            "connections/location", **_p(_CONN, "Location", "Orte"), kind="none",
            reason="location sharing is privacy-relevant", words=("location", "standort", "orte", "tracking")),
    Setting("health.connect", "app", "refer", "Health Connect access", "Health-Connect-Zugriff",
            "connections/health", **_p(_CONN, "Health", "Gesundheit"), kind="none",
            reason="health data access is a permission only you can grant", words=("health", "gesundheit")),
    Setting("car.device", "app", "refer", "Car (Bluetooth device)", "Auto (Bluetooth-Gerät)", "car",
            path_en=("More", "Car"), path_de=("Mehr", "Auto"), kind="none",
            reason="device pairing", words=("car", "auto", "bluetooth")),
    *[
        Setting(f"connections.{c}", "app", "refer", f"{en} connection", f"Verbindung {de}", f"connections/{c}",
                **_p(_CONN, en, de), kind="none", reason="an account or login", words=(c, en.lower(), de.lower()))
        for c, en, de in (
            ("calendar", "Calendar", "Kalender"), ("contacts", "Contacts", "Kontakte"), ("music", "Music", "Musik"),
            ("hue", "Hue lights", "Hue-Lichter"), ("mail", "Mail", "Mail"), ("lidl", "Lidl", "Lidl"),
            ("driving", "Driving", "Fahrten"),
        )
    ],
    # ---- server, live ---------------------------------------------------------------------------
    Setting("voice.replies", "server", "change", "Spoken replies (text-to-speech)", "Sprachausgabe",
            "notifications/voice", **_p(_NOTIF, "Spoken replies", "Gesprochene Antworten"), kind="choice",
            choices=("voice", "on", "off"), store="tts", feature="tts",
            words=("tts", "text to speech", "text-to-speech", "voice replies", "voice output", "speech",
                   "sprachausgabe", "vorlesen", "spoken replies", "gesprochene antworten", "voice")),
    Setting("notifications.quiet", "server", "change", "Quiet hours", "Ruhezeiten", "notifications/quiet",
            **_p(_NOTIF, "Quiet hours", "Ruhezeiten"), kind="window", store="notice",
            words=("quiet", "ruhezeit", "ruhezeiten", "do not disturb", "nicht stören")),
    Setting("notifications.digests", "server", "change", "Digest times", "Zusammenfassungs-Zeiten",
            "notifications/quiet", **_p(_NOTIF, "Digest times", "Zusammenfassungs-Zeiten"), kind="times",
            store="notice", words=("digest", "digests", "zusammenfassung")),
    # ---- server, overlay (restart) --------------------------------------------------------------
    Setting("voice.speed", "server", "change", "Speaking speed", "Sprechtempo", "notifications/voice",
            **_p(_NOTIF, "Spoken replies", "Gesprochene Antworten"), kind="number", lo=0.5, hi=2.0,
            store="overlay", target="tts.speed", restart=True, feature="tts", words=("speed", "tempo", "rate")),
    Setting("voice.engine", "server", "change", "Voice engine (qwen3 butler or piper)", "Stimme (qwen3 Butler oder Piper)",
            "notifications/voice", **_p(_NOTIF, "Spoken replies", "Gesprochene Antworten"), kind="choice",
            choices=("qwen3", "piper"), store="overlay", target="tts.engine", restart=True, feature="tts",
            words=("voice engine", "engine", "stimme", "sprecher", "butler", "qwen", "qwen3", "piper")),
    Setting("briefing.enabled", "server", "ask", "Morning briefing", "Morgenbriefing", "",
            path_en=("Chat", "/settings"), path_de=("Chat", "/settings"), store="overlay",
            target="routines.briefing.enabled", restart=True, words=("briefing", "brief")),
    Setting("briefing.weekdays", "server", "change", "Briefing time (weekdays)", "Briefing-Zeit (Werktage)", "",
            path_en=("Chat", "/settings"), path_de=("Chat", "/settings"), kind="time", store="overlay",
            target="routines.briefing.weekdays", restart=True, words=("briefing", "weekday", "werktag")),
    Setting("briefing.weekends", "server", "change", "Briefing time (weekends)", "Briefing-Zeit (Wochenende)", "",
            path_en=("Chat", "/settings"), path_de=("Chat", "/settings"), kind="time", store="overlay",
            target="routines.briefing.weekends", restart=True, words=("briefing", "weekend", "wochenende")),
    Setting("weekly_review.enabled", "server", "change", "Weekly review", "Wochenrückblick", "",
            path_en=("Chat", "/settings"), path_de=("Chat", "/settings"), store="overlay",
            target="routines.weekly_review.enabled", restart=True, words=("weekly review", "wochenrückblick")),
    Setting("journal.enabled", "server", "change", "Daily journal prompt", "Tagebuch-Frage", "",
            path_en=("Chat", "/settings"), path_de=("Chat", "/settings"), store="overlay",
            target="notes.journal_enabled", restart=True, feature="notes",
            words=("journal", "tagebuch", "journal prompt")),
    Setting("journal.time", "server", "change", "Journal prompt time", "Uhrzeit der Tagebuch-Frage", "",
            path_en=("Chat", "/settings"), path_de=("Chat", "/settings"), kind="time", store="overlay",
            target="notes.journal_time", restart=True, feature="notes", words=("journal", "tagebuch")),
    Setting("weekly_card.enabled", "server", "change", "Weekly health card", "Wöchentliche Gesundheitskarte", "",
            path_en=("Chat", "/settings"), path_de=("Chat", "/settings"), store="overlay",
            target="health_weekly.enabled", restart=True, words=("weekly card", "wochenkarte", "health card")),
    Setting("weekly_card.day", "server", "change", "Weekly health card day", "Tag der Gesundheitskarte", "",
            path_en=("Chat", "/settings"), path_de=("Chat", "/settings"), kind="choice",
            choices=("mon", "tue", "wed", "thu", "fri", "sat", "sun"), store="overlay",
            target="health_weekly.day", restart=True, words=("weekly card",)),
    Setting("weekly_card.time", "server", "change", "Weekly health card time", "Uhrzeit der Gesundheitskarte", "",
            path_en=("Chat", "/settings"), path_de=("Chat", "/settings"), kind="time", store="overlay",
            target="health_weekly.time", restart=True, words=("weekly card",)),
    Setting("learning.quiz_per_day", "server", "change", "Quiz notifications per day", "Quiz-Nachrichten pro Tag",
            "", path_en=("Chat", "/settings"), path_de=("Chat", "/settings"), kind="int", lo=0, hi=6,
            store="overlay", target="learning.quiz_per_day", restart=True, feature="learning",
            words=("quiz",)),
    Setting("learning.train_offer", "server", "change", "Offer a session on train rides",
            "Lerneinheit bei Zugfahrten anbieten", "", path_en=("Chat", "/settings"),
            path_de=("Chat", "/settings"), store="overlay", target="learning.train_offer", restart=True,
            feature="learning", words=("train", "zug")),
    Setting("interests.small_talk", "server", "change", "Mention my interests in small talk",
            "Interessen im Smalltalk erwähnen", "", path_en=("Chat", "/settings"), path_de=("Chat", "/settings"),
            store="overlay", target="interests.small_talk", feature="interests",
            words=("small talk", "smalltalk", "interests", "interessen")),
    *[
        Setting(f"fastpath.{i}", "server", "change", f"Fast path: {i}", f"Schnellbefehle: {i}", "",
                path_en=("Chat", "/fast"), path_de=("Chat", "/fast"), store="overlay",
                target=f"fastpath.intents.{i}", restart=True, words=("fast path", "schnellbefehl", i))
        for i in FASTPATH_INTENTS
    ],
    *[
        Setting(f"feature.{f}", "server", "ask", en, de, "", path_en=("Admin console", "Features"),
                path_de=("Admin-Konsole", "Funktionen"), store="overlay", target=f"{f}.enabled", restart=True,
                admin_only=True, words=(f, en.lower(), de.lower()))
        for f, (en, de) in TOGGLE_FEATURES.items()
    ],
    # ---- server, refer only ---------------------------------------------------------------------
    *[
        Setting(key, "server", "refer", en, de, "", path_en=("Admin console", "Permissions"),
                path_de=("Admin-Konsole", "Berechtigungen"), kind="none", admin_only=True,
                reason="an admin setting", words=w)
        for key, en, de, w in (
            ("agent.models", "Models", "Modelle", ("model", "modell", "haiku", "sonnet", "opus")),
            ("agent.budget", "Daily budget", "Tagesbudget", ("budget", "cost", "kosten")),
            ("delegation.max_concurrent", "Parallel sub-agents", "Parallele Sub-Agenten", ("parallel", "jobs")),
            ("delegation.tools", "Sub-agent tools", "Sub-Agent-Werkzeuge", ("tools", "werkzeuge")),
            ("instance.color", "Instance colour", "Instanzfarbe", ("instance colour", "instanzfarbe")),
        )
    ],
    Setting("us.partner_location", "server", "refer", "Location shared with your partner",
            "Standort für Partner*in", "connections/location", **_p(_CONN, "Location", "Orte"), kind="none",
            reason="sharing with another person is privacy-relevant", words=("partner", "share", "teilen")),
    Setting("other_instance", "server", "refer", "Settings of another person's instance",
            "Einstellungen einer anderen Instanz", "", path_en=_SERVER[0], path_de=_SERVER[1], kind="none",
            admin_only=True, reason="it belongs to someone else", words=("other instance", "andere instanz")),
]  # fmt: skip

CATALOG: dict[str, Setting] = {s.key: s for s in _SETTINGS}
OVERLAY_KEYS: dict[str, Setting] = {s.target: s for s in _SETTINGS if s.store == "overlay"}
"""Dotted config key -> setting, for the overlay validator (instances/overrides.check)."""


def get(key: str) -> Setting | None:
    return CATALOG.get(key)


def counts() -> dict[str, int]:
    out = {"change": 0, "ask": 0, "refer": 0}
    for s in _SETTINGS:
        out[s.tier] += 1
    return out


# ---- matching ----------------------------------------------------------------------------------


def _norm(s: str) -> str:
    return " ".join(re.sub(r"[^\wäöüß+:-]+", " ", s.lower()).split())


def find(query: str) -> list[Setting]:
    """Settings whose key, label or words match `query` (best first); [] = none."""
    return [s for _, s in find_scored(query)]


def find_scored(query: str) -> list[tuple[int, Setting]]:
    q = _norm(query)
    if not q:
        return []
    if q in CATALOG:
        return [(1000, CATALOG[q])]
    scored: list[tuple[int, Setting]] = []
    for s in _SETTINGS:
        names = [
            _norm(s.key.replace(".", " ").replace("_", " ")),
            _norm(s.en),
            _norm(s.de),
            *map(_norm, s.words),
        ]
        score = 0
        for n in names:
            if not n:
                continue
            if n == q:
                score = max(score, 100)
            elif n in q:
                score = max(score, 50 + len(n))
            elif q in n:
                score = max(score, 30 + len(q))
        if score:
            scored.append((score, s))
    scored.sort(key=lambda t: -t[0])
    return scored


# ---- validation --------------------------------------------------------------------------------

_TRUE = {"true", "on", "an", "ein", "yes", "ja", "1", "enable", "enabled", "aktiv"}
_FALSE = {"false", "off", "aus", "no", "nein", "0", "disable", "disabled", "inaktiv"}


def _hhmm(v: Any) -> str:
    m = _HHMM.match(str(v).strip())
    if not m:
        raise ValueError("time must be HH:MM")
    return f"{int(m.group(1)):02d}:{m.group(2)}"


def check(s: Setting, value: Any) -> Any:
    """The cleaned value for `s`; ValueError (with a short reason) when it does not fit the schema."""
    if s.kind == "none" or s.tier == "refer":
        raise ValueError(f"{s.key} cannot be changed from chat")
    if s.kind == "bool":
        if isinstance(value, bool):
            return value
        v = str(value).strip().lower()
        if v in _TRUE:
            return True
        if v in _FALSE:
            return False
        raise ValueError(f"{s.key} is on or off")
    if s.kind == "choice":
        v = str(value).strip().lower()
        if s.key == "voice.replies":
            v = {"true": "on", "always": "on", "immer": "on", "false": "off", "aus": "off", "an": "on"}.get(
                v, v
            )
        if v not in s.choices:
            raise ValueError(f"{s.key} is one of: {', '.join(s.choices)}")
        return v
    if s.kind == "time":
        return _hhmm(value)
    if s.kind == "window":
        v = str(value or "").strip().lower()
        if v in ("", "off", "aus", "none", "false"):
            return ""
        a, sep, b = v.replace("–", "-").partition("-")
        if not sep:
            raise ValueError("quiet hours look like 22:00-07:00 (or off)")
        return f"{_hhmm(a)}-{_hhmm(b)}"
    if s.kind == "times":
        items = value if isinstance(value, list) else [x for x in re.split(r"[,\s]+", str(value or "")) if x]
        if len(items) == 1 and str(items[0]).lower() in ("off", "aus", "none"):
            return []
        if len(items) > 6:
            raise ValueError("at most 6 digest times")
        return sorted({_hhmm(x) for x in items})
    if s.kind in ("number", "int"):
        if isinstance(value, bool):
            raise ValueError(f"{s.key} is a number")
        try:
            n = float(str(value).replace(",", "."))
        except ValueError:
            raise ValueError(f"{s.key} is a number") from None
        if not s.lo <= n <= s.hi:
            raise ValueError(f"{s.key} is between {s.lo:g} and {s.hi:g}")
        if s.kind == "int":
            if n != int(n):
                raise ValueError(f"{s.key} is a whole number")
            return int(n)
        return round(n, 2)
    raise ValueError(f"{s.key}: unknown kind")


def check_overlay(key: str, value: Any) -> Any:
    """Validator for ``admin.overrides.yaml`` keys owned by the catalog; ValueError for others."""
    s = OVERLAY_KEYS.get(key)
    if s is None:
        raise ValueError(f"{key!r} cannot be changed from the console")
    return check(s, value)


def show(value: Any, lang: str = "en") -> str:
    """A value as a person reads it ("on", "22:00-07:00", "12:30, 18:30")."""
    de = lang == "de"
    if value is True:
        return "an" if de else "on"
    if value is False:
        return "aus" if de else "off"
    if isinstance(value, list):
        return ", ".join(map(str, value)) or ("keine" if de else "none")
    if value in ("", None):
        return "aus" if de else "off"
    return str(value)
