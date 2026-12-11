"""TomTom routing (live traffic) + address search client with caches and a daily request cap.

The API key travels as a query parameter, so it never appears in errors: failures raise `DrivingError`
with only a status code or exception type (httpx request logging is lowered to WARNING in logsetup)."""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from dataclasses import dataclass, field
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
    points: list[tuple[float, float]] = field(default_factory=list)
    """Route geometry (lat, lon), simplified to at most `MAX_POINTS`; empty when TomTom sent none."""
    live_traffic: bool = True
    """False for the keyless estimate (free-flow time plus a rush-hour margin)."""


MAX_POINTS = 300


def _perp(p: tuple[float, float], a: tuple[float, float], b: tuple[float, float]) -> float:
    """Distance of `p` from segment a-b in degrees (lon scaled by cos(lat): fine for simplification)."""
    k = math.cos(math.radians(a[0]))
    px, py, ax, ay, bx, by = p[1] * k, p[0], a[1] * k, a[0], b[1] * k, b[0]
    dx, dy = bx - ax, by - ay
    if dx == dy == 0:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)))
    return math.hypot(px - ax - t * dx, py - ay - t * dy)


def _dp(pts: list[tuple[float, float]], eps: float) -> list[tuple[float, float]]:
    """Douglas-Peucker (iterative, keeps both ends)."""
    keep = [False] * len(pts)
    keep[0] = keep[-1] = True
    stack = [(0, len(pts) - 1)]
    while stack:
        i, j = stack.pop()
        best, idx = 0.0, -1
        for m in range(i + 1, j):
            d = _perp(pts[m], pts[i], pts[j])
            if d > best:
                best, idx = d, m
        if idx >= 0 and best > eps:
            keep[idx] = True
            stack += [(i, idx), (idx, j)]
    return [p for p, k in zip(pts, keep, strict=True) if k]


def simplify(pts: list[tuple[float, float]], max_points: int = MAX_POINTS) -> list[tuple[float, float]]:
    """Douglas-Peucker with a growing tolerance (~5 m first) until at most `max_points` remain; step
    sampling as a last resort. Ends are always kept."""
    if len(pts) <= max_points:
        return list(pts)
    eps = 0.00005
    out = _dp(pts, eps)
    while len(out) > max_points and eps < 1:
        eps *= 2
        out = _dp(out, eps)
    if len(out) > max_points:
        step = math.ceil(len(out) / (max_points - 1))
        out = out[:-1:step] + [out[-1]]
    return out


def route_points(route: dict[str, Any]) -> list[tuple[float, float]]:
    """All leg points of one calculateRoute route as (lat, lon), consecutive duplicates dropped."""
    pts: list[tuple[float, float]] = []
    for leg in route.get("legs") or []:
        for p in leg.get("points") or []:
            try:
                q = (round(float(p["latitude"]), 5), round(float(p["longitude"]), 5))
            except (KeyError, TypeError, ValueError):
                continue
            if not pts or pts[-1] != q:
                pts.append(q)
    return pts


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

    async def _get(
        self, path: str, params: dict[str, Any], ttl: float, parse: Callable[[Any], Any] | None = None
    ) -> Any:
        """GET with cache; `parse` turns the JSON into what gets cached and returned (it may raise
        `DrivingError`, then nothing is cached)."""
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
        if parse is not None:
            data = parse(data)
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
        params: dict[str, Any] = {"traffic": "true", "routeRepresentation": "polyline"}
        if arrive_at is not None:
            params["arriveAt"] = arrive_at.replace(microsecond=0).isoformat()
        else:
            params["departAt"] = "now"
        return await self._get(path, params, self.route_ttl, _parse_route)


def _parse_route(data: Any) -> Route:
    """Summary + simplified geometry of the first route (geometry comes in the same response)."""
    try:
        r = data["routes"][0]
        s = r["summary"]
        return Route(
            int(s["lengthInMeters"]),
            int(s["travelTimeInSeconds"]),
            int(s.get("trafficDelayInSeconds") or 0),
            _dt(s.get("departureTime")),
            _dt(s.get("arrivalTime")),
            simplify(route_points(r)),
        )
    except (KeyError, IndexError, TypeError, ValueError, AttributeError):
        raise DrivingError("no car route found") from None
