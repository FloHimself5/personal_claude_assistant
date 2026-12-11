"""Yahoo Finance quotes (chart API, no key) with a short in-memory cache, plus WKN/ISIN lookup."""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

import httpx

log = logging.getLogger(__name__)

CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
SEARCH_URL = "https://query1.finance.yahoo.com/v1/finance/search"
BROWSER_UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko)"
ISIN_RE = re.compile(r"^[A-Z]{2}[A-Z0-9]{9}\d$")
WKN_RE = re.compile(r"^(?=.*\d)[A-Z0-9]{6}$")
# German venues first (Xetra, Frankfurt, then regional exchanges).
GERMAN = ("GER", "FRA", "STU", "MUN", "BER", "HAM", "DUS")
GERMAN_SUFFIX = (".DE", ".F", ".SG", ".MU", ".BE", ".HM", ".DU")


@dataclass(frozen=True)
class Quote:
    symbol: str
    name: str | None
    price: float
    currency: str
    prev_close: float | None
    """Close before the latest one (daily change base)."""
    week_base: float | None
    """First close of the 5-day range (weekly change base)."""
    high52: float | None = None
    low52: float | None = None
    """52-week range from the chart meta (when Yahoo sends it)."""


Fetcher = Callable[[str], Awaitable[Quote]]
Searcher = Callable[[str], Awaitable[list[dict[str, Any]]]]


def looks_like_id(arg: str) -> bool:
    """WKN (6 chars incl. a digit) or ISIN."""
    a = arg.strip().upper()
    return bool(ISIN_RE.match(a) or WKN_RE.match(a))


def _num(v: Any) -> float | None:
    return float(v) if isinstance(v, int | float) and v > 0 else None


def parse_chart(symbol: str, data: dict[str, Any]) -> Quote:
    res = data["chart"]["result"][0]
    meta = res["meta"]
    quotes = (res.get("indicators") or {}).get("quote") or [{}]
    closes = [float(x) for x in quotes[0].get("close") or [] if x is not None]
    price = meta.get("regularMarketPrice") or (closes[-1] if closes else None)
    if price is None:
        raise ValueError("no price")
    # last two daily closes; meta.chartPreviousClose is the close before the 5d range
    prev = closes[-2] if len(closes) >= 2 else meta.get("chartPreviousClose")
    return Quote(
        symbol=symbol,
        name=meta.get("longName") or meta.get("shortName"),
        price=float(price),
        currency=meta.get("currency") or "",
        prev_close=float(prev) if prev else None,
        week_base=closes[0] if len(closes) >= 2 else None,
        high52=_num(meta.get("fiftyTwoWeekHigh")),
        low52=_num(meta.get("fiftyTwoWeekLow")),
    )


def _client(transport: httpx.AsyncBaseTransport | None) -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=8, transport=transport, headers={"User-Agent": BROWSER_UA})


def _german(q: dict[str, Any]) -> bool:
    return q.get("exchange") in GERMAN or str(q.get("symbol", "")).upper().endswith(GERMAN_SUFFIX)


def _rank(q: dict[str, Any]) -> int:
    ex = q.get("exchange")
    return GERMAN.index(ex) if ex in GERMAN else len(GERMAN) if _german(q) else len(GERMAN) + 1


class QuoteService:
    """Quotes cached for `ttl` seconds (failures are not cached). Inject `fetch`/`search` in tests."""

    def __init__(
        self,
        transport: httpx.AsyncBaseTransport | None = None,
        ttl: float = 60.0,
        fetch: Fetcher | None = None,
        search: Searcher | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.transport = transport
        self.ttl = ttl
        self._fetch = fetch or self._fetch_http
        self._search = search or self._search_http
        self._clock = clock
        self._cache: dict[str, tuple[float, Quote]] = {}

    async def _fetch_http(self, symbol: str) -> Quote:
        async with _client(self.transport) as c:
            r = await c.get(CHART_URL.format(symbol=symbol), params={"range": "5d", "interval": "1d"})
            r.raise_for_status()
        return parse_chart(symbol, r.json())

    async def _search_http(self, query: str) -> list[dict[str, Any]]:
        async with _client(self.transport) as c:
            r = await c.get(SEARCH_URL, params={"q": query, "quotesCount": 10, "newsCount": 0})
            r.raise_for_status()
        return [q for q in r.json().get("quotes") or [] if q.get("symbol")]

    async def get(self, symbol: str) -> Quote | None:
        hit = self._cache.get(symbol)
        if hit and self._clock() - hit[0] < self.ttl:
            return hit[1]
        try:
            q = await self._fetch(symbol)
        except Exception as e:
            log.warning("quote %s unavailable: %s", symbol, type(e).__name__)
            return None
        self._cache[symbol] = (self._clock(), q)
        return q

    async def resolve(self, ident: str) -> str | None:
        """WKN/ISIN -> Yahoo symbol, preferring Xetra/German EUR listings. None if not found.

        Yahoo's search finds ISINs but usually not WKNs; a WKN only counts if it hits a German listing."""
        ident = ident.strip().upper()
        try:
            hits = await self._search(ident)
            if not ISIN_RE.match(ident):
                hits = [q for q in hits if _german(q)]
            if not hits:
                return None
            best = min(hits, key=_rank)
            if _german(best) or not best.get("longname"):
                return str(best["symbol"])
            # ISIN found only a foreign listing: look for a German one of the same product by name.
            same = [
                q
                for q in await self._search(str(best["longname"]))
                if _german(q) and str(q.get("longname", "")).casefold() == str(best["longname"]).casefold()
            ]
            return str(min(same, key=_rank)["symbol"]) if same else str(best["symbol"])
        except Exception as e:
            log.warning("symbol search for %s failed: %s", ident, type(e).__name__)
            return None
