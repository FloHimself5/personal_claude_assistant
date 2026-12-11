"""The autonomy policy: one place that decides what Jarvis may do on its own (docs/plugins.md "Autonomy").

Every automatic action has a *kind* (``kitchen.shopping_add``) that declares whether it can be undone, the
highest level it may ever get and its default level. Levels, from least to most freedom:

- ``off``: never runs on its own.
- ``ask``: prepares everything, then one card (Do it / Skip); nothing happens until the user taps.
- ``tell``: does it, then one quiet line with an Undo button (24 h).
- ``silent``: does it; it only shows up in the "Jarvis did" feed.

A level set in config (``autonomy.levels``, also via the admin overlay) can lower a kind freely; raising
stops at the kind's cap. Kinds without an inverse (``reversible=False``) never get past ``ask`` unless they
are ``harmless`` (nothing to undo, e.g. restarting a crashed loop). The hard-never categories cap a kind no
matter what it declares or what config says: paying, deleting data and reading the partner's data are
``off``; sending mail/messages to outside people needs an approval (``ask``).

`Policy.decide(kind)` adds the runtime checks: kill switch (asks still queue), the adaptive drop (undone 3
times in 14 days: one level lower), the daily token budget and the 5-hour window for kinds that run a
model, a per-day rate cap, and whether a "tell" line would be held right now (quiet hours / driving)."""

from __future__ import annotations

import fnmatch
import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal

log = logging.getLogger(__name__)

Level = Literal["off", "ask", "tell", "silent"]
LEVELS: tuple[str, ...] = ("off", "ask", "tell", "silent")
"""Ascending freedom."""

HARD_NEVER: dict[str, str] = {
    "pay": "off",
    "delete_data": "off",
    "read_partner_data": "off",
    "send_external": "ask",
}
"""Risk category -> the highest level any kind touching it can get (no setting unlocks more)."""
_NAME_RISKS: dict[str, str] = {
    "pay": "pay",
    "buy": "pay",
    "purchase": "pay",
    "transfer": "pay",
    "checkout": "pay",
    "delete": "delete_data",
    "purge": "delete_data",
    "wipe": "delete_data",
    "erase": "delete_data",
    "partner": "read_partner_data",
    "email": "send_external",
    "mail_send": "send_external",
    "send_mail": "send_external",
    "send_external": "send_external",
}
"""Name parts that imply a risk even when the kind forgot to declare it."""

ADAPTIVE_UNDOS = 3
ADAPTIVE_DAYS = 14
SUGGEST_AFTER = 10


def rank(level: str) -> int:
    return LEVELS.index(level) if level in LEVELS else 0


def lower(a: str, b: str) -> str:
    return a if rank(a) <= rank(b) else b


def step_down(level: str) -> str:
    return LEVELS[max(0, rank(level) - 1)]


def risks_of(name: str, declared: tuple[str, ...] = ()) -> tuple[str, ...]:
    """Declared risks plus those implied by the kind name (``mail.send_mail`` -> send_external)."""
    action = name.split(".", 1)[-1].lower()
    parts = set(re.split(r"[._\-]", action)) | {action}
    found = [r for r in declared if r in HARD_NEVER]
    for key, risk in _NAME_RISKS.items():
        if key in parts and risk not in found:
            found.append(risk)
    return tuple(found)


@dataclass(frozen=True)
class ActionKind:
    name: str
    """``<feature>.<action>``, e.g. kitchen.shopping_add."""
    reversible: bool
    max_level: str = "tell"
    default_level: str = "ask"
    title: str = ""
    risks: tuple[str, ...] = ()
    """Hard-never categories this kind touches (see HARD_NEVER)."""
    harmless: bool = False
    """Nothing to undo (restart a loop, defer a job): may act without an inverse."""
    uses_model: bool = False
    """Runs a model: skipped when the token budget or the 5-hour window is used up."""
    max_per_day: int | None = None

    def __post_init__(self) -> None:
        if "." not in self.name or not self.name.strip():
            raise ValueError(f"kind name must be <feature>.<action>: {self.name!r}")
        for lv in (self.max_level, self.default_level):
            if lv not in LEVELS:
                raise ValueError(f"{self.name}: unknown level {lv!r}")

    @property
    def cap(self) -> str:
        """The highest level this kind can ever get (declared cap, inverse rule, hard-never)."""
        c = self.max_level
        if not self.reversible and not self.harmless:
            c = lower(c, "ask")
        for r in risks_of(self.name, self.risks):
            c = lower(c, HARD_NEVER[r])
        return c

    @property
    def never(self) -> list[str]:
        return list(risks_of(self.name, self.risks))


