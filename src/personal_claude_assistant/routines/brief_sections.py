"""The sectioned morning brief: an ordered list of {key, title, icon, lines, priority} (plus ``items`` for
todos), chosen per day type (weekday / weekend / travel) and per-section switches.

Pure functions over the same facts the card uses; no model call. The app renders the sections, the chat
text and the spoken text are derived from them."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from . import brief_rules as rules
from .compose import _mail_sentence, _market_lines

ORDER = (
    "alerts", "weather", "appointments", "todos", "parcels", "eatsoon", "mail", "health", "money", "foryou",
    "app",
)  # fmt: skip
"""Fixed display order. ``chat`` is a switch only (the short chat message), not a section."""
SWITCHES = (*ORDER, "chat")
DEFAULT_SWITCHES = {k: k != "chat" for k in SWITCHES}
TITLES = {
    "alerts": "Alerts", "weather": "Weather", "appointments": "Appointments", "todos": "Todos",
    "parcels": "Parcels", "eatsoon": "Eat soon", "mail": "Mail", "health": "Health", "money": "Money",
    "foryou": "For you",
    "app": "Today",
}  # fmt: skip
ICONS = {
    "alerts": "alert", "weather": "weather", "appointments": "calendar", "todos": "check", "parcels": "box",
    "eatsoon": "fridge", "mail": "mail", "health": "heart", "money": "coins", "foryou": "star", "app": "sun",
}  # fmt: skip
PRIORITY = {
    "alerts": 100, "appointments": 90, "todos": 80, "weather": 60, "mail": 55, "parcels": 50, "app": 45,
    "eatsoon": 42, "health": 40, "money": 35, "foryou": 20,
}  # fmt: skip
ACTIONABLE = {"alerts", "appointments", "todos", "mail", "app", "eatsoon"}
"""Sections that stay on an adaptive day even when nothing changed since yesterday."""
WEEKEND_OFF = {"mail", "money"}
TRAVEL_ON = {"alerts", "weather", "appointments", "parcels", "app"}
WEEKEND_LINES = 2
MAX_LINES = 4


@dataclass
class BriefSection:
    key: str
    title: str
    icon: str
    lines: list[str]
    priority: int
    items: list[dict[str, Any]] = field(default_factory=list)

    def as_dict(self, why: str = "") -> dict[str, Any]:
        # `heading` / `why` keep the previous snapshot shape readable for the current app
        d: dict[str, Any] = {
            "key": self.key, "title": self.title, "heading": self.title, "icon": self.icon,
            "lines": self.lines, "priority": self.priority, "why": why,
        }  # fmt: skip
        if self.items:
            d["items"] = self.items
        return d


def day_type(now: datetime, travel: bool = False) -> str:
    return "travel" if travel else "weekend" if now.weekday() >= 5 else "weekday"


def resolve_switches(cfg: dict[str, bool] | None, prefs: dict[str, bool] | None) -> dict[str, bool]:
    """defaults < config.yaml `sections` < the person's prefs."""
    out = dict(DEFAULT_SWITCHES)
    for src in (cfg, prefs):
        out.update({k: bool(v) for k, v in (src or {}).items() if k in SWITCHES})
    return out


def _appointments(events: list[dict[str, Any]], leave: dict[str, Any] | None, weekend: bool) -> list[str]:
    evs = [e for e in events if not (weekend and e.get("kind") == "work")]
    first = rules.timed(evs)
    lines: list[str] = []
    if first:
        e = first[0]
        lines.append(f"{e['start']} {e['title']}" + (f" ({e['location']})" if e.get("location") else ""))
        if len(first) > 1:
            lines.append(f"+{len(first) - 1} more today")
    elif all_day := [e for e in evs if e.get("all_day")]:
        lines.append(f"All day: {all_day[0]['title']}")
    if lines and (lv := rules.leave_text(leave)):
        lines.append(lv[0].upper() + lv[1:])
    return lines


def _todos(t: dict[str, Any], n: int) -> tuple[list[str], list[dict[str, Any]]]:
    lines, items = _todo_focus(t, n)
    if slipped := t.get("slipped"):
        lines.append(f"{len(slipped)} slipped: move them to tomorrow?")
    return lines, items


def _todo_focus(t: dict[str, Any], n: int) -> tuple[list[str], list[dict[str, Any]]]:
    focus = list(t.get("focus") or [])[:n]
    if focus:
        lines = [x["text"] + (f" (overdue, {x['due']})" if x.get("overdue") else "") for x in focus]
        if more := int(t.get("more") or 0):
            lines.append(f"+{more} more open")
        keys = ("id", "text", "due", "priority", "project", "overdue")
        return lines, [{k: x.get(k) for k in keys} for x in focus]
    return [str(x) for x in [*t.get("overdue", []), *t.get("today", [])][:n]], []


