"""Keyless car estimate (D01): OSRM route service + Nominatim address lookup, no account, no live traffic.

The OSRM time is free-flow; on weekday rush hours a margin is added. Results are marked
``live_traffic=False`` so every text says "estimate, no live traffic". Same surface as `DrivingClient`."""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote

import httpx

from .client import DrivingError, Route, Spot

USER_AGENT = "personal-claude-assistant/keyless-estimate"
RUSH_HOURS = ((7, 9), (16, 19))
PRECISION = 3
"""Decimals of the route's start and end sent to the route service (about 100 m, like the reverse address
lookup): enough for a free-flow estimate, and the public server does not learn the front door."""


def rush_factor(at: datetime, margin_percent: float) -> float:
    """1 + margin on weekdays in the rush windows, else 1."""
    if at.weekday() < 5 and any(a <= at.hour < b for a, b in RUSH_HOURS):
        return 1 + margin_percent / 100
    return 1.0


class KeylessDrivingClient:
    live_traffic = False

    def __init__(
        self,
        osrm_url: str = "https://router.project-osrm.org",
        geocode_url: str = "https://nominatim.openstreetmap.org",
        *,
        country: str = "DE",
        rush_margin_percent: float = 25,
        transport: httpx.AsyncBaseTransport | None = None,
        now: Callable[[], datetime] | None = None,
        clock: Callable[[], float] = time.monotonic,
        ttl: float = 300,
        timeout: float = 12,
    ) -> None:
        self.osrm, self.geo = osrm_url.rstrip("/"), geocode_url.rstrip("/")
        self.country, self.margin = country, rush_margin_percent
        self.transport, self.timeout, self.clock, self.ttl = transport, timeout, clock, ttl
        self._now = now or (lambda: datetime.now(UTC).astimezone())
        self._cache: dict[str, tuple[float, Any]] = {}

    async def _get(self, url: str, params: dict[str, Any], ttl: float) -> Any:
        key = url + repr(sorted(params.items()))
        hit = self._cache.get(key)
        if hit and hit[0] > self.clock():
            return hit[1]
        try:
            async with httpx.AsyncClient(
                timeout=self.timeout, transport=self.transport, headers={"User-Agent": USER_AGENT}
            ) as c:
                r = await c.get(url, params=params)
            if r.status_code >= 400:
                raise DrivingError(f"route service {r.status_code}")
            data = r.json()
        except httpx.HTTPError as e:
            raise DrivingError(f"route service unreachable ({type(e).__name__})") from None
        except ValueError:
            raise DrivingError("route service sent no JSON") from None
        self._cache[key] = (self.clock() + ttl, data)
        return data

    async def geocode(self, query: str) -> Spot | None:
        q = " ".join(query.split())
        if not q:
            return None
        data = await self._get(
            f"{self.geo}/search",
            {"q": q, "format": "jsonv2", "limit": 1, "countrycodes": self.country.lower()},
            7 * 86400,
        )
        try:
            r = data[0]
            return Spot(str(r.get("display_name") or q), float(r["lat"]), float(r["lon"]))
        except (KeyError, IndexError, TypeError, ValueError):
            return None

    async def route(
        self, start: tuple[float, float], end: tuple[float, float], arrive_at: datetime | None = None
    ) -> Route:
        coords = ";".join(f"{lon:.{PRECISION}f},{lat:.{PRECISION}f}" for lat, lon in (start, end))
        data = await self._get(
            f"{self.osrm}/route/v1/driving/{quote(coords, safe=',;')}", {"overview": "false"}, self.ttl
        )
        try:
            r = data["routes"][0]
            base, length = int(r["duration"]), int(r["distance"])
        except (KeyError, IndexError, TypeError, ValueError):
            raise DrivingError("no car route found") from None
        when = arrive_at or self._now()
        probe = when - timedelta(seconds=base) if arrive_at else when
        total = round(base * rush_factor(probe, self.margin))
        dep = arrive_at - timedelta(seconds=total) if arrive_at else self._now()
        arr = arrive_at or dep + timedelta(seconds=total)
        return Route(length, total, total - base, dep, arr, [], live_traffic=False)