Handler = Callable[[dict[str, Any]], Any]


@dataclass
class _Entry:
    kind: ActionKind
    do: Handler | None = None
    undo: Handler | None = None


_KINDS: dict[str, _Entry] = {}

TITLES_DE: dict[str, str] = {
    "kitchen.shopping_add": "Auf die Einkaufsliste setzen",
    "kitchen.shopping_add_low_stock": "Wenig Vorrat kommt auf die Einkaufsliste",
    "kitchen.receipt_apply": "Kassenbon füllt den Vorrat und hakt die Liste ab",
    "system.loop_restart": "Abgestürzte Funktionsschleife neu starten",
    "system.usage_defer": "Auf das Zurücksetzen des 5-Stunden-Fensters warten",
    "smarthome.arrive_lights_on": "Licht an, wenn du nach Einbruch der Dunkelheit heimkommst",
    "smarthome.leave_lights_off": "Licht aus, wenn alle gegangen sind",
    "mail.delivery": "Lieferungen in Mein Tag",
    "mail.calendar_draft": "Termine aus Mails in den Kalender",
    "mail.invoice_file": "Rechnungsmails in Papierkram und Zahlen-bis-Aufgabe",
    "mail.folder_rule": "Ordnerregeln aus deinen Verschiebungen",
    "mail.unsubscribe": "Ignorierte Newsletter abbestellen",
    "mail.reply_draft": "Antwortentwürfe (Jarvis sendet nie)",
    "expenses.receipt_expense": "Ein Beleg wird zur gemeinsamen Ausgabe",
    "expenses.price_change": "Ein Abo wurde teurer",
    "contracts.cancel_letter": "Kündigungsschreiben vor Fristende",
    "checkups.book_todo": "Aufgaben zum Termin-Buchen für Vorsorge",
    "checkups.learn_done": "Vorsorgetermine aus dem Kalender lernen",
    "care.refill": "Medikamenten-Nachschub auf die Liste",
    "update_canary.security_update": "Getestetes Sicherheitsupdate einspielen",
    "mealplan.shopping_fill": "Angenommener Essensplan füllt die Einkaufsliste",
    "mealplan.use_it_up_swap": "Abendessen tauschen, um Ablaufendes zu verbrauchen",
    "routines.calm_morning": "Ruhigerer Morgen nach kurzer Nacht",
    "travel.block": "Reisezeit-Blöcke vor Terminen außer Haus",
    "travel.commute_check": "Pendel-Check am Morgen",
    "travel.trip_prep": "Reisevorbereitung: Packliste und Aufgaben",
    "birthdays.gift_prep": "Geschenkideen als Aufgabe",
    "backup.disk_tidy": "Speicher aufräumen (alte Logs, Caches, Teil-Downloads)",
    "paperwork.file_scan": "Sichere Scans legen sich selbst ab",
    "files.manage": "Datei umbenennen, verschieben oder in den Papierkorb (du bestätigst)",
    "files.vault_remove": "Tresor-Eintrag endgültig entfernen (du bestätigst)",
}


def kind_title(k: ActionKind, lang: str | None = None) -> str:
    """The kind's title in the app language (German when the phone chose it or `lang` is "de")."""
    from .notice import stored_language

    if (stored_language() or lang) == "de" and k.name in TITLES_DE:
        return TITLES_DE[k.name]
    return k.title or k.name


def register_kind(kind: ActionKind, do: Handler | None = None, undo: Handler | None = None) -> ActionKind:
    """Register (or replace) a kind. `do(payload)` does the work (may return ``{"undo": payload}`` for the
    inverse, default: the same payload); `undo(payload)` reverses it. A kind with an Act level needs `undo`
    unless it is harmless. Handlers may be sync or async."""
    if kind.reversible and undo is None and not kind.harmless:
        raise ValueError(f"{kind.name}: reversible kinds need an undo handler")
    _KINDS[kind.name] = _Entry(kind, do, undo)
    return kind


def get_kind(name: str) -> ActionKind | None:
    e = _KINDS.get(name)
    return e.kind if e else None


def handlers(name: str) -> tuple[Handler | None, Handler | None]:
    e = _KINDS.get(name)
    return (e.do, e.undo) if e else (None, None)


def kinds() -> list[ActionKind]:
    return sorted((e.kind for e in _KINDS.values()), key=lambda k: k.name)


def unregister_kind(name: str) -> None:
    _KINDS.pop(name, None)


