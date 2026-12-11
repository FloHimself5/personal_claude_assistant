"""Use it up: rank recipes by how much soon-to-expire stock they use. Pure and local (no model).

`rank_recipes` is a pure function over plain rows so the meal plan can reuse it: give it the stock rows with a
best-before date, the recipes and today's date. Each required ingredient that matches expiring stock earns
`weight * (0.5 + 0.5 * share)`: the weight is 1.0 for stock that is expired/due today and falls linearly to
0 at the end of the window; the share is how much of the expiring amount the recipe uses (unknown: 0.5).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from .store import Recipe, StockItem

DEFAULT_DAYS = 3


@dataclass
class Expiring:
    product_id: int
    name: str
    qty: float
    unit: str
    best_before: str
    days_left: int

    def json(self) -> dict[str, Any]:
        return dict(self.__dict__)


@dataclass
class Suggestion:
    recipe: Recipe
    score: float
    uses: list[str] = field(default_factory=list)

    def json(self) -> dict[str, Any]:
        return {"recipe": self.recipe.json(full=False), "score": round(self.score, 3), "uses": self.uses}


def expiring_items(stock: Iterable[StockItem], today: date, days: int = DEFAULT_DAYS) -> list[Expiring]:
    """Stock rows with a best-before within `days` (expired ones included), soonest first."""
    out = []
    for s in stock:
        if not s.best_before:
            continue
        left = (date.fromisoformat(s.best_before) - today).days
        if left <= days:
            out.append(Expiring(s.product_id, s.name, s.qty, s.unit, s.best_before, left))
    return sorted(out, key=lambda e: (e.days_left, e.name.casefold()))


def rank_recipes(
    expiring: list[Expiring], recipes: Iterable[Recipe], days: int = DEFAULT_DAYS, top: int | None = 3
) -> list[Suggestion]:
    """Recipes that use at least one expiring product, best first (ties: title)."""
    by_product: dict[int, list[Expiring]] = {}
    for e in expiring:
        by_product.setdefault(e.product_id, []).append(e)
    out: list[Suggestion] = []
    for r in recipes:
        score, uses = 0.0, []
        for ing in r.ingredients:
            rows = by_product.get(ing.product_id)
            if ing.optional or not rows:
                continue
            soonest = min(e.days_left for e in rows)
            weight = 1.0 if soonest <= 0 else max(0.0, (days - soonest + 1) / (days + 1))
            same = sum(e.qty for e in rows if e.unit == ing.unit)
            share = min(1.0, ing.qty / same) if ing.qty and same > 0 else 0.5
            score += weight * (0.5 + 0.5 * share)
            uses.append(ing.name)
        if uses:
            out.append(Suggestion(r, score, uses))
    out.sort(key=lambda s: (-s.score, s.recipe.title.casefold()))
    return out if top is None else out[:top]
