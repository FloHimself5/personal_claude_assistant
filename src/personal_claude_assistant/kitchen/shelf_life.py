"""Default best-before for fridge items added without a date: days by category, else by a keyword in the
product name. Config ``kitchen.shelf_life_days`` overrides or adds keys (category or keyword -> days)."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date, timedelta

from .units import name_key

CATEGORY_DAYS: dict[str, int] = {
    "dairy": 7,
    "cheese": 14,
    "meat": 3,
    "fish": 2,
    "vegetables": 5,
    "fruit": 5,
    "fresh": 4,
    "bakery": 3,
    "eggs": 21,
    "leftovers": 3,
    "drinks": 7,
    "sauces": 30,
}
"""Days a product of that category keeps in the fridge (opened or not: on the safe side)."""

KEYWORD_DAYS: dict[str, int] = {
    "hackfleisch": 1,
    "hack": 1,
    "mince": 1,
    "fisch": 2,
    "lachs": 2,
    "fish": 2,
    "salmon": 2,
    "haehnchen": 2,
    "chicken": 2,
    "schinken": 5,
    "ham": 5,
    "wurst": 7,
    "salami": 14,
    "aufschnitt": 5,
    "skyr": 10,
    "joghurt": 10,
    "yogurt": 10,
    "yoghurt": 10,
    "quark": 7,
    "milch": 5,
    "milk": 5,
    "sahne": 5,
    "cream": 5,
    "butter": 30,
    "kaese": 14,
    "cheese": 14,
    "mozzarella": 5,
    "feta": 7,
    "eier": 21,
    "ei": 21,
    "egg": 21,
    "eggs": 21,
    "brot": 4,
    "bread": 4,
    "broetchen": 2,
    "salat": 4,
    "lettuce": 4,
    "salad": 4,
    "tomate": 5,
    "tomato": 5,
    "gurke": 5,
    "beeren": 3,
    "berries": 3,
}
"""Keyword (umlaut-free, lowercase) found as a word or word start in the product name -> days."""


def shelf_days(name: str, category: str | None, overrides: Mapping[str, int] | None = None) -> int | None:
    """Days the product keeps in the fridge; None when nothing matches (no default then)."""
    over = {name_key(k): int(v) for k, v in (overrides or {}).items() if name_key(k)}
    cats = {**CATEGORY_DAYS, **over}
    cat = name_key(category or "")
    if cat and cat in cats:
        return cats[cat]
    words = name_key(name).split()
    kw = {**KEYWORD_DAYS, **over}
    for w in words:  # whole word first ("Eier"), then a word that starts with a keyword ("Hackfleischmix")
        if w in kw:
            return kw[w]
    for key in sorted(kw, key=len, reverse=True):
        if len(key) >= 4 and any(w.startswith(key) or w.endswith(key) for w in words):
            return kw[key]
    return None


def default_best_before(
    name: str, category: str | None, today: date, overrides: Mapping[str, int] | None = None
) -> str | None:
    days = shelf_days(name, category, overrides)
    return (today + timedelta(days=days)).isoformat() if days is not None else None