@dataclass
class Decision:
    allowed: bool
    level: str
    reason: str = ""
    hold: str = ""
    """'quiet' / 'driving' when a tell line would wait right now."""

    def __bool__(self) -> bool:
        return self.allowed


@dataclass
class Policy:
    levels: dict[str, str] = field(default_factory=dict)
    """Kind name (or glob, e.g. ``kitchen.*``) -> level; the exact name wins over a glob."""
    enabled: bool = True
    kill_switch: bool = False
    log: Any = None
    """core/donelog.DoneLog (undo counts, approval streaks, per-day counts)."""
    gate: Any = None
    """core/noticegate.NoticeGate: quiet hours / driving hold for tell lines."""
    budget: Callable[[], Any] | None = None
    """() -> core/limits.DailyBudget | None."""
    usage: Callable[[], Any] | None = None
    """() -> core/usage_gate.UsageGate."""
    clock: Callable[[], float] = time.time

    def configured(self, name: str) -> str | None:
        if name in self.levels:
            return self.levels[name]
        best: tuple[int, str] | None = None
        for pattern, lv in self.levels.items():
            if any(c in pattern for c in "*?[") and fnmatch.fnmatchcase(name, pattern):
                if best is None or len(pattern) > best[0]:
                    best = (len(pattern), lv)
        return best[1] if best else None

    def adaptive_drop(self, name: str) -> bool:
        if self.log is None:
            return False
        since = self.clock() - ADAPTIVE_DAYS * 86400
        return self.log.count(name, "undone", since) >= ADAPTIVE_UNDOS

    def suggest_raise(self, name: str) -> bool:
        """Approved 10 times in a row and never undone (14 days): suggest one level more (never automatic)."""
        k = get_kind(name)
        if k is None or self.log is None or rank(self.level_of(name)) >= rank(k.cap):
            return False
        streak = self.log.approval_streak(name)
        return streak >= SUGGEST_AFTER and not self.adaptive_drop(name)

    def base_level(self, name: str) -> str:
        """Configured (or default) level, capped — before the adaptive drop."""
        k = get_kind(name)
        if k is None:
            return "off"
        lv = self.configured(name) or k.default_level
        return lower(lv if lv in LEVELS else k.default_level, k.cap)

    def level_of(self, name: str) -> str:
        lv = self.base_level(name)
        return step_down(lv) if lv != "off" and self.adaptive_drop(name) else lv

    def _hold(self) -> str:
        g = self.gate
        if g is None:
            return ""
        try:
            if g.quiet_now():
                return "quiet"
            if g.driving_now():
                return "driving"
        except Exception:
            log.exception("autonomy: notice gate check failed")
        return ""

    def _over_budget(self) -> str:
        b = self.budget() if self.budget else None
        try:
            if b is not None and b.reached():
                return "daily budget reached"
            u = self.usage() if self.usage else None
            if u is not None and u.deferring():
                return "5-hour window nearly used"
        except Exception:
            log.exception("autonomy: budget check failed")
        return ""

    def model_blocked(self) -> str:
        """Why a model call should wait now (token budget / 5-hour window), '' when it may run. For kinds that
        only sometimes need the model (e.g. a local parser with a model fallback)."""
        return self._over_budget()

    def decide(self, name: str) -> Decision:
        k = get_kind(name)
        if k is None:
            return Decision(False, "off", "unknown kind")
        level = self.level_of(name)
        if level == "off":
            return Decision(False, level, "off")
        if (not self.enabled or self.kill_switch) and level != "ask":
            return Decision(False, level, "autonomy paused")
        if k.uses_model and (why := self._over_budget()):
            return Decision(False, level, why)
        if k.max_per_day is not None and self.log is not None:
            if self.log.count(name, None, self.clock() - 86400) >= k.max_per_day:
                return Decision(False, level, "rate cap")
        return Decision(True, level, hold=self._hold() if level == "tell" else "")

    def describe(self, name: str, lang: str | None = None) -> dict[str, Any]:
        k = get_kind(name)
        assert k is not None
        return {
            "name": k.name,
            "title": kind_title(k, lang),
            "reversible": k.reversible,
            "max_level": k.max_level,
            "cap": k.cap,
            "default_level": k.default_level,
            "configured": self.configured(name),
            "level": self.level_of(name),
            "lowered": self.adaptive_drop(name) and self.base_level(name) != "off",
            "suggest_raise": self.suggest_raise(name),
            "never": k.never,
        }


def check_level(value: Any) -> str:
    if value not in LEVELS:
        raise ValueError(f"level must be one of {', '.join(LEVELS)}")
    return str(value)
