# ruff: noqa: E501
"""Fast-path intent "lists": "add socks to the packing list" / "Socken auf die Packliste" / "tick passport on
packing" / "show packing". Runs only when the named list EXISTS (normalised name); an unknown list, the shopping
list (kitchen), a second clause or an item that is not one clear match all fall through to Claude."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .service import FastPath, Plan

MAX_WORDS = 5
SHOPPING = re.compile(r"einkauf|shopping|grocer|supermarkt", re.I)
NOT_AN_ITEM = frozenset(
    "i ich we wir you du er sie es he she they was what wie how wo where kann kannst can could muss must "
    "soll should bitte please".split()
)
_CLAUSE = re.compile(r"[;:?!]|\b(?:then|dann|danach|aber|but|if|wenn|weil|because|oder|or)\b", re.I)
_ART = r"(?:(?:the|my|our|die|der|das|dem|den|meine|meiner|unsere|unserer)\s+)?"
_PRE = r"^(?:(?:please|bitte)\s+)?"
_SPLIT = re.compile(r"\s*(?:,|&|\band\b|\bund\b)\s*", re.I)
_TICK = (
    (re.compile(_PRE + r"(?:un)?(?:tick|check)(?:\s+off)?\s+(?P<i>.+?)\s+(?:on|from|off|in)\s+" + _ART + r"(?P<l>.+)$", re.I), "en"),
    (re.compile(_PRE + r"(?:hake?|hak|streiche?)\s+(?P<i>.+?)\s+(?:auf|von|in|bei)\s+" + _ART + r"(?P<l>.+?)(?:\s+ab)?$", re.I), "de"),
)  # fmt: skip
_ADD = (
    (re.compile(_PRE + r"(?:add|put)\s+(?P<i>.+?)\s+(?:to|on|onto|in|into)\s+" + _ART + r"(?P<l>.+)$", re.I), "en"),
    (re.compile(_PRE + r"(?:f[uü]ge|setze?|schreibe?|tu|tue|pack)\s+(?P<i>.+?)\s+(?:zu|zur|auf|in)\s+" + _ART + r"(?P<l>.+?)(?:\s+hinzu)?$", re.I), "de"),
    (re.compile(r"^(?P<i>.+?)\s+(?:auf|zur|in)\s+(?:die|der|das|meine|unsere)\s+(?P<l>.+)$", re.I), "de"),
    (re.compile(r"^(?P<i>.+?)\s+(?:on|to)\s+(?:the|my|our)\s+(?P<l>.+)$", re.I), "en"),
)  # fmt: skip
_SHOW = (
    (re.compile(_PRE + r"(?:show|open|display)(?:\s+me)?\s+" + _ART + r"(?P<l>.+)$", re.I), "en"),
    (re.compile(r"^what(?:'s| is)\s+on\s+" + _ART + r"(?P<l>.+)$", re.I), "en"),
    (re.compile(_PRE + r"(?:zeig|zeige|[oö]ffne)(?:\s+mir)?\s+" + _ART + r"(?P<l>.+)$", re.I), "de"),
    (re.compile(r"^was\s+steht\s+(?:auf|in)\s+" + _ART + r"(?P<l>.+)$", re.I), "de"),
)  # fmt: skip


def _words_ok(s: str) -> bool:
    w = s.lower().split()
    return 0 < len(w) <= MAX_WORDS and not (NOT_AN_ITEM & set(w[:1])) and not _CLAUSE.search(s)


def _list_ref(fp: FastPath, name: str) -> str | None:
    name = name.strip(" .,!")
    if not name or len(name.split()) > 3 or SHOPPING.search(name):
        return None
    return fp.lists.find(name)


def _first(patterns, text):
    for rx, lang in patterns:
        if m := rx.match(text):
            yield m, lang


def plan(fp: FastPath, text: str) -> Plan | None:
    from .service import Plan, _strip_articles, _t

    svc = fp.lists
    t = " ".join(text.strip().rstrip(".!").split())
    if not t or len(t) > 160 or "\n" in text.strip():
        return None
    # show
    for m, lang in _first(_SHOW, t):
        ref = _list_ref(fp, m["l"])
        if ref:

            async def show(ref=ref) -> str:
                return svc.render(ref)

            return Plan("lists", lang, ("lists", "show", ref), show)
    # tick / untick
    for m, lang in _first(_TICK, t):
        ref = _list_ref(fp, m["l"])
        item = _strip_articles(m["i"])
        if not ref or not _words_ok(item) or (_SPLIT.search(item) and "," in item):
            continue
        it = svc.match_item(ref, item)
        if it is None:
            return None
        untick = bool(re.match(r"^(?:(?:please|bitte)\s+)?un", t, re.I))
        done = not untick

        async def tick(ref=ref, iid=it["id"], done=done, lang=lang) -> str:
            r = svc.tick(ref, iid, done)
            return _t(
                lang,
                f"{'Ticked' if done else 'Unticked'} {r['text']}.",
                f"{'Abgehakt' if done else 'Wieder offen'}: {r['text']}.",
            )

        return Plan("lists", lang, ("lists", "tick", ref, it["id"], done), tick)
    # add
    for m, lang in _first(_ADD, t):
        ref = _list_ref(fp, m["l"])
        if not ref:
            continue
        parts = [_strip_articles(p) for p in _SPLIT.split(m["i"]) if p.strip()]
        if not 0 < len(parts) <= 8 or not all(_words_ok(p) and len(p) <= 60 for p in parts):
            return None

        async def add(ref=ref, parts=parts, lang=lang) -> str:
            added = svc.add(ref, parts)
            names = ", ".join(i["text"] for i in added)
            lname = svc.view(ref)["name"]
            return _t(lang, f"Added to {lname}: {names}.", f"Auf {lname}: {names}.")

        return Plan("lists", lang, ("lists", "add", ref, tuple(p.lower() for p in parts)), add)
    return None
