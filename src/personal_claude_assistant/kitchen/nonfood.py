"""Non-food from supermarket receipts (deodorant, bin bags, sponges...): it goes to the "household" location,
which the food logic (recipe coverage, cookable, use-it-up / expiring, eat soon, default best-before) skips.

A product is non-food when its category says so, else when a keyword (DE + EN, umlaut-free) is a word, word
start or word end of its name. Energy drinks and other drinks stay food. Config ``kitchen.nonfood_keywords``
adds keywords."""

from __future__ import annotations

from collections.abc import Iterable

from .units import name_key

HOUSEHOLD = "household"

NONFOOD_CATEGORIES = frozenset(
    {"household", "haushalt", "drugstore", "drogerie", "hygiene", "cosmetics", "kosmetik", "cleaning",
     "putzmittel", "nonfood", "non food", "bathroom", "bad", "pet care"}
)  # fmt: skip

NONFOOD_KEYWORDS = frozenset(
    {
        # body care
        "deo", "deodorant", "deospray", "deoroller", "shampoo", "conditioner", "spuelung", "duschgel",
        "shower gel", "zahnpasta", "zahncreme", "toothpaste", "zahnbuerste", "toothbrush", "seife", "soap",
        "handseife", "bodylotion", "hautcreme", "handcreme", "gesichtscreme", "rasierer", "razor",
        "rasierschaum", "wattepads", "wattestaebchen", "tampons", "taschentuecher", "tissues",
        "pflaster", "mundspuelung",
        # cleaning + kitchen supplies
        "muellbeutel", "muellsack", "muellsaecke", "bin bags", "bin bag", "trash bags", "schwamm",
        "schwaemme", "sponge", "sponges", "spuelmittel", "dish soap", "spuelmaschinentabs", "spueltabs",
        "geschirrspueltabs", "waschmittel", "detergent", "weichspueler", "reiniger", "cleaner",
        "allzweckreiniger", "glasreiniger", "wc reiniger", "entkalker", "toilettenpapier", "klopapier",
        "toilet paper", "kuechenrolle", "kitchen roll", "paper towels", "alufolie", "frischhaltefolie",
        "backpapier", "gefrierbeutel", "zip beutel", "servietten", "napkins", "kerzen", "candles",
        # gadgets
        "batterie", "batterien", "battery", "batteries", "leuchte", "lampe", "lamp", "gluehbirne",
        "leuchtmittel", "light bulb", "led",
    }
)  # fmt: skip
"""Umlaut-free lowercase keys ("Müllbeutel" -> "muellbeutel")."""

_FOOD_GUARD = frozenset(
    {"energy", "drink", "getraenk", "creme fraiche", "eiscreme", "sahnecreme", "schwammerl"}
)
"""Names with these words stay food even when a keyword also matches ("Creme fraiche", "Energy Drink")."""


def keywords(extra: Iterable[str] = ()) -> frozenset[str]:
    return NONFOOD_KEYWORDS | {k for k in (name_key(x) for x in extra) if k}


def is_nonfood(name: str, category: str | None = None, extra: Iterable[str] = ()) -> bool:
    """True for household / drugstore products (by category, else by a keyword in the name)."""
    if name_key(category or "") in NONFOOD_CATEGORIES:
        return True
    key = name_key(name)
    if not key:
        return False
    padded = f" {key} "
    if any(f" {g}" in padded for g in _FOOD_GUARD):
        return False
    words = key.split()
    for kw in keywords(extra):
        if " " in kw:
            if f" {kw} " in padded:
                return True
        elif kw in words or (len(kw) >= 5 and any(w.startswith(kw) or w.endswith(kw) for w in words)):
            return True
    return False
