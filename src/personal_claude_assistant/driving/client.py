"""TomTom routing (live traffic) + address search client with caches and a daily request cap.

The API key travels as a query parameter, so it never appears in errors: failures raise `DrivingError`
with only a status code or exception type (httpx request logging is lowered to WARNING in logsetup)."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any
from urllib.parse import quote

import httpx

API_URL = "https://api.tomtom.com"


class DrivingError(RuntimeError):
    pass


@dataclass
class Spot:
    name: str
    lat: float
    lon: float


@dataclass
class Route:
    length_m: int
    travel_s: int
    delay_s: int
    departure: datetime | None
    arrival: datetime | None


def _dt(v: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(str(v)) if v else None
    except ValueError:
        return None


class DrivingClient:
    def __init__(
        self,
        key: str,
        *,
        api_url: str = API_URL,
        country: str = "DE",
        daily_cap: int = 500,
        route_ttl: float = 300,
        geo_ttl: float = 7 * 86400,
        transport: httpx.AsyncBaseTransport | None = None,
        clock: Callable[[], float] = time.monotonic,
        today: Callable[[], date] = date.today,
        timeout: float = 12,
    ) -> None:
        self._key = key
        self.base, self.country, self.daily_cap = api_url.rstrip("/"), country, daily_cap
        self.route_ttl, self.geo_ttl = route_ttl, geo_ttl
        self.transport, self.clock, self.today, self.timeout = transport, clock, today, timeout
        self._cache: dict[str, tuple[float, Any]] = {}
        self._day: date | None = None
        self.requests = 0
        """Requests sent today (reset at the local date change)."""

    def _count(self) -> None:
        d = self.today()
        if d != self._day:
            self._day, self.requests = d, 0
        if self.requests >= self.daily_cap:
            raise DrivingError("daily TomTom request cap reached")
        self.requests += 1

    async def _get(self, path: str, params: dict[str, Any], ttl: float) -> Any:
        key = path + "?" + "&".join(f"{k}={params[k]}" for k in sorted(params))
        hit = self._cache.get(key)
        if hit and hit[0] > self.clock():
            return hit[1]
        self._count()
        try:
            async with httpx.AsyncClient(timeout=self.timeout, transport=self.transport) as c:
                r = await c.get(self.base + path, params={**params, "key": self._key})
        except httpx.HTTPError as e:
            raise DrivingError(f"TomTom unreachable ({type(e).__name__})") from None
        if r.status_code >= 400:
            raise DrivingError(f"TomTom API {r.status_code}")
        try:
            data = r.json()
        except ValueError:
            raise DrivingError("TomTom sent no JSON") from None
        if len(self._cache) > 500:
            now = self.clock()
            self._cache = {k: v for k, v in self._cache.items() if v[0] > now}
        self._cache[key] = (self.clock() + ttl, data)
        return data

    async def geocode(self, query: str) -> Spot | None:
        q = " ".join(query.split())
        if not q:
            return None
        path = f"/search/2/search/{quote(q, safe='')}.json"
        data = await self._get(path, {"limit": 1, "countrySet": self.country}, self.geo_ttl)
        try:
            r = data["results"][0]
            name = (r.get("address") or {}).get("freeformAddress") or (r.get("poi") or {}).get("name") or q
            return Spot(str(name), float(r["position"]["lat"]), float(r["position"]["lon"]))
        except (KeyError, IndexError, TypeError, ValueError):
            return None

    async def route(
        self, start: tuple[float, float], end: tuple[float, float], arrive_at: datetime | None = None
    ) -> Route:
        """Fastest car route with live traffic; `arrive_at` (aware, future) plans backwards, else now."""
        path = f"/routing/1/calculateRoute/{start[0]:.5f},{start[1]:.5f}:{end[0]:.5f},{end[1]:.5f}/json"
        params: dict[str, Any] = {"traffic": "true"}
        if arrive_at is not None:
            params["arriveAt"] = arrive_at.replace(microsecond=0).isoformat()
        else:
            params["departAt"] = "now"
        data = await self._get(path, params, self.route_ttl)
        try:
            s = data["routes"][0]["summary"]
            return Route(
                int(s["lengthInMeters"]),
                int(s["travelTimeInSeconds"]),
                int(s.get("trafficDelayInSeconds") or 0),
                _dt(s.get("departureTime")),
                _dt(s.get("arrivalTime")),
            )
        except (KeyError, IndexError, TypeError, ValueError):
            raise DrivingError("no car route found") from None
