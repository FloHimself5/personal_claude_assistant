"""Portfolio service: snapshot with live quotes, symbol resolution and buy/sell/set/remove."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from typing import Any

from .calc import Snapshot, fmt_qty, parse_number, totals, view, watch_view
from .format import money
from .quotes import QuoteService, looks_like_id
from .store import PortfolioStore

ACTIONS = ("set", "buy", "sell", "remove")
ASK_TICKER = "Couldn't resolve {0}. Send the Yahoo ticker instead (e.g. VWCE.DE) or the ISIN."


class PortfolioService:
    """`watch`: config entries (symbol, name, wkn) shown quote-only unless held."""

    def __init__(self, store: PortfolioStore | None, quotes: QuoteService, watch: Sequence[Any] = ()) -> None:
        self.store = store
        self.quotes = quotes
        self.watch = list(watch)

    async def snapshot(self) -> Snapshot:
        held = self.store.list() if self.store else []
        symbols = {p.symbol for p in held}
        watch = [w for w in self.watch if w.symbol not in symbols]
        all_syms = [p.symbol for p in held] + [w.symbol for w in watch]
        got = await asyncio.gather(*(self.quotes.get(s) for s in all_syms))
        q = dict(zip(all_syms, got, strict=True))
        views = [view(p, q[p.symbol]) for p in held]
        views += [watch_view(w.symbol, w.name, q[w.symbol]) for w in watch]
        return Snapshot(views, totals(views, self.store.realized() if self.store else None))

    async def resolve(self, ident: str) -> str | None:
        ident = ident.strip()
        if self.store and (p := self.store.find(ident)):
            return p.symbol
        for w in self.watch:
            if ident.upper() in (w.symbol.upper(), (w.wkn or "").upper()):
                return w.symbol
        if looks_like_id(ident):
            return await self.quotes.resolve(ident)
        return ident.upper()

    def _watch_name(self, symbol: str) -> str | None:
        return next((w.name for w in self.watch if w.symbol == symbol and w.name), None)

    async def apply(self, action: str, ident: str, quantity: Any = None, price: Any = None) -> str:
        """Run one action; returns a user-facing message. Numbers may be strings with decimal commas."""
        assert self.store is not None
        action = (action or "").lower()
        if action not in ACTIONS:
            return f"Error: action must be one of {', '.join(ACTIONS)}."
        if not ident or not str(ident).strip():
            return "Error: symbol missing."
        symbol = await self.resolve(str(ident))
        if symbol is None:
            return ASK_TICKER.format(ident)
        pos = self.store.get(symbol)
        name = pos.name if pos and pos.name else symbol
        if action == "remove":
            return f"Removed {name}." if self.store.remove(symbol) else f"No position {symbol}."
        try:
            qty = parse_number(str(quantity))
            px = parse_number(str(price))
        except ValueError:
            return f"Error: {action} needs quantity and price as numbers."
        wkn = str(ident).strip().upper() if looks_like_id(str(ident)) else None
        note = ""
        try:
            if action == "sell":
                p, realized = self.store.sell(symbol, qty, px)
                left = f"{fmt_qty(p.quantity)} left." if p.quantity else "Position closed."
                return (
                    f"Sold {fmt_qty(qty)} {p.name or symbol} @ {px:.2f}: "
                    f"realized {money(realized, p.currency, True)}. {left}"
                )
            if pos is None:  # new symbol: check it quotes, take name and currency from Yahoo
                quote = await self.quotes.get(symbol)
                if quote is None:
                    unknown = f"Unknown symbol {symbol} (use the Yahoo ticker)."
                    return ASK_TICKER.format(ident) if wkn else unknown
                meta = {"name": self._watch_name(symbol) or quote.name, "currency": quote.currency}
                if quote.currency != "EUR":
                    note = f" ({symbol} quotes in {quote.currency}; prices must be too, or use a .DE ticker.)"
            else:
                meta = {}
            if action == "set":
                p = self.store.set(symbol, qty, px, wkn=wkn, **meta)
                return f"Set {p.name or symbol}: {fmt_qty(p.quantity)} @ {p.avg_cost:.2f} {p.currency}.{note}"
            p = self.store.buy(symbol, qty, px, wkn=wkn, **meta)
            return (
                f"Bought {fmt_qty(qty)} {p.name or symbol} @ {px:.2f}. "
                f"Now {fmt_qty(p.quantity)} @ Ø {p.avg_cost:.2f} {p.currency}.{note}"
            )
        except ValueError as e:
            return f"Error: {e}"
