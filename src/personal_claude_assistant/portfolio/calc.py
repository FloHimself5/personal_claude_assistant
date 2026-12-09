"""Pure portfolio maths: average cost, realized and unrealized P/L, day/week change, totals."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .quotes import Quote
    from .store import Position

EPS = 1e-9


def apply_buy(qty: float, avg: float, buy_qty: float, price: float) -> tuple[float, float]:
    """New (quantity, weighted average cost)."""
    new_qty = qty + buy_qty
    return new_qty, (qty * avg + buy_qty * price) / new_qty


def apply_sell(qty: float, avg: float, sell_qty: float, price: float) -> tuple[float, float]:
    """New (quantity, realized P/L). The average cost is unchanged by a sale."""
    if sell_qty > qty + EPS:
        raise ValueError(f"Cannot sell {fmt_qty(sell_qty)}, only {fmt_qty(qty)} held.")
    left = qty - sell_qty
    return (0.0 if abs(left) < EPS else left), (price - avg) * sell_qty


_NUM_RE = re.compile(r"^[+-]?(\d+([.,']\d+)*|[.,]\d+)$")


def parse_number(text: str) -> float:
    """Accepts 67.20, 67,20, 1.234,56, 1,234.56, '€ 12,5'. The last separator is the decimal one."""
    s = re.sub(r"(?i)\s|€|eur", "", str(text))
    if not _NUM_RE.match(s):
        raise ValueError(f"Not a number: {text!r}")
    s = s.replace("'", "")
    dec = max(s.rfind(","), s.rfind("."))
    if dec >= 0:
        sep = s[dec]
        other = "." if sep == "," else ","
        if s.count(sep) > 1:
            s = s.replace(sep, "")  # "1.234.567" -> thousands only
        else:
            s = s.replace(other, "").replace(sep, ".")
    return float(s)


def fmt_qty(q: float) -> str:
    return f"{q:.4f}".rstrip("0").rstrip(".") if q != int(q) else str(int(q))


def pct(part: float, base: float) -> float | None:
    return part / base * 100 if base else None


@dataclass
class PositionView:
    symbol: str
    name: str
    currency: str
    quantity: float = 0.0
    avg_cost: float = 0.0
    price: float | None = None
    prev_close: float | None = None
    week_base: float | None = None
    watch_only: bool = False

    @property
    def held(self) -> bool:
        return not self.watch_only and self.quantity > 0

    @property
    def cost(self) -> float:
        return self.quantity * self.avg_cost

    @property
    def value(self) -> float | None:
        return None if self.price is None else self.quantity * self.price

    @property
    def pl(self) -> float | None:
        return None if self.value is None else self.value - self.cost

    @property
    def pl_pct(self) -> float | None:
        return None if self.pl is None else pct(self.pl, self.cost)

    @property
    def day_pct(self) -> float | None:
        if self.price is None or not self.prev_close:
            return None
        return pct(self.price - self.prev_close, self.prev_close)

    @property
    def day_abs(self) -> float | None:
        if self.price is None or not self.prev_close:
            return None
        return (self.price - self.prev_close) * self.quantity

    @property
    def week_pct(self) -> float | None:
        if self.price is None or not self.week_base:
            return None
        return pct(self.price - self.week_base, self.week_base)

    @property
    def week_abs(self) -> float | None:
        if self.price is None or not self.week_base:
            return None
        return (self.price - self.week_base) * self.quantity


@dataclass
class Totals:
    currency: str
    value: float = 0.0
    cost: float = 0.0
    day_abs: float = 0.0
    week_abs: float = 0.0
    realized: float = 0.0
    priced: int = 0
    missing: int = 0
    """Held positions without a quote (left out of value/cost)."""

    @property
    def pl(self) -> float:
        return self.value - self.cost

    @property
    def pl_pct(self) -> float | None:
        return pct(self.pl, self.cost)

    @property
    def day_pct(self) -> float | None:
        return pct(self.day_abs, self.value - self.day_abs)

    @property
    def week_pct(self) -> float | None:
        return pct(self.week_abs, self.value - self.week_abs)


@dataclass
class Snapshot:
    positions: list[PositionView] = field(default_factory=list)
    """Held positions first, then watch-only lines."""
    totals: list[Totals] = field(default_factory=list)
    """One entry per currency."""

    @property
    def held(self) -> list[PositionView]:
        return [p for p in self.positions if p.held]

    @property
    def watch(self) -> list[PositionView]:
        return [p for p in self.positions if p.watch_only]


def view(pos: Position, quote: Quote | None) -> PositionView:
    return PositionView(
        symbol=pos.symbol,
        name=pos.name or (quote.name if quote else None) or pos.symbol,
        currency=pos.currency or (quote.currency if quote else ""),
        quantity=pos.quantity,
        avg_cost=pos.avg_cost,
        price=quote.price if quote else None,
        prev_close=quote.prev_close if quote else None,
        week_base=quote.week_base if quote else None,
    )


def watch_view(symbol: str, name: str | None, quote: Quote | None) -> PositionView:
    return PositionView(
        symbol=symbol,
        name=name or (quote.name if quote else None) or symbol,
        currency=quote.currency if quote else "",
        price=quote.price if quote else None,
        prev_close=quote.prev_close if quote else None,
        week_base=quote.week_base if quote else None,
        watch_only=True,
    )


def totals(views: list[PositionView], realized: dict[str, float] | None = None) -> list[Totals]:
    by: dict[str, Totals] = {}
    for v in views:
        if not v.held:
            continue
        t = by.setdefault(v.currency, Totals(v.currency))
        if v.value is None:
            t.missing += 1
            continue
        t.priced += 1
        t.value += v.value
        t.cost += v.cost
        t.day_abs += v.day_abs or 0.0
        t.week_abs += v.week_abs or 0.0
    for cur, amount in (realized or {}).items():
        by.setdefault(cur, Totals(cur)).realized = amount
    return list(by.values())