def build(
    facts: dict[str, Any],
    now: datetime,
    *,
    one_line: str = "",
    weather_line: str = "",
    week: list[str] | None = None,
    slept: list[str] | None = None,
    alerts: list[str] | None = None,
    changed: set[str] | None = None,
    switches: dict[str, bool] | None = None,
    travel: bool = False,
    travel_lines: list[str] | None = None,
) -> list[BriefSection]:
    """Ordered sections for the day type. Empty sections are left out; on a weekend (and in travel mode)
    work-ish sections go and a section without change or action is omitted."""
    sw = switches or DEFAULT_SWITCHES
    kind = day_type(now, travel)
    weekend = kind == "weekend"
    cap = WEEKEND_LINES if weekend else MAX_LINES
    events: list[dict[str, Any]] = facts.get("events") or []
    raw: dict[str, tuple[list[str], list[dict[str, Any]]]] = {
        "alerts": (list(alerts or []), []),
        "weather": ([weather_line] if weather_line else [], []),
        "appointments": (
            (list(travel_lines or [])[: MAX_LINES + 4], [])
            if travel
            else (_appointments(events, facts.get("leave"), weekend), [])
        ),
        "todos": _todos(facts.get("todos") or {}, 2 if weekend else 3),
        "parcels": ([str(x) for x in facts.get("parcels") or []], []),
        "eatsoon": ([str(x) for x in facts.get("eat_soon") or []], []),
        "health": ([str(x) for x in [*(facts.get("health") or []), *(facts.get("training_next") or [])]], []),
        "foryou": ([str(x) for x in facts.get("for_you") or []], []),
        "app": ([x for x in (one_line, *(week or []), *(slept or [])) if x], []),
    }
    m = facts.get("mail") or {}
    mail = [_mail_sentence(i) for i in [*(m.get("important") or []), *(m.get("needs_reply") or [])][:3]]
    if m.get("needs_reply"):
        mail.insert(0, f"{len(m['needs_reply'])} need a reply")
    raw["mail"] = (mail, [])
    st = facts.get("stocks")
    notable = isinstance(st, dict) and (
        abs((st.get("total") or {}).get("day_pct") or 0) >= 2
        or any(abs(p.get("day_pct") or 0) >= 3 for p in st.get("positions", []))
    )
    raw["money"] = ([str(x) for x in facts.get("money") or []] + (_market_lines(st) if notable else []), [])
    out: list[BriefSection] = []
    for key in ORDER:
        lines, its = raw[key]
        if not lines or not sw.get(key, True):
            continue
        if kind == "travel" and key not in TRAVEL_ON:
            continue
        if weekend and key in WEEKEND_OFF:
            continue
        if kind != "weekday" and key not in ACTIONABLE and changed is not None and key not in changed:
            continue
        out.append(BriefSection(key, TITLES[key], ICONS[key], lines[:cap], PRIORITY[key], its))
    return out


def context_line(now: datetime, shape: str, one_line: str, travel: bool = False) -> str:
    """One line at the top: the day and what matters most."""
    head = f"{now:%A}" + (" (travel)" if travel else "")
    bits = [b.rstrip(".") for b in (shape, one_line) if b]
    return head + (": " + ". ".join(bits) + "." if bits else ".")


def chat_text(context: str, sections: list[BriefSection], switches: dict[str, bool]) -> str:
    """The chat message. `chat` switch off (default): one line and a pointer to the app (the card is not
    repeated); on: the sections as plain lines."""
    if not switches.get("chat"):
        return f"{context}\nOpen the app for the card."
    parts = [context]
    for s in sections:
        parts.append(f"**{s.title}**")
        parts.extend(f"- {x}" for x in s.lines)
    return "\n".join(parts)


_EMOJI = re.compile("[←-⯿️‍\U0001f000-\U0001faff]")
_LEAD = {
    "alerts": "Heads up: ", "weather": "Weather: ", "appointments": "First up: ", "todos": "Your focus: ",
    "mail": "Mail: ", "parcels": "Parcels: ", "eatsoon": "Eat soon: ", "health": "Health: ",
    "money": "Money: ", "foryou": "For you: ",
}  # fmt: skip


def plain(text: str) -> str:
    """No emoji, symbols or markdown: fit for a text-to-speech voice."""
    text = _EMOJI.sub("", text).replace("**", "").replace("·", ",")
    text = re.sub(r"(\d)[–-](\d)", r"\1 to \2", text)
    text = "".join(c for c in text if not unicodedata.category(c).startswith("S"))
    return re.sub(r"\s+([,.])", r"\1", re.sub(r"\s+", " ", text)).strip()


def spoken(context: str, sections: list[BriefSection]) -> str:
    """Short sentences for the app's TTS ("read it to me"): one sentence per section, at most 3 lines."""
    sentences = [f"Good morning. {plain(context)}"]
    for s in sections:
        if s.key == "app":
            continue
        lines = [x for x in (plain(x).rstrip(".") for x in s.lines[:3]) if x]
        if lines:
            sentences.append(_LEAD.get(s.key, "") + ". ".join(lines) + ".")
    return " ".join(sentences)
