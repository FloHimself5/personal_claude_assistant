# ruff: noqa: E501
"""Builds the on/off overview for THIS instance: features, automations, settings, sharing.

Pure reading: every source is optional (a feature that is off simply has nothing to report). The result is a
list of `Group`s (key, title, one summary line, detail lines); `render` makes the short text, `render_group`
the details of one group."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from ..core.autonomy import LEVELS, kinds
from ..core.feature_labels import GROUP_ORDER, feature_group, feature_label, group_label
from ..core.usage_gate import usage_gate

GROUP_KEYS = ("features", "automations", "settings", "sharing")
ALIASES = {
    "features": ("features", "feature", "funktionen", "funktion"),
    "automations": ("automations", "automation", "auto", "automatik", "automationen", "autonomy"),
    "settings": ("settings", "setting", "einstellungen", "einstellung"),
    "sharing": ("sharing", "share", "teilen", "freigabe", "freigaben", "location", "standort"),
}
LEVEL_DE = {"off": "aus", "ask": "fragen", "tell": "melden", "silent": "still"}
LEVEL_EN = {"off": "off", "ask": "ask first", "tell": "do + tell", "silent": "silent"}
HIDDEN_KINDS = frozenset({"system.usage_defer"})
FASTPATH_PREFIX = "fastpath."
STATE_DE = {"on": "an", "off": "aus", "paused": "pausiert"}


def t(lang: str, en: str, de: str) -> str:
    return de if lang == "de" else en


def onoff(on: bool, lang: str) -> str:
    return t(lang, "on", "an") if on else t(lang, "off", "aus")


def level_word(level: str, lang: str) -> str:
    return (LEVEL_DE if lang == "de" else LEVEL_EN).get(level, level)


def find_group(word: str) -> str:
    w = word.strip().lower()
    return next((k for k, names in ALIASES.items() if w in names), "")


@dataclass
class Group:
    key: str
    title: str
    summary: str
    lines: list[str] = field(default_factory=list)
    data: dict[str, Any] = field(default_factory=dict)


@dataclass
class Sources:
    """What the overview reads; every callable is evaluated on demand (features may start late)."""

    all_features: Callable[[], list[str]]
    active_features: Callable[[], set[str]]
    autonomy: Callable[[], Any] = lambda: None
    """-> core/autonomy_service.Autonomy | None"""
    settings_svc: Callable[[], Any] = lambda: None
    location: Callable[[], Any] = lambda: None
    us: Callable[[], Any] = lambda: None
    instance: str = ""


# ---- features ----------------------------------------------------------------------------------


def features_group(src: Sources, lang: str) -> Group:
    active = src.active_features()
    names = sorted(set(src.all_features()) | active)
    by_area: dict[str, list[tuple[str, bool]]] = {}
    for n in names:
        by_area.setdefault(feature_group(n), []).append((n, n in active))
    on = sum(1 for n in names if n in active)
    lines: list[str] = []
    areas: dict[str, dict[str, list[str]]] = {}
    for area in GROUP_ORDER:
        items = by_area.get(area)
        if not items:
            continue
        ons = [feature_label(n, lang) for n, a in items if a]
        offs = [feature_label(n, lang) for n, a in items if not a]
        areas[area] = {"on": ons, "off": offs}
        text = f"{group_label(area, lang)} ({len(ons)}/{len(items)})"
        if ons:
            text += f"\n  {onoff(True, lang)}: " + ", ".join(ons)
        if offs:
            text += f"\n  {onoff(False, lang)}: " + ", ".join(offs)
        lines.append(text)
    summary = t(lang, f"{on} on, {len(names) - on} off", f"{on} an, {len(names) - on} aus")
    data = {"on": on, "off": len(names) - on, "areas": areas}
    return Group("features", t(lang, "Features", "Funktionen"), summary, lines, data)


# ---- automations -------------------------------------------------------------------------------


def automations_group(src: Sources, lang: str) -> Group:
    title = t(lang, "Automations", "Automatik")
    svc = src.autonomy()
    if svc is None:
        return Group(
            "automations", title, t(lang, "not available", "nicht verfügbar"), data={"available": False}
        )
    pol = svc.policy
    rows = [pol.describe(k.name) for k in kinds() if k.name not in HIDDEN_KINDS]
    counts = {lv: sum(1 for r in rows if r["level"] == lv) for lv in LEVELS}
    paused = pol.kill_switch or not pol.enabled
    usage = usage_gate().state()
    pct = usage.get("percent")
    lines = []
    if paused:
        lines.append(
            t(lang, "PAUSED (kill switch; asks still come)", "PAUSIERT (Notbremse; Rückfragen kommen weiter)")
        )
    if usage.get("deferring"):
        lines.append(
            t(
                lang,
                f"5-hour window at {pct}%: model work waits",
                f"5-Stunden-Fenster bei {pct}%: Modellarbeit wartet",
            )
        )
    elif pct is not None:
        lines.append(
            t(
                lang,
                f"5-hour window {pct}% (waits from {usage['threshold']}%)",
                f"5-Stunden-Fenster {pct}% (Pause ab {usage['threshold']}%)",
            )
        )
    for r in rows:
        extra = []
        if r["lowered"]:
            extra.append(t(lang, "lowered after undos", "gesenkt nach Rückgängig"))
        if r["cap"] != "silent":
            extra.append(
                t(lang, f"max {level_word(r['cap'], lang)}", f"höchstens {level_word(r['cap'], lang)}")
            )
        tail = f" ({'; '.join(extra)})" if extra else ""
        lines.append(f"{r['title']} ({r['name']}): {level_word(r['level'], lang)}{tail}")
    active = counts["ask"] + counts["tell"] + counts["silent"]
    bits = [t(lang, f"{active} of {len(rows)} active", f"{active} von {len(rows)} aktiv")]
    if counts["off"]:
        bits.append(t(lang, f"{counts['off']} off", f"{counts['off']} aus"))
    if paused:
        bits.append(t(lang, "paused", "pausiert"))
    if usage.get("deferring"):
        bits.append(t(lang, "waiting for 5h reset", "wartet auf 5h-Reset"))
    data = {
        "available": True,
        "paused": paused,
        "counts": counts,
        "usage": usage,
        "kinds": [{k: r[k] for k in ("name", "title", "level", "cap", "lowered")} for r in rows],
    }
    return Group("automations", title, ", ".join(bits), lines, data)


# ---- settings ----------------------------------------------------------------------------------


def settings_group(src: Sources, lang: str) -> Group:
    from ..usersettings import catalog

    title = t(lang, "Settings", "Einstellungen")
    svc = src.settings_svc()
    if svc is None:
        return Group(
            "settings", title, t(lang, "not available", "nicht verfügbar"), data={"available": False}
        )
    rows: list[tuple[str, bool]] = []
    fast: list[bool] = []
    for s in catalog.CATALOG.values():
        if s.side != "server" or s.kind != "bool" or s.key.startswith("feature.") or not svc.available(s):
            continue
        try:
            v = svc.server_value(s)
        except Exception:  # noqa: BLE001 - one unreadable setting must not hide the rest
            continue
        if not isinstance(v, bool):
            continue
        if s.key.startswith(FASTPATH_PREFIX):
            fast.append(v)
        else:
            rows.append((s.label(lang), v))
    lines = [f"{name}: {onoff(v, lang)}" for name, v in rows]
    if fast:
        lines.append(
            t(
                lang,
                f"Fast-path intents: {sum(fast)} of {len(fast)} on",
                f"Schnellbefehle: {sum(fast)} von {len(fast)} an",
            )
        )
    on = sum(v for _, v in rows) + sum(fast)
    total = len(rows) + len(fast)
    summary = t(lang, f"{on} on, {total - on} off", f"{on} an, {total - on} aus")
    return Group("settings", title, summary, lines, {"available": True, "on": on, "off": total - on})


# ---- sharing -----------------------------------------------------------------------------------


def sharing_group(src: Sources, lang: str) -> Group:
    from ..us.presence import label

    title = t(lang, "Sharing", "Teilen")
    loc, us = src.location(), src.us()
    loc_state = "off" if loc is None else "paused" if loc.is_paused() else "on"
    lines = [
        f"{t(lang, 'Location tracking', 'Standort-Erfassung')}: {STATE_DE[loc_state] if lang == 'de' else loc_state}"
    ]
    pres = getattr(us, "presence", None) if us is not None else None
    pres_state, sees = "off", None
    head = t(lang, "Presence share with partner", "Anwesenheit für Partner*in")
    if pres is None:
        lines.append(t(lang, f"{head}: off (no shared space)", f"{head}: aus (kein gemeinsamer Bereich)"))
    else:
        api = pres.api()
        mine = api["me"]
        if not api["share"]:
            lines.append(f"{head}: {onoff(False, lang)}")
        elif mine["paused"]:
            pres_state = "paused"
            lines.append(
                t(
                    lang,
                    f"{head}: paused (partner sees 'paused')",
                    f"{head}: pausiert (sie/er sieht 'pausiert')",
                )
            )
        else:
            pres_state, sees = "on", mine["state"]
            seen = label(mine["state"], mine["eta_min"], lang)
            lines.append(
                t(
                    lang,
                    f"{head}: on (partner sees: {seen}; never places)",
                    f"{head}: an (sie/er sieht: {seen}; nie Orte)",
                )
            )
    word = (lambda s: STATE_DE[s]) if lang == "de" else (lambda s: s)
    summary = t(
        lang,
        f"location {word(loc_state)}, presence {word(pres_state)}",
        f"Standort {word(loc_state)}, Anwesenheit {word(pres_state)}",
    )
    return Group(
        "sharing",
        title,
        summary,
        lines,
        {"location": loc_state, "presence": pres_state, "partner_sees": sees},
    )


BUILDERS = {
    "features": features_group,
    "automations": automations_group,
    "settings": settings_group,
    "sharing": sharing_group,
}


def build(src: Sources, lang: str = "en", only: str = "") -> list[Group]:
    return [BUILDERS[k](src, lang) for k in GROUP_KEYS if not only or k == only]


def render(groups: list[Group], lang: str = "en", instance: str = "") -> str:
    head = t(lang, "On/off overview", "An/Aus-Übersicht") + (f" · {instance}" if instance else "")
    out = [head, *(f"• {g.title}: {g.summary}" for g in groups)]
    out.append(
        t(
            lang,
            "Details: /status all <features|automations|settings|sharing>",
            "Details: /status all <funktionen|automatik|einstellungen|teilen>",
        )
    )
    return "\n".join(out)


def render_group(g: Group, lang: str = "en") -> str:
    body = "\n".join(f"- {line}" for line in g.lines) or t(lang, "(nothing to show)", "(nichts anzuzeigen)")
    return f"{g.title}: {g.summary}\n{body}"


def answer(src: Sources, lang: str = "en", group: str = "") -> str:
    """The text for `/status all [group]` and the tool."""
    if group.strip():
        key = find_group(group)
        if not key:
            return t(
                lang,
                "Unknown group. Use: features, automations, settings, sharing.",
                "Unbekannte Gruppe. Möglich: Funktionen, Automatik, Einstellungen, Teilen.",
            )
        return render_group(build(src, lang, key)[0], lang)
    return render(build(src, lang), lang, src.instance)
