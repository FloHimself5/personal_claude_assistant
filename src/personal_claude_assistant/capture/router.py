"""Quick-capture rules: one line of text -> where it belongs. Pure and local (no model, no I/O).

Order: explicit prefix, "idea:", a time phrase (reminder), shopping words/units, todo wording; anything else
is a low-confidence note (the service may then ask the model). German and English."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from ..ideas.service import ANNOY_PREFIX, ANNOYANCE
from ..kitchen.units import parse_item

KINDS = ("shopping", "reminder", "idea", "todo", "note")


@dataclass
class Route:
    kind: str
    text: str
    confidence: str = "high"  # "high" | "low"
    due: str | None = None  # reminder: "YYYY-MM-DD HH:MM"
    items: list[tuple[str, float | None, str | None]] = field(default_factory=list)  # shopping
    rule: str = ""
    tag: str = ""  # idea: tag for the ideas inbox ("annoyance")


_PREFIX = re.compile(r"^\s*([A-Za-zäöüÄÖÜ\- ]{2,16}?)\s*[:：]\s*(.+)$", re.S)
_PREFIXES = {
    "idea": "idea", "idee": "idea", "ideen": "idea",
    "todo": "todo", "to-do": "todo", "to do": "todo", "aufgabe": "todo", "task": "todo",
    "shopping": "shopping", "einkauf": "shopping", "einkaufen": "shopping", "einkaufsliste": "shopping",
    "buy": "shopping", "kaufen": "shopping", "besorgen": "shopping",
    "note": "note", "notiz": "note", "merken": "note",
    "remind": "reminder", "reminder": "reminder", "erinnerung": "reminder", "erinnern": "reminder",
}  # fmt: skip
_LEAD = re.compile(
    r"^\s*(?:remind me(?: to)?|erinnere? mich(?: daran)?(?:,)?(?: zu)?|erinner mich|bitte)\s+", re.I
)
_SHOP_VERB = re.compile(r"^\s*(?:buy|get|kaufen|kauf|besorge?|einkaufen|kaufe)\s+(?:mir\s+)?(.+)$", re.I)
_SHOP_LIST = re.compile(
    r"\s*(?:(?:auf|to|on)\s+(?:die|the|meine|my)\s+(?:einkaufsliste|shopping ?list|liste|list))\s*$", re.I
)
_SHOP_LIST_ADD = re.compile(
    r"^\s*(?:(?:setz|pack|schreib|add|put)\w*\s+)(.+?)\s+(?:auf|to|on)\s+(?:die|the|meine|my)\s+"
    r"(?:einkaufsliste|shopping ?list|liste|list)\s*$",
    re.I,
)
GROCERIES = frozenset(
    """milch milk eier eggs brot bread butter käse cheese joghurt yogurt quark sahne mehl flour zucker sugar
    salz salt nudeln pasta reis rice kartoffeln potatoes zwiebeln onions tomaten tomatoes äpfel apples
    bananen bananas gurke paprika salat lettuce wasser water saft juice kaffee coffee tee tea öl oil essig
    schinken ham wurst fleisch meat hähnchen chicken fisch fish lachs salmon müsli haferflocken oats
    schokolade chocolate toilettenpapier klopapier spülmittel shampoo zahnpasta seife butter""".split()
)
_INFINITIVES = re.compile(
    r"\b(?:anrufen|bezahlen|buchen|schreiben|bestellen|abholen|erledigen|kündigen|checken|prüfen|"
    r"vereinbaren|absagen|zusagen|abgeben|zurückrufen|ausdrucken|abschicken|schicken|senden|waschen|"
    r"putzen|aufräumen|reparieren|beantragen|erneuern|überweisen|mailen|melden|planen|organisieren)\s*[.!]?\s*$",
    re.I,
)
_IMPERATIVE = re.compile(
    r"^\s*(?:call|email|e-mail|text|send|book|pay|fix|write|check|clean|wash|cancel|renew|schedule|order|"
    r"pick up|return|submit|file|print|organize|plan|prepare|finish|update|reply|ask|ruf|schreib|bezahl|"
    r"buch|bestell|hol|schick|prüf|erledige|vergiss nicht|don't forget|do not forget|need to|muss|must)\b",
    re.I,
)
_TODO_LEAD = re.compile(r"^\s*(?:to-?do|to do|aufgabe)\b[\s:,-]*", re.I)

_QTY_START = re.compile(r"^\s*\d+(?:[.,]\d+)?\s*(?:x\b|[a-zA-ZäöüÄÖÜ]+\.?)?\s*\S", re.I)

_DAY_WORDS = {
    "heute": 0, "today": 0, "morgen": 1, "tomorrow": 1, "übermorgen": 2,
}  # fmt: skip
_WEEKDAYS = {
    "montag": 0, "monday": 0, "dienstag": 1, "tuesday": 1, "mittwoch": 2, "wednesday": 2,
    "donnerstag": 3, "thursday": 3, "freitag": 4, "friday": 4, "samstag": 5, "saturday": 5,
    "sonntag": 6, "sunday": 6,
}  # fmt: skip
_REL = re.compile(
    r"\b(?:in|nach)\s+(\d+(?:[.,]\d+)?)\s*(min(?:ute[n]?|s)?|m|h|std\.?|stunden?|hours?|hrs?|tage?n?|days?)\b",
    re.I,
)
_CLOCK_STRICT = re.compile(r"\b(?:um|at|gegen)\s+(\d{1,2})(?:[:.](\d{2}))?\s*(uhr|am|pm|h)?\b", re.I)
_COLON_TIME = re.compile(r"\b(\d{1,2}):(\d{2})\s*(am|pm|uhr)?\b", re.I)
_UHR = re.compile(r"\b(\d{1,2})()\s*(uhr)\b", re.I)


def _strip(text: str, span: tuple[int, int]) -> str:
    out = (text[: span[0]] + " " + text[span[1] :]).strip(" ,.-")
    return " ".join(out.split())


def parse_when(text: str, now: datetime) -> tuple[datetime, str] | None:
    """A time phrase in `text` -> (due, text without the phrase), None when there is none.

    "in 20 min", "um 18:30", "at 5pm", "morgen", "morgen um 9", "freitag 14 Uhr". A bare day means 09:00."""
    rel = _REL.search(text)
    if rel:
        n = float(rel.group(1).replace(",", "."))
        unit = rel.group(2).lower()
        delta = (
            timedelta(days=n)
            if unit.startswith(("tag", "day"))
            else timedelta(hours=n)
            if unit.startswith(("h", "std", "stund", "hour"))
            else timedelta(minutes=n)
        )
        due = (now + delta).replace(second=0, microsecond=0)
        return due, _strip(text, rel.span())
    rest, day_offset, day_found = text, 0, False
    low = text.lower()
    for word, off in {**_DAY_WORDS, **_WEEKDAYS}.items():
        m = re.search(rf"\b{word}\b", low)
        if m:
            if word in _WEEKDAYS:
                off = (_WEEKDAYS[word] - now.weekday()) % 7 or 7
            day_offset, day_found = off, True
            rest = _strip(rest, m.span())
            break
    hour = minute = None
    m = _COLON_TIME.search(rest) or _CLOCK_STRICT.search(rest) or (_UHR.search(rest) if day_found else None)
    if m:
        hour, minute, suffix = int(m.group(1)), int(m.group(2) or 0), (m.group(3) or "").lower()
        if suffix == "pm" and hour < 12:
            hour += 12
        if suffix == "am" and hour == 12:
            hour = 0
        if hour > 23 or minute > 59:
            return None
        rest = _strip(rest, m.span())
    if hour is None and (not day_found or day_offset == 0):
        return None  # a bare "today" is not a reminder
    if hour is None:
        hour, minute = 9, 0
    due = (now + timedelta(days=day_offset)).replace(hour=hour, minute=minute or 0, second=0, microsecond=0)
    if not day_found and due <= now:
        due += timedelta(days=1)
    return due, rest


def _shopping_items(body: str) -> list[tuple[str, float | None, str | None]]:
    parts = [p.strip() for p in re.split(r",|;|\n|\s+und\s+|\s+and\s+|\s*&\s*", body) if p.strip()]
    return [(n, q, u) for n, q, u in (parse_item(p) for p in parts) if n]


def _looks_like_groceries(text: str) -> bool:
    """Every part is a short item and at least one has a quantity or is a known grocery word."""
    parts = [p.strip() for p in re.split(r",|;|\n|\s+und\s+|\s+and\s+", text) if p.strip()]
    if not parts or len(parts) > 12 or any(len(p.split()) > 4 for p in parts):
        return False
    known = any(w in GROCERIES for p in parts for w in re.findall(r"[a-zäöüß]+", p.lower()))
    qty = any(_QTY_START.match(p) and not re.match(r"^\d{1,2}[:.]\d{2}\b", p) for p in parts)
    return known or (qty and not _IMPERATIVE.match(text))


def route(text: str, now: datetime | None = None) -> Route:
    now = now or datetime.now()
    raw = " ".join(text.split())
    if not raw:
        raise ValueError("empty text")
    if (am := ANNOY_PREFIX.match(raw)) is not None:
        return Route("idea", am["t"].strip(), rule="prefix annoyance", tag=ANNOYANCE)
    pm = _PREFIX.match(raw)
    forced = _PREFIXES.get(pm.group(1).strip().lower()) if pm else None
    body = pm.group(2).strip() if forced and pm else raw
    if forced == "idea":
        return Route("idea", body, rule="prefix idea")
    if forced == "note":
        return Route("note", body, rule="prefix note")
    if forced == "shopping":
        return Route("shopping", body, items=_shopping_items(body), rule="prefix shopping")
    if forced in (None, "reminder", "todo"):
        body = _LEAD.sub("", body) if forced != "todo" else body
        when = parse_when(body, now)
        if when and forced != "todo":
            due, what = when
            what = re.sub(r"^(?:to|zu|dass|an)\s+", "", what, flags=re.I)
            return Route("reminder", what or body, due=f"{due:%Y-%m-%d %H:%M}", rule="time phrase")
        if forced == "todo":
            return Route("todo", body, rule="prefix todo")
        if forced == "reminder":
            return Route("todo", body, rule="reminder without time")
    m = _SHOP_LIST_ADD.match(body)
    if m:
        return Route("shopping", m.group(1), items=_shopping_items(m.group(1)), rule="list phrase")
    if _SHOP_LIST.search(body):
        item = _SHOP_LIST.sub("", body)
        return Route("shopping", item, items=_shopping_items(item), rule="list phrase")
    m = _SHOP_VERB.match(body)
    if m and _looks_like_groceries(m.group(1)):
        return Route("shopping", m.group(1), items=_shopping_items(m.group(1)), rule="buy verb")
    if _TODO_LEAD.match(body):
        return Route("todo", _TODO_LEAD.sub("", body), rule="todo word")
    if _IMPERATIVE.match(body) or _INFINITIVES.search(body):
        return Route("todo", body, rule="imperative")
    if _looks_like_groceries(body):
        return Route("shopping", body, items=_shopping_items(body), rule="grocery words")
    return Route("note", body, confidence="low", rule="fallback")
