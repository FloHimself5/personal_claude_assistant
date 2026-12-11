"""Markets source (I8): big stock/crypto moves for `stock` interests, zero tokens.

Reuses portfolio/quotes.py (Yahoo chart API, no key). Events: `move` when the daily change passes the
threshold (stocks and crypto have their own), `high52` / `low52` on a new 52-week extreme. For you only
(never a My day item, never pushed). Only the interest's public name or ticker goes out."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from ...portfolio.quotes import QuoteService
from ..model import Event, Interest, norm

NAME = "markets"
CRYPTO = {
    "bitcoin": "BTC-USD", "btc": "BTC-USD", "ethereum": "ETH-USD", "eth": "ETH-USD",
    "solana": "SOL-USD", "dogecoin": "DOGE-USD",
}  # fmt: skip
EDGE = 0.001
"""A price within 0.1 % of the 52-week extreme counts as a new one."""
_TICKER = re.compile(r"\$?([A-Z]{1,5}(?:[.-][A-Z]{1,3})?)")


def is_crypto(symbol: str) -> bool:
    return symbol.upper().endswith(("-USD", "-EUR", "-USDT"))


class MarketSource:
    name = NAME
    kinds = ("stock",)
    interval = 2 * 3600.0

    def __init__(
        self,
        kv: Any,  # the store's get/set (symbol cache); may be None
        quotes: QuoteService | None = None,
        stock_pct: float = 5.0,
        crypto_pct: float = 8.0,
        week52: bool = True,
    ) -> None:
        self.kv = kv
        self.quotes = quotes or QuoteService()
        self.stock_pct, self.crypto_pct, self.week52 = stock_pct, crypto_pct, week52

    async def symbol(self, it: Interest) -> str | None:
        """source_ids first, then known coins, a plain ticker as typed, else one name search (cached)."""
        if sym := (it.source_ids.get(NAME) or {}).get("symbol"):
            return str(sym)
        if sym := CRYPTO.get(norm(it.name)):
            return sym
        if m := _TICKER.fullmatch(it.name.strip()):
            return m.group(1)
        key = f"interests:symbol:{norm(it.name)}"
        cached = self.kv.get(key) if self.kv else None
        if cached:
            return str(cached)
        sym = await self.quotes.resolve(it.name)
        if self.kv and sym:  # an unresolved name is retried later (no negative cache)
            self.kv.set(key, sym)
        return sym

    async def poll(self, interest: Interest, now: datetime) -> list[Event]:
        sym = await self.symbol(interest)
        if not sym:
            return []
        q = await self.quotes.get(sym)
        if q is None:
            raise RuntimeError("no quote")  # the poller backs off
        day, ts = now.strftime("%Y%m%d"), now.timestamp()
        cur = f"{q.price:,.2f} {q.currency}".strip()
        out: list[Event] = []
        limit = self.crypto_pct if is_crypto(sym) else self.stock_pct
        if q.prev_close:
            pct = (q.price / q.prev_close - 1) * 100
            if abs(pct) >= limit:
                word = "up" if pct > 0 else "down"
                title = f"{interest.name} {word} {abs(pct):.1f} % today ({cur})"
                out.append(
                    Event(interest.id, "move", title, ts, f"{sym}:{day}:{word}", NAME,
                          payload={"pct": round(pct, 2)})
                )  # fmt: skip
        if self.week52:
            if q.high52 and q.price >= q.high52 * (1 - EDGE):
                title = f"{interest.name} hit a new 52-week high ({cur})"
                out.append(Event(interest.id, "high52", title, ts, f"{sym}:{day}:high", NAME))
            elif q.low52 and q.price <= q.low52 * (1 + EDGE):
                title = f"{interest.name} hit a new 52-week low ({cur})"
                out.append(Event(interest.id, "low52", title, ts, f"{sym}:{day}:low", NAME))
        return out
