"""Coarse reverse + address geocoding via Nominatim.

OSM usage policy: own User-Agent, max 1 request/s, cache."""

from __future__ import annotations

import asyncio
import logging
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from typing import Any

import httpx

log = logging.getLogger(__name__)

USER_AGENT = "personal-claude-assistant"
MIN_INTERVAL = 1.0
CACHE_SIZE = 500
PRECISION = 3
"""Cache key rounding (~100 m): nearby points share one lookup."""


def coarse(address: dict[str, Any]) -> str:
    """Street + district + town from a Nominatim ``address`` block (no house number)."""
    street = address.get("road") or address.get("pedestrian") or address.get("square")
    district = address.get("suburb") or address.get("city_district") or address.get("neighbourhood")
    town = address.get("city") or address.get("town") or address.get("village") or address.get("municipality")
    parts = [p for p in (street, district, town) if p]
    if not parts and address.get("country"):
        parts = [address["country"]]
    return ", ".join(dict.fromkeys(str(p) for p in parts))


class ReverseGeocoder:
    def __init__(
        self,
        base_url: str = "https://nominatim.openstreetmap.org",
        transport: httpx.AsyncBaseTransport | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
        timeout: float = 10,
    ) -> None:
        self.base = base_url.rstrip("/")
        self.transport, self.clock, self.sleep, self.timeout = transport, clock, sleep, timeout
        self._cache: OrderedDict[tuple[float, float], str | None] = OrderedDict()
        self._lock = asyncio.Lock()
        self._last: float | None = None
        self.requests = 0

    async def _get(self, path: str, params: dict[str, Any]) -> Any:
        """One rate-limited request (caller holds ``self._lock``); parsed JSON, or None on error."""
        if self._last is not None and (wait := MIN_INTERVAL - (self.clock() - self._last)) > 0:
            await self.sleep(wait)
        self._last = self.clock()
        self.requests += 1
        try:
            async with httpx.AsyncClient(
                timeout=self.timeout, transport=self.transport, headers={"User-Agent": USER_AGENT}
            ) as c:
                r = await c.get(self.base + path, params={"format": "jsonv2", **params})
            r.raise_for_status()
            return r.json()
        except (httpx.HTTPError, ValueError) as e:
            log.info("geocoding failed: %s", type(e).__name__)
            return None

    async def reverse(self, lat: float, lon: float) -> str | None:
        """Coarse address or None (no result / network error). Never raises."""
        key = (round(lat, PRECISION), round(lon, PRECISION))
        if key in self._cache:
            self._cache.move_to_end(key)
            return self._cache[key]
        async with self._lock:  # serializes requests -> the interval in _get holds across callers
            if key in self._cache:
                return self._cache[key]
            data = await self._get("/reverse", {"lat": key[0], "lon": key[1], "zoom": 17})
            if data is None:
                return None  # not cached: retry next time
            name = coarse(data.get("address") or {}) if isinstance(data, dict) else ""
            self._cache[key] = name or None
            while len(self._cache) > CACHE_SIZE:
                self._cache.popitem(last=False)
            return name or None

    async def search(self, query: str) -> tuple[float, float, str] | None:
        """Forward geocode an address: (lat, lon, display name) of the best match, or None. Never raises."""
        q = query.strip()
        if not q:
            return None
        async with self._lock:
            data = await self._get("/search", {"q": q, "limit": 1})
        if not isinstance(data, list) or not data or not isinstance(data[0], dict):
            return None
        try:
            hit = data[0]
            return float(hit["lat"]), float(hit["lon"]), str(hit.get("display_name") or q)
        except (KeyError, TypeError, ValueError):
            return None
