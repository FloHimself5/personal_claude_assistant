"""Unit prices per product from synced receipts (local only: lidl.db, never sent anywhere).

A receipt line becomes one price point per base unit: weighed goods use their weight, pieces use the pack
size in the name ("Butter 250 g" -> per g) when there is one, else per piece (`kitchen.units.normalize`).
A usual item whose latest unit price is more than `JUMP` above its 90-day median gets a quiet note
(at most one per product and week)."""

from __future__ import annotations

import re
import statistics
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from ..kitchen.units import normalize
from .match import fold
from .parse import Item
from .store import LidlStore, name_key

JUMP = 0.15
WINDOW_DAYS = 90
MIN_SAMPLES = 3
ALERT_EVERY_DAYS = 7
MAX_POINTS = 120
_PACK = re.compile(r"(?:(\d+)\s*x\s*)?(\d+(?:[.,]\d+)?)\s*(kg|g|ml|l)\b", re.I)
# stored per base unit; shown per kg / l / piece
SHOWN = {"g": ("kg", 1000.0), "ml": ("l", 1000.0), "pcs": ("Stk", 1.0)}


def unit_price(it: Item) -> tuple[float, str] | None:
    """(cents per base unit, base unit) of a receipt line, or None (discount line, no price/amount)."""
    if it.price_cents <= 0 or it.qty <= 0:
        return None
    if it.unit:
        q, base = normalize(it.qty, it.unit)
    else:
        m = _PACK.search(it.name)
        if m:
            pack, base = normalize(float(m.group(2).replace(",", ".")), m.group(3))
            q = (pack or 0) * int(m.group(1) or 1) * it.qty
        else:
            q, base = it.qty, "pcs"
    return (it.price_cents / q, base) if q else None


def shown(per_base: float, base: str) -> tuple[float, str]:
    """(euros per kg / l / piece, label)."""
    label, factor = SHOWN.get(base, (base, 1.0))
    return round(per_base * factor / 100, 3), label


@dataclass
class Jump:
    product: str
    per_base: float
    median: float
    base: str
    pct: int

    def text(self) -> str:
        now, label = shown(self.per_base, self.base)
        usual, _ = shown(self.median, self.base)
        return f"{self.product} costs {now:.2f} EUR/{label} now, {self.pct}% above its usual {usual:.2f}."


class PriceBook:
    def __init__(self, store: LidlStore, today: Any = date.today) -> None:
        self.store, self.today = store, today

    # -- recording -----------------------------------------------------------------------------------
    def record(self, receipt: Any, name_of: Any) -> int:
        """Store the price points of one receipt (idempotent). `name_of(item)` -> the product name or ''."""
        n = 0
        for i, it in enumerate(receipt.items):
            up, product = unit_price(it), name_of(it)
            if up is None or not product:
                continue
            self.store.price_add(receipt.id, i, receipt.date, product, up[0], up[1], it.price_cents)
            n += 1
        return n

    def backfill(self, name_of: Any) -> int:
        """Receipts synced before price history existed (once)."""
        if self.store.meta("prices_v1"):
            return 0
        n = 0
        for rid in self.store.receipt_ids():
            if (r := self.store.receipt(rid)) is not None:
                n += self.record(r, name_of)
        self.store.set_meta("prices_v1", "1")
        return n

    # -- reading -------------------------------------------------------------------------------------
    def history(self, query: str, limit: int = 3) -> list[dict[str, Any]]:
        """Price series for products matching `query` (exact name first, else name contains it)."""
        q = fold(query)
        if not q:
            return []
        names = self.store.price_products()
        hit = [p for p in names if fold(p) == q] or [p for p in names if q in fold(p)]
        out = []
        for p in hit[:limit]:
            for base in self.store.price_bases(p):
                rows = self.store.price_rows(p, base)[-MAX_POINTS:]
                vals = [r[1] for r in rows]
                label = shown(vals[-1], base)[1]
                out.append(
                    {
                        "product": p,
                        "unit": label,
                        "points": [{"date": r[0], "price": shown(r[1], base)[0]} for r in rows],
                        "latest": shown(vals[-1], base)[0],
                        "min": shown(min(vals), base)[0],
                        "max": shown(max(vals), base)[0],
                        "median": shown(statistics.median(vals), base)[0],
                    }
                )
        return out

    def text(self, query: str) -> str:
        res = self.history(query)
        if not res:
            return f"No receipt prices for {query!r}."
        lines = []
        for h in res:
            pts = h["points"][-8:]
            trail = ", ".join(f"{p['date']} {p['price']:.2f}" for p in pts)
            lines.append(
                f"{h['product']} (EUR/{h['unit']}): now {h['latest']:.2f}, median {h['median']:.2f}, "
                f"range {h['min']:.2f}-{h['max']:.2f}, {len(h['points'])} purchases. {trail}"
            )
        return "\n".join(lines)

    # -- price jumps ---------------------------------------------------------------------------------
    def jump_for(self, receipt: Any, name_of: Any) -> list[Jump]:
        """Lines of `receipt` whose unit price is > JUMP above the product's median of the 90 days before."""
        out: list[Jump] = []
        seen: set[str] = set()
        day = date.fromisoformat(receipt.date)
        since = (day - timedelta(days=WINDOW_DAYS)).isoformat()
        for it in receipt.items:
            up, product = unit_price(it), name_of(it)
            if up is None or not product or name_key(product) in seen:
                continue
            seen.add(name_key(product))
            prior = [r[1] for r in self.store.price_rows(product, up[1]) if since <= r[0] < receipt.date]
            if len(prior) < MIN_SAMPLES:
                continue
            med = statistics.median(prior)
            if med > 0 and up[0] > med * (1 + JUMP):
                out.append(Jump(product, up[0], med, up[1], round((up[0] / med - 1) * 100)))
        return out

    def due(self, product: str) -> bool:
        """At most one note per product and week."""
        last = self.store.meta(f"price_note:{name_key(product)}")
        if not last:
            return True
        return (self.today() - date.fromisoformat(last)).days >= ALERT_EVERY_DAYS

    def mark(self, product: str) -> None:
        self.store.set_meta(f"price_note:{name_key(product)}", self.today().isoformat())
