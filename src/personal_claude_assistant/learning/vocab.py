"""Life-vocabulary extractor: bare German words from shopping, recipes, event titles and routes.

Only single words leave this module (no sentences, no context). Privacy filters drop e-mail
addresses, URLs, anything with digits, street/address words, caller-supplied names and, for
calendar titles, everything after a person/place marker ("mit", "bei", "in", "@", ...).
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable

_WORD = re.compile(r"[A-Za-zÄÖÜäöüß]+(?:-[A-Za-zÄÖÜäöüß]+)*")
_UNITS = {"g", "kg", "ml", "l", "el", "tl", "stk", "stück", "packung", "pck", "dose", "bund", "prise",
          "ca", "etwa", "und", "oder", "mit", "ohne", "für", "von", "der", "die", "das", "ein", "eine",
          "zum", "zur", "nach", "aus", "den", "dem", "des", "zu", "im", "am", "um", "an", "auf"}  # fmt: skip
_PERSON_PLACE_MARKERS = {"mit", "bei", "in", "im", "von", "für", "@", "at", "with", "bei:", "–", "-", "|"}
_ADDRESS_END = ("straße", "strasse", "str", "allee", "gasse", "chaussee", "damm", "ufer")
_MIN_LEN = 3
# Event titles mix types with names/places, so only these type words may leave (extend via event_types).
EVENT_TYPES = frozenset({
    "zahnarzt", "arzt", "termin", "meeting", "besprechung", "geburtstag", "training", "sport", "yoga",
    "friseur", "urlaub", "flug", "zug", "konzert", "kino", "essen", "abendessen", "mittagessen",
    "frühstück", "hochzeit", "party", "prüfung", "vorlesung", "seminar", "kurs", "unterricht",
    "werkstatt", "inspektion", "putzen", "einkaufen", "wäsche", "umzug", "besuch", "treffen",
    "telefonat", "geschenk", "abgabe", "fahrrad", "auto", "reise", "ausflug", "wanderung",
})  # fmt: skip


def _bad_token(raw: str) -> bool:
    return any(c.isdigit() for c in raw) or "@" in raw or "://" in raw or raw.lower().startswith("www")


def _words(text: str, *, cut_markers: bool = False) -> list[str]:
    out: list[str] = []
    for raw in text.split():
        if cut_markers and raw.lower().strip(",:;") in _PERSON_PLACE_MARKERS:
            break  # the rest of an event title is people or places
        if _bad_token(raw):
            continue
        out.extend(_WORD.findall(raw))
    return out


def extract_vocab(
    *,
    shopping: Iterable[str] = (),
    ingredients: Iterable[str] = (),
    events: Iterable[str] = (),
    route_words: Iterable[str] = (),
    known: Collection[str] = (),
    blocklist: Collection[str] = (),
    event_types: Collection[str] = (),
    limit: int = 30,
) -> list[str]:
    """Deduplicated bare words not in ``known``; ``blocklist`` holds names/places to never emit."""
    known_cf = {k.casefold() for k in known}
    types_cf = EVENT_TYPES | {e.casefold() for e in event_types}
    block_cf = {b.casefold() for b in blocklist}
    # a blocked name may be part of a longer token ("Annas" -> block "anna")
    seen: set[str] = set()
    out: list[str] = []

    def keep(word: str) -> None:
        cf = word.casefold()
        if (
            len(cf) < _MIN_LEN
            or cf in _UNITS
            or cf in known_cf
            or cf in seen
            or cf.endswith(_ADDRESS_END)
            or any(cf == b or cf.rstrip("s") == b for b in block_cf)
            or word.isupper()
        ):
            return
        seen.add(cf)
        out.append(word)

    for items, is_event in ((shopping, False), (ingredients, False), (events, True), (route_words, False)):
        for item in items:
            for w in _words(item, cut_markers=is_event):
                if not is_event or w.casefold() in types_cf:
                    keep(w)
    return out[:limit]
