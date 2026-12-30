"""Notifications v2: kinds, tiers, the severity ladder and the fixed system texts.

Producers send a *kind* (what the message is), not a shared "alert". The tier (how loud) follows from the
kind unless the producer knows better (the briefing is a report that is "for you"). Fixed system texts
(titles, buttons) come from one small table per language; learning content is never translated here."""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from .interfaces import Importance, Notice

NEEDS_YOU = "needs_you"
TIME_CRITICAL = "time_critical"
SAFETY = "safety"
CONVERSATION = "conversation"
REPORT = "report"
NUDGE = "nudge"
PROGRESS = "progress"
KINDS = (NEEDS_YOU, TIME_CRITICAL, SAFETY, CONVERSATION, REPORT, NUDGE, PROGRESS)

ACT_NOW, FOR_YOU, WHENEVER = "act_now", "for_you", "whenever"
TIERS = (ACT_NOW, FOR_YOU, WHENEVER)

DEFAULT_TIER = {
    NEEDS_YOU: ACT_NOW,
    TIME_CRITICAL: ACT_NOW,
    SAFETY: ACT_NOW,
    CONVERSATION: FOR_YOU,
    REPORT: WHENEVER,
    NUDGE: WHENEVER,
    PROGRESS: WHENEVER,
}
"""Tier by kind. Producers override it (briefing: report + for_you)."""

OPEN_TARGETS = ("today", "learn", "money", "chat", "route")
"""Deep-link targets besides ``task:<id>``."""

PASS_QUIET = (SAFETY, NEEDS_YOU)
"""Kinds that are never held during quiet hours (nor is a notice that `rings`)."""
PASS_DRIVING = (SAFETY, TIME_CRITICAL, NEEDS_YOU, CONVERSATION)
"""Kinds that still reach the phone while the user is driving (the rest of whenever/for_you waits)."""

DIGESTIBLE = (NUDGE, REPORT)
"""Kinds that, in the whenever tier, are collected into the next digest."""


def valid_open(target: str) -> bool:
    return target in OPEN_TARGETS or (target.startswith("task:") and len(target) > 5)


def make_notice(
    kind: str | None = None,
    tier: str | None = None,
    open: str = "",  # noqa: A002 - the wire name
    title: str = "",
    body: str = "",
    **extra: Any,
) -> Notice | None:
    """A `Notice` (tier defaulting by kind); None when there is nothing to say (legacy callers)."""
    if not kind and not tier and not open and not title and not extra:
        return None
    if kind and kind not in KINDS:
        raise ValueError(f"unknown notification kind {kind!r}")
    if tier and tier not in TIERS:
        raise ValueError(f"unknown notification tier {tier!r}")
    tier = tier or DEFAULT_TIER.get(kind or "", "")
    return Notice(kind=kind or "", tier=tier, open=open, title=title, body=body, **extra)


LIVE_LEAD_MINUTES = 30
"""A live leave-by starts this long before departure."""


def live_notice(live: dict[str, Any], text: str = "") -> Notice:
    """The notice of one live leave-by update (kind time_critical, tap opens the route). `live` carries a
    stable "id" and "depart_at"; state "done" ends it. Updates with the same id replace each other."""
    return Notice(
        kind=TIME_CRITICAL, tier=ACT_NOW, open="route", title=str(live.get("title", "")), body=text, live=live
    )


def importance_of(notice: Notice | None) -> Importance | None:
    """The older importance hint derived from a notice (for channels that only know that)."""
    if notice is None or not notice.kind:
        return None
    if notice.kind == PROGRESS:
        return "low"
    return "alert" if notice.tier == ACT_NOW else "normal"


def ladder(level: str, *, actionable: bool = False) -> tuple[str, str]:
    """Severity ladder -> (kind, tier): only safety and actionable errors are act_now; limits, minor
    warnings and the self-check are a report that waits for a digest."""
    if level == "safety":
        return SAFETY, ACT_NOW
    if level == "error" and actionable:
        return TIME_CRITICAL, ACT_NOW
    return REPORT, WHENEVER


Alert = Callable[..., Awaitable[None]]


