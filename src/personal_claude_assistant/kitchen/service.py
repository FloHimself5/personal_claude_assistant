"""KitchenService: the store plus barcode lookup, purchase batches, briefing line and text formatting."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date
from typing import Any

from .off import LookupFailed, OpenFoodFacts, valid_code
from .store import Cookable, KitchenStore, Product, Recipe, ShopItem, StockItem
from .units import fmt_qty, name_key
from .useitup import DEFAULT_DAYS, Expiring, Suggestion, expiring_items, rank_recipes

LOCATION_LABEL = {"storage": "Pantry", "fridge": "Fridge", "freezer": "Freezer", "household": "Household"}
MAX_BATCH = 100


def loc_label(loc: str) -> str:
    return LOCATION_LABEL.get(loc, loc.capitalize())


def when(bb: str, today: date) -> str:
    days = (date.fromisoformat(bb) - today).days
    if days < 0:
        return "expired"
    return {0: "today", 1: "tomorrow"}.get(days, f"in {days} days")


def by_tag(added_by_instance: str | None, me: str | None) -> str:
    """ " (added by bob)" for a row another instance created (shared kitchen), else ""."""
    return f" (added by {added_by_instance})" if added_by_instance and added_by_instance != me else ""


def shop_line(i: ShopItem, me: str | None = None) -> str:
    """``me``: this instance's name (rows by another instance get "added by <name>")."""
    qty = fmt_qty(i.qty, i.unit or "pcs") if i.qty is not None else ""
    tag = " (auto)" if i.added_by == "auto" else ""
    return f"#{i.id} {i.text}" + (f" — {qty}" if qty else "") + tag + by_tag(i.added_by_instance, me)


def stock_line(s: StockItem, today: date, me: str | None = None) -> str:
    bb = f" · bb {s.best_before} ({when(s.best_before, today)})" if s.best_before else ""
    return f"{s.name} {fmt_qty(s.qty, s.unit)}{bb}" + by_tag(s.added_by_instance, me)


def missing_text(c: Cookable) -> str:
    return ", ".join(f"{m.name} {fmt_qty(m.qty, m.unit)}".strip() for m in c.missing)


EAT_SOON_DAYS = 2
"""Fridge items within this many days of their best-before make the brief's "eat soon" line."""


