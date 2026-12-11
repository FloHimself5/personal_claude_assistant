# ruff: noqa: E501
"""Categories from the description (E03): local keyword rules, user rules first. No model involved; an unknown
description is "other" and the caller may ask the model to pick one (``is_sure`` False)."""

from __future__ import annotations

import re

CATEGORIES = ("groceries", "restaurant", "home", "transport", "trip", "gifts", "health", "fun", "other")

RULES: dict[str, tuple[str, ...]] = {
    "groceries": (
        "grocer",
        "supermarket",
        "supermarkt",
        "einkauf",
        "lebensmittel",
        "aldi",
        "lidl",
        "rewe",
        "edeka",
        "penny",
        "netto",
        "kaufland",
        "dm",
        "rossmann",
        "bakery",
        "baecker",
        "bäcker",
        "milk",
        "milch",
        "bread",
        "brot",
        "vegetable",
        "gemüse",
        "gemuese",
        "fruit",
        "obst",
        "fleisch",
        "meat",
        "cheese",
        "käse",
        "kaese",
        "food",
        "essen einkaufen",
        "market",
        "markt",
        "kitchen",
        "snacks",
    ),
    "restaurant": (
        "restaurant",
        "dinner",
        "lunch",
        "breakfast",
        "brunch",
        "abendessen",
        "mittagessen",
        "frühstück",
        "fruehstueck",
        "cafe",
        "café",
        "coffee",
        "kaffee",
        "pizza",
        "burger",
        "sushi",
        "döner",
        "doener",
        "takeaway",
        "lieferando",
        "bar",
        "drinks",
        "beer",
        "bier",
        "wine bar",
        "eis",
        "ice cream",
        "kebab",
    ),
    "home": (
        "rent",
        "miete",
        "electricity",
        "strom",
        "gas",
        "water",
        "wasser",
        "internet",
        "wifi",
        "furniture",
        "möbel",
        "moebel",
        "ikea",
        "cleaning",
        "putz",
        "household",
        "haushalt",
        "repair",
        "reparatur",
        "hardware",
        "baumarkt",
        "obi",
        "hornbach",
        "nebenkosten",
        "utilities",
        "rundfunk",
        "insurance",
        "versicherung",
        "laundry",
        "waschmittel",
        "toilet",
        "klopapier",
    ),
    "transport": (
        "train",
        "zug",
        "bahn",
        "ticket",
        "bus",
        "tram",
        "taxi",
        "uber",
        "fuel",
        "petrol",
        "benzin",
        "diesel",
        "tanken",
        "parking",
        "parken",
        "toll",
        "maut",
        "flight",
        "flug",
        "ride",
        "fahrt",
        "car",
        "auto",
        "bike",
        "fahrrad",
        "deutschlandticket",
        "metro",
        "ferry",
        "fähre",
    ),
    "trip": ("hotel", "hostel", "airbnb", "booking", "trip", "reise", "holiday", "urlaub", "camping", "visa"),
    "gifts": ("gift", "present", "geschenk", "flowers", "blumen", "birthday", "geburtstag", "card"),
    "health": (
        "pharmacy",
        "apotheke",
        "doctor",
        "arzt",
        "medicine",
        "medikament",
        "dentist",
        "zahnarzt",
        "health",
        "gesundheit",
        "therapy",
        "optician",
        "optiker",
    ),
    "fun": (
        "cinema",
        "kino",
        "movie",
        "film",
        "concert",
        "konzert",
        "game",
        "spiel",
        "netflix",
        "spotify",
        "museum",
        "party",
        "club",
        "theater",
        "theatre",
        "festival",
        "gym",
        "sport",
        "book",
        "buch",
        "hobby",
        "subscription",
        "abo",
    ),
}
"""Prefix match on lower-cased words (so "groceries" matches "grocer", "Einkäufe" matches "einkauf")."""

_WORD = re.compile(r"[\w'äöüß]+", re.IGNORECASE)


def _words(text: str) -> list[str]:
    return [w.casefold() for w in _WORD.findall(text)]


def categorize(
    description: str,
    user_rules: dict[str, list[str]] | None = None,
    extra_words: dict[str, str] | None = None,
) -> tuple[str, bool]:
    """(category, sure). ``user_rules``: category -> words (checked first, prefix match); ``extra_words``:
    word -> category (e.g. kitchen product categories). Unknown: ("other", False)."""
    words = _words(description)
    for cat, keys in (user_rules or {}).items():
        for k in keys:
            if any(w.startswith(k.casefold()) for w in words):
                return cat, True
    for w in words:
        if extra_words and w in extra_words:
            return extra_words[w], True
    for cat, keys in RULES.items():
        for k in keys:
            if " " in k:
                if k in description.casefold():
                    return cat, True
            elif any(w == k or (len(k) >= 4 and w.startswith(k)) for w in words):
                return cat, True
    return "other", False