def tagged(
    alert: Alert | None,
    kind: str,
    tier: str | None = None,
    open: str = "",  # noqa: A002
    **extra: Any,
) -> Alert | None:
    """Wrap the shared `alert` sender so one producer's posts carry its kind / tier / deep link (`extra`:
    more `Notice` fields).
    Senders that know no `notice` keyword are called as before."""
    if alert is None:
        return None
    notice = make_notice(kind, tier, open, **extra)

    async def send(text: str, actions: Any = None, **kw: Any) -> None:
        try:
            await alert(text, actions, notice=kw.pop("notice", notice), **kw)
        except TypeError as e:
            if "notice" not in str(e):
                raise
            await alert(text, actions, **kw)

    return send


# ---- fixed system texts: one small table per language --------------------------------------------

DEFAULT_LANGUAGE = "de"

TEXTS: dict[str, dict[str, str]] = {
    "de": {
        "allow": "Erlauben",
        "allow_task": "Für diese Aufgabe erlauben",
        "deny": "Ablehnen",
        "approval_title": "{agent} möchte {action}",
        "shortened": "gekürzt",
        "command_cut": "Achtung: {n} weitere Zeichen werden hier nicht gezeigt.",
        "question_title": "{agent} fragt",
        "result_title": "{agent}: {what}",
        "result_done": "Aufgabe erledigt",
        "result_failed": "Aufgabe fehlgeschlagen",
        "result_cancelled": "Aufgabe abgebrochen",
        "act_mail": "eine E-Mail senden",
        "act_shell": "einen Befehl ausführen",
        "act_write": "eine Datei schreiben",
        "act_edit": "eine Datei ändern",
        "act_web": "eine Webseite abrufen",
        "act_search": "im Web suchen",
        "act_other": "{tool} verwenden",
        "state_start": "Startet",
        "state_work": "Arbeitet",
        "state_done": "Fertig",
        "state_failed": "Fehlgeschlagen",
        "state_cancelled": "Abgebrochen",
        "state_resumed": "Läuft weiter",
        "digest_title": "Zusammenfassung",
        "digest_count": "{n} neue Meldungen",
        "digest_one": "1 neue Meldung",
        "digest_more": "… und {n} weitere",
        "slept_line": "Nachts zurückgehalten: {n}",
        "to": "an",
        "subject": "Betreff",
        "ask_title": "Nachtschicht heute Nacht starten?",
        "ask_body": "Letzter Lauf: {commits} Commit(s) warten, etwa {sessions} Sitzung(en) genutzt.",
        "ask_yes": "Ja, starten",
        "ask_no": "Nein",
        "ask_waiting": "Nachtschicht: Der letzte Zweig wartet noch auf Durchsicht, keine neue Schicht.",
        "backup_title": "Datensicherung funktioniert nicht",
        "backup_title_of": "Datensicherung von {name} funktioniert nicht",
        "backup_body": "Seit {since} keine gute Sicherung: {error}. Beheben und dann /backup now senden.",
        "backup_alert": "Die Datensicherung funktioniert seit {since} nicht: {error}. "
        "Beheben und dann /backup now senden.",
        "routine_missed": "Routine „{name}“ verpasst: geplant war {when:%d.%m.%Y, %H:%M} Uhr. "
        "Ich hole sie nicht nach.",
        "power_battery": "Der Server läuft auf Akku ({battery}). Steckt das Netzteil?",
        "power_low": "Server-Akku fast leer: {percent}%. Bitte jetzt einstecken, sonst geht er aus.",
        "power_back": "Der Server hat wieder Strom (Akku {battery}).",
        "power_offline": "Ich war offline von {start} bis {end}.",
    },
    "en": {
        "allow": "Allow",
        "allow_task": "Allow for this task",
        "deny": "Deny",
        "approval_title": "{agent} wants to {action}",
        "shortened": "shortened",
        "command_cut": "Careful: {n} more characters are not shown here.",
        "question_title": "{agent} asks",
        "result_title": "{agent}: {what}",
        "result_done": "task finished",
        "result_failed": "task failed",
        "result_cancelled": "task cancelled",
        "act_mail": "send an email",
        "act_shell": "run a command",
        "act_write": "write a file",
        "act_edit": "change a file",
        "act_web": "open a web page",
        "act_search": "search the web",
        "act_other": "use {tool}",
        "state_start": "Starting",
        "state_work": "Working",
        "state_done": "Done",
        "state_failed": "Failed",
        "state_cancelled": "Cancelled",
        "state_resumed": "Resumed",
        "digest_title": "Digest",
        "digest_count": "{n} new items",
        "digest_one": "1 new item",
        "digest_more": "… and {n} more",
        "slept_line": "Held overnight: {n}",
        "to": "to",
        "subject": "subject",
        "ask_title": "Run the night shift tonight?",
        "ask_body": "Last run: {commits} commit(s) waiting, used about {sessions} session(s).",
        "ask_yes": "Yes, run it",
        "ask_no": "No",
        "ask_waiting": "Night shift: last night's branch waits for review, no new shift.",
        "backup_title": "Backups are not working",
        "backup_title_of": "Backups of {name} are not working",
        "backup_body": "No good backup since {since}: {error}. Fix it, then send /backup now.",
        "backup_alert": "Backups have not worked since {since}: {error}. Fix it, then send /backup now.",
        "routine_missed": "Missed routine “{name}”: it was planned for {when:%Y-%m-%d %H:%M}. "
        "I will not run it late.",
        "power_battery": "The server is running on battery ({battery}). Is it plugged in?",
        "power_low": "The server's battery is low: {percent}%. Plug it in now, or it will switch off.",
        "power_back": "The server has power again (battery {battery}).",
        "power_offline": "I was offline from {start} to {end}.",
    },
}
LANGUAGES = tuple(TEXTS)