class KitchenService:
    def __init__(
        self,
        store: KitchenStore,
        off: OpenFoodFacts | None = None,
        expiring_days: int = 2,
        staples: list[str] | None = None,
    ) -> None:
        """``staples``: product names always counted as in stock for recipes (None: keep the store's)."""
        self.store, self.off, self.expiring_days = store, off, expiring_days
        if staples is not None:
            store.staples = list(staples)
        self.importer: Any = None  # RecipeImporter, attached by the wiring once the model is available
        self.prices: Any = None  # lidl.prices.PriceBook, attached by the lidl feature (receipt unit prices)

    # ---- text ----------------------------------------------------------------------------------

    def shopping_text(self) -> str:
        items = self.store.shopping()
        if not items:
            return "Shopping list is empty."
        return "Shopping list:\n" + "\n".join(f"• {shop_line(i, self.store.instance)}" for i in items)

    def stock_text(self, arg: str = "") -> str:
        """Stock grouped by location; `arg` is a location (storage/fridge/... or German) or a name query."""
        arg = arg.strip()
        loc = None
        if arg:
            from .store import norm_location

            cand = norm_location(arg)
            loc = cand if cand in self.store.locations() else None
        items = self.store.stock(location=loc, query=None if loc or not arg else arg)
        always = [p.name for p in self.store.always_there()]
        if arg and not loc:
            always = [n for n in always if name_key(arg) in name_key(n)]
        there = f"Always there: {', '.join(always)}." if always and loc in (None, "storage") else ""
        if not items and there:
            return there
        if not items:
            return f"Nothing in stock{f' for {arg!r}' if arg else ''}."
        today = self.store.today()
        out: list[str] = []
        for location in dict.fromkeys(i.location for i in items):
            out.append(f"**{loc_label(location)}**")
            out += [f"• {stock_line(i, today, self.store.instance)}" for i in items if i.location == location]
        if there:
            out.append(there)
        return "\n".join(out)

    def cookable_text(self, items: Iterable[Cookable]) -> str:
        items = list(items)
        if not items:
            return "No recipes yet — ask me to save one."
        lines = []
        for c in items:
            pct = f"{round(c.share * 100)}%" if c.judged or not c.untracked else "nothing known"
            extra = f" · use up: {', '.join(c.expiring)}" if c.expiring else ""
            there = " · all there" if not c.untracked else " · storage room: all there" if c.judged else ""
            miss = f" · missing: {missing_text(c)}" if c.missing else there
            if c.untracked:
                miss += f" · not tracked: {', '.join(m.name for m in c.untracked)}"
            sim = "; ".join(f"≈ {s['have']} instead of {s['want']}" for s in c.similar)
            extra += f" · {sim}" if sim else ""
            lines.append(f"• #{c.recipe.id} {c.recipe.title} ({c.servings} serv.) — {pct}{miss}{extra}")
        return "What you can cook:\n" + "\n".join(lines)

    def recipe_text(self, r: Recipe) -> str:
        head = f"#{r.id} {r.title} — {r.servings} servings"
        if r.time_min:
            head += f", {r.time_min} min"
        if r.tags:
            head += f" [{', '.join(r.tags)}]"
        ings = [
            f"• {fmt_qty(*i.shown) + ' ' if i.qty is not None else ''}{i.name}"
            + (" (optional)" if i.optional else "")
            for i in r.ingredients
        ]
        steps = [f"{n}. {s}" for n, s in enumerate(r.steps, 1)]
        parts = [head, *ings]
        if steps:
            parts += ["", *steps]
        if r.last_cooked:
            parts.append(f"Last cooked {r.last_cooked}.")
        return "\n".join(parts)

    # ---- briefing ------------------------------------------------------------------------------

    def briefing(self, days: int | None = None) -> str | None:
        """One line with stock expiring within `days` (default expiring_days); None when nothing."""
        items = self.store.expiring(self.expiring_days if days is None else days)
        if not items:
            return None
        today = self.store.today()
        parts = [f"{i.name} ({when(i.best_before or '', today)})" for i in items[:8]]
        more = f" +{len(items) - 8} more" if len(items) > 8 else ""
        line = "🥫 Use soon: " + ", ".join(parts) + more
        if any(i.best_before and when(i.best_before, today) in ("today", "tomorrow") for i in items):
            _, sugg = self.use_it_up()
            if sugg:
                line += f" → try {sugg[0].recipe.title}"
        return line

    def eat_soon_line(self, days: int = EAT_SOON_DAYS, top: int = 5) -> str | None:
        """Brief line: fridge items to eat within `days` (expired ones first); None when nothing."""
        rows = [r for r in self.store.eat_soon() if r["days_left"] is not None and r["days_left"] <= days]
        if not rows:
            return None
        today = self.store.today()
        parts = [f"{r['product']} ({when(r['best_before'], today)})" for r in rows[:top]]
        more = f" +{len(rows) - top} more" if len(rows) > top else ""
        return ", ".join(parts) + more

    def use_it_up(self, days: int = DEFAULT_DAYS, top: int = 3) -> tuple[list[Expiring], list[Suggestion]]:
        """Stock expiring within `days` and the top recipes that use it (local ranking, no model)."""
        items = expiring_items(self.store.expiring(days), self.store.today(), days)
        return items, (rank_recipes(items, self.store.recipes(), days, top) if items else [])

    def use_it_up_text(self, days: int = DEFAULT_DAYS, top: int = 3) -> str:
        items, sugg = self.use_it_up(days, top)
        if not items:
            return f"Nothing expires within {days} days."
        today = self.store.today()
        lines = ["Expiring soon:"]
        lines += [
            f"• {e.name} {fmt_qty(e.qty, e.unit)} ({when(e.best_before, today)})".replace("  ", " ")
            for e in items[:12]
        ]
        if not sugg:
            return "\n".join([*lines, "No saved recipe uses these."])
        lines.append("Use it up:")
        lines += [f"• #{s.recipe.id} {s.recipe.title}: uses {', '.join(s.uses)}" for s in sugg]
        return "\n".join(lines)

    # ---- barcodes + purchases ------------------------------------------------------------------

    async def barcode_lookup(self, code: str) -> dict[str, Any]:
        """Known product (local cache) or Open Food Facts; new hits are saved as products."""
        code = valid_code(code)
        p = self.store.find_product(barcode=code)
        if p is not None:
            return {"found": True, "source": "local", "product": p.json()}
        if self.off is None:
            return {"found": False, "source": None, "product": None}
        hit = await self.off.lookup(code)
        if hit is None:
            return {"found": False, "source": "openfoodfacts", "product": None}
        pack = (hit.pack_qty, hit.pack_unit or "") if hit.pack_qty else None
        p = self.store.ensure_product(hit.name, None, hit.category, code, hit.brand, pack)
        return {"found": True, "source": "openfoodfacts", "product": p.json(), "quantity": hit.quantity}

    async def _resolve(self, item: dict[str, Any]) -> Product | None:
        name = str(item.get("name") or "").strip()
        code = str(item.get("barcode") or "").strip() or None
        if code:
            code = valid_code(code)
            p = self.store.find_product(barcode=code)
            if p is not None:
                return p
            if name:
                return self.store.ensure_product(name, item.get("unit"), item.get("category"), code)
            try:
                found = await self.barcode_lookup(code)
            except LookupFailed:
                return None
            return self.store.product(found["product"]["id"]) if found["found"] else None
        if not name:
            raise ValueError("Each item needs a name or a barcode.")
        return self.store.ensure_product(name, item.get("unit"), item.get("category"))

    async def receipt_add(self, items: list[dict[str, Any]]) -> dict[str, Any]:
        """Bought things nobody put into the stock by hand (receipts, "I bought ..."): like ``purchases_add``,
        but with ``storage_only`` they are only ticked off the shopping list."""
        if not self.store.storage_only:
            return await self.purchases_add(items)
        checked = []
        for it in items if isinstance(items, list) else []:
            hit = self.store.tick_off_name(str(it.get("name") or "")) if isinstance(it, dict) else None
            if hit is not None:
                checked.append(hit)
        text = f"Ticked off the list: {', '.join(checked)}." if checked else "Nothing was on the list."
        text += " The stock is kept by hand: nothing was added to it."
        return {"added": [], "checked_off": checked, "unknown": [], "text": text}

    async def purchases_add(self, items: list[dict[str, Any]]) -> dict[str, Any]:
        """Batch into stock ({name|barcode, qty?, unit?, location?, best_before?}); ticks off the list.
        Unknown barcodes without a name are returned under `unknown` (ask for a name, then resend)."""
        if not isinstance(items, list) or not items:
            raise ValueError("items must be a non-empty list")
        if len(items) > MAX_BATCH:
            raise ValueError(f"At most {MAX_BATCH} items per batch.")
        for it in items:
            if not isinstance(it, dict):
                raise ValueError("items must be objects")
        added: list[dict[str, Any]] = []
        unknown: list[str] = []
        checked: list[str] = []
        for it in items:
            p = await self._resolve(it)
            if p is None:
                unknown.append(str(it.get("barcode")))
                continue
            qty, unit, loc, bb = (it.get(k) for k in ("qty", "unit", "location", "best_before"))
            s = self.store.add_stock(p, qty, unit, loc, bb)
            added.append({"product_id": p.id, "name": p.name, "location": s.location, "stock": s.json()})
            if self.store.tick_off(p) is not None:
                checked.append(p.name)
        text = f"Added {len(added)} item(s) to stock."
        if checked:
            text += f" Ticked off: {', '.join(checked)}."
        if unknown:
            text += f" Unknown barcodes (need a name): {', '.join(unknown)}."
        return {"added": added, "checked_off": checked, "unknown": unknown, "text": text}
