"""Sentence templates (German + English) with slots, compiled to regexes; no ML, no dependency.

Template syntax (words separated by spaces): ``[x y]`` optional, ``(a|b c)`` alternatives (nestable),
``{slot}`` a slot (see SLOTS). A template must match the whole (cleaned) message; slot values are checked
against live data later (intents.py), so a match here is only a candidate.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

NUM_WORDS = {
    "a": 1, "an": 1, "one": 1, "ein": 1, "eine": 1, "einer": 1, "einen": 1,
    "two": 2, "zwei": 2, "three": 3, "drei": 3, "four": 4, "vier": 4, "five": 5, "fünf": 5, "fuenf": 5,
    "ten": 10, "zehn": 10, "fifteen": 15, "fünfzehn": 15, "fuenfzehn": 15, "twenty": 20, "zwanzig": 20,
    "thirty": 30, "dreißig": 30, "dreissig": 30,
    "half a": 0.5, "half an": 0.5, "eine halbe": 0.5, "einer halben": 0.5, "einen halben": 0.5,
}  # fmt: skip
_NUM_ALT = "|".join(sorted((re.escape(w).replace(r"\ ", r"\s+") for w in NUM_WORDS), key=len, reverse=True))
UNIT_MINUTES = {"sec": 1 / 60, "sek": 1 / 60, "min": 1, "hour": 60, "hr": 60, "stund": 60, "std": 60}

SLOTS = {
    "onoff": r"(?P<onoff>on|off|an|aus|ein)",
    "pct": r"(?P<pct>\d{1,3})\s*(?:%|percent|prozent)?",
    "n": rf"(?P<n>\d{{1,4}}(?:[.,]\d)?|{_NUM_ALT})",
    "unit": r"(?P<unit>seconds?|secs?|minutes?|mins?|hours?|hrs?|sekunden?|minuten?|min|stunden?|std)",
    "room": r"(?P<room>.+?)",
    "items": r"(?P<items>.+?)",
    "product": r"(?P<product>.+?)",
    "what": r"(?P<what>.+?)",
}

ON_WORDS = {"on": True, "an": True, "ein": True, "off": False, "aus": False}
_LIGHT = "(light|lights|lamp|lamps)"
_LICHT = "(licht|lichter|lampe|lampen|beleuchtung)"
_MACH = "(schalte|schalt|mach|mache)"
_IN_DE = "(im|in der|in dem|in)"
_SHOP_EN = "(shopping list|grocery list|groceries|list)"
_SHOP_DE = "(einkaufsliste|liste)"

# (intent, lang, template)
TEMPLATES: list[tuple[str, str, str]] = [
    # -- lights -------------------------------------------------------------------------------
    ("lights", "en", f"(turn|switch) {{onoff}} all [the] {_LIGHT}"),
    ("lights", "en", f"all [the] {_LIGHT} {{onoff}}"),
    ("lights", "en", f"(turn|switch) {{onoff}} [the] {{room}} {_LIGHT}"),
    ("lights", "en", f"(turn|switch) [the] {{room}} {_LIGHT} {{onoff}}"),
    ("lights", "en", f"(turn|switch) {{onoff}} [the] {_LIGHT} in [the] {{room}}"),
    ("lights", "en", f"(turn|switch) [the] {_LIGHT} in [the] {{room}} {{onoff}}"),
    ("lights", "en", "(turn|switch) {onoff} [the] {room}"),
    ("lights", "en", "(turn|switch) [the] {room} {onoff}"),
    ("lights", "en", f"[the] {{room}} {_LIGHT} {{onoff}}"),
    ("lights", "en", f"(dim|set) [the] {{room}} [{_LIGHT}] to {{pct}}"),
    ("lights", "en", f"(dim|set) [the] {_LIGHT} in [the] {{room}} to {{pct}}"),
    ("lights", "de", f"alle {_LICHT} {{onoff}}"),
    ("lights", "de", f"{_MACH} alle {_LICHT} {{onoff}}"),
    ("lights", "de", f"{_MACH} [das|die] {_LICHT} {_IN_DE} {{room}} {{onoff}}"),
    ("lights", "de", f"{_MACH} [das|die|den] {{room}} {{onoff}}"),
    ("lights", "de", f"{_MACH} [das|die] {{room}} {_LICHT} {{onoff}}"),
    ("lights", "de", f"{_LICHT} {_IN_DE} {{room}} {{onoff}}"),
    ("lights", "de", f"{{room}} {_LICHT} {{onoff}}"),
    (
        "lights",
        "de",
        f"(dimme|dimm|stelle|stell|mach|mache) [das|die] {_LICHT} {_IN_DE} {{room}} auf {{pct}}",
    ),
    ("lights", "de", "(dimme|dimm|stelle|stell) [das|die|den] {room} auf {pct}"),
    # -- shopping list ------------------------------------------------------------------------
    ("shopping", "en", f"(add|put) {{items}} (to|on) [the|my] {_SHOP_EN}"),
    ("shopping", "en", f"{{items}} on [the|my] {_SHOP_EN}"),
    ("shopping", "en", "add {items}"),
    ("shopping", "de", f"{{items}} auf (die|meine) {_SHOP_DE}"),
    ("shopping", "de", f"(setz|setze|schreib|schreibe|pack|packe) {{items}} auf (die|meine) {_SHOP_DE}"),
    ("shopping", "de", f"(füg|füge|fueg|fuege) {{items}} (zur|der) {_SHOP_DE} hinzu"),
    ("shopping", "de", "{items} zur (einkaufsliste|liste)"),
    # -- timers -------------------------------------------------------------------------------
    ("timers", "en", "[set|start] [a] timer [for] {n} {unit}"),
    ("timers", "en", "[set|start] [a] {n} {unit} timer"),
    ("timers", "de", "[stell|stelle] [einen|ein] timer (für|fuer|auf) {n} {unit} [stellen]"),
    ("timers", "de", "timer {n} {unit}"),
    ("timers", "de", "[stell|stelle] [einen] {n} {unit} timer [stellen]"),
    # -- reminders ----------------------------------------------------------------------------
    ("reminders", "en", "remind me in {n} {unit} (to|about|of) {what}"),
    ("reminders", "en", "remind me (to|about|of) {what} in {n} {unit}"),
    ("reminders", "de", "(erinnere|erinner) mich in {n} {unit} (an|daran) {what}"),
    ("reminders", "de", "(erinnere|erinner) mich an {what} in {n} {unit}"),
    # -- stock lookup -------------------------------------------------------------------------
    ("stock", "en", "where is [the|my] {product} [in stock]"),
    ("stock", "en", "where are [the|my] {product} [in stock]"),
    ("stock", "en", "(do we|do i) have [any] {product} [in stock|at home|left]"),
    ("stock", "en", "is there [any] {product} (in stock|at home|left)"),
    ("stock", "en", "how much {product} (do we|do i) have [left|in stock]"),
    ("stock", "de", "wo (ist|sind) [der|die|das] {product} [im vorrat]"),
    ("stock", "de", "haben wir [noch] {product} [im vorrat|da|zuhause|zu hause]"),
    ("stock", "de", "habe ich [noch] {product} [im vorrat|da|zuhause|zu hause]"),
    ("stock", "de", "wie viel {product} haben wir [noch]"),
    ("stock", "de", "(ist|sind) [noch] {product} (da|im vorrat)"),
]

_PREFIX = re.compile(
    r"^(?:(?:hey|ok|okay|hallo)\s+)?(?:jarvis\b[,:!]?\s*)?(?:(?:please|bitte)\b[,]?\s*)?", re.I
)
_SUFFIX = re.compile(r"[\s,]*(?:\b(?:please|bitte|thanks|danke)\b)?[\s.!?,]*$", re.I)


_HYPHEN_LIGHT = re.compile(r"(?<=\w)-(?=(?:licht|lichter|lampe|lampen|light|lights|lamp|lamps)\b)", re.I)


def clean(text: str) -> str:
    """One line, no greeting/"please" around it, no closing punctuation; case kept (slot values).
    "TV-Licht" reads as "TV Licht" (a light group name)."""
    t = _HYPHEN_LIGHT.sub(" ", " ".join(text.split()))
    t = _PREFIX.sub("", t, count=1)
    return _SUFFIX.sub("", t, count=1).strip()


def _split_top(s: str, sep: str) -> list[str]:
    out, depth, cur = [], 0, ""
    for ch in s:
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        if ch == sep and depth == 0:
            out.append(cur)
            cur = ""
        else:
            cur += ch
    out.append(cur)
    return [p for p in (x.strip() for x in out) if p] if sep == " " else out


def _rx(template: str) -> str:
    alts = _split_top(template, "|")
    if len(alts) > 1:
        return "(?:" + "|".join(_rx(a) for a in alts) + ")"
    out, lead = "", ""
    for tok in _split_top(template, " "):
        if tok.startswith("["):
            body = _rx(tok[1:-1])
            if out:
                out += rf"(?:\s+{body})?"
            else:
                lead += rf"(?:{body}\s+)?"
            continue
        if tok.startswith("("):
            body = _rx(tok[1:-1])
            body = body if body.startswith("(?:") else f"(?:{body})"
        elif tok.startswith("{"):
            body = SLOTS[tok[1:-1]]
        else:
            body = re.escape(tok)
        out = (out + r"\s+" if out else lead) + body
        lead = ""
    return out


def compile_template(template: str) -> re.Pattern[str]:
    return re.compile(_rx(template), re.I)


@dataclass(frozen=True)
class Candidate:
    intent: str
    lang: str
    slots: dict[str, str]
    template: str
    text: str = ""
    """The cleaned message."""


_COMPILED: list[tuple[str, str, str, re.Pattern[str]]] = [
    (i, lang, t, compile_template(t)) for i, lang, t in TEMPLATES
]


def candidates(text: str, intents: set[str] | None = None) -> list[Candidate]:
    """Every template (of the enabled `intents`) that matches the whole cleaned message."""
    t = clean(text)
    if not t or len(t) > 200 or "\n" in text.strip():
        return []
    out = []
    for intent, lang, tpl, rx in _COMPILED:
        if intents is not None and intent not in intents:
            continue
        if m := rx.fullmatch(t):
            slots = {k: v.strip() for k, v in m.groupdict().items() if v is not None}
            out.append(Candidate(intent, lang, slots, tpl, t))
    return out


def number(value: str) -> float | None:
    v = " ".join(value.lower().split())
    if v in NUM_WORDS:
        return float(NUM_WORDS[v])
    try:
        return float(v.replace(",", "."))
    except ValueError:
        return None


def minutes(n: str, unit: str) -> float | None:
    """ "10", "minutes" -> 10.0; "einer halben", "Stunde" -> 30.0; None when unparsable."""
    q = number(n)
    u = unit.lower()
    factor = next((f for k, f in UNIT_MINUTES.items() if u.startswith(k)), None)
    if q is None or factor is None:
        return None
    return q * factor