_APP_SETTINGS: Path | None = None


def use_app_settings(path: Path | None) -> None:
    """Point the language lookup at the phone's `app_settings.json` (None = config only)."""
    global _APP_SETTINGS
    _APP_SETTINGS = path


def stored_language() -> str | None:
    """The language the phone app chose (`{"language": "en"}` in app_settings.json), if valid."""
    if _APP_SETTINGS is None:
        return None
    try:
        lang = json.loads(_APP_SETTINGS.read_text(encoding="utf-8")).get("language")
    except (OSError, ValueError, AttributeError):
        return None
    return lang if lang in TEXTS else None


def save_app_language(path: Path, lang: str) -> None:
    """Store the app's language choice (merged into the file, other keys kept)."""
    if lang not in TEXTS:
        raise ValueError(f"unsupported language: {lang}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    data["language"] = lang
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    tmp.replace(path)


def parse_quiet(text: str) -> str:
    """Validate a quiet window ("22:00-07:00", "" = off) and return it normalised; ValueError otherwise."""
    from .quiet import parse_hhmm

    text = (text or "").strip()
    if not text:
        return ""
    start, sep, end = text.partition("-")
    if not sep:
        raise ValueError("quiet must look like 22:00-07:00")
    a, b = parse_hhmm(start), parse_hhmm(end)
    return f"{a:%H:%M}-{b:%H:%M}"


def parse_digests(times: Any) -> list[str]:
    """Validate digest times (list of "HH:MM"); returns them sorted and normalised, ValueError otherwise."""
    from .quiet import parse_hhmm

    if not isinstance(times, list) or len(times) > 6 or not all(isinstance(x, str) for x in times):
        raise ValueError("digests must be a list of up to 6 HH:MM times")
    return sorted({f"{parse_hhmm(x):%H:%M}" for x in times})


def stored_notifications(path: Path) -> tuple[str, list[str]] | None:
    """`(quiet, digests)` the app saved in app_settings.json, or None when it never did."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or "quiet" not in data:
            return None
        return parse_quiet(str(data["quiet"])), parse_digests(data.get("digests", []))
    except (OSError, ValueError):
        return None


def save_app_notifications(path: Path, quiet: str, digests: Any) -> tuple[str, list[str]]:
    """Store the app's quiet window and digest times (validated; other keys kept)."""
    q, d = parse_quiet(quiet), parse_digests(digests)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    data["quiet"], data["digests"] = q, d
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    tmp.replace(path)
    return q, d


def t(lang: str | None, key: str, **kw: Any) -> str:
    """A fixed system text in `lang`; the app's own choice (app_settings.json) wins over the configured
    language. Unknown language or key: the default language, then the key."""
    lang = stored_language() or lang
    table = TEXTS.get(lang or DEFAULT_LANGUAGE) or TEXTS[DEFAULT_LANGUAGE]
    text = table.get(key) or TEXTS[DEFAULT_LANGUAGE].get(key) or key
    return text.format(**kw) if kw else text
