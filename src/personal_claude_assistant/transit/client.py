"""transport.rest HAFAS client (https://v6.db.transport.rest, free, no key) with a rate limit and cache.

The public instance allows ~100 requests/min; we stay below that, cache answers briefly and raise
`TransitError` on timeouts, HTTP errors or bad payloads so callers can degrade gracefully."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from urllib.parse import quote

import httpx

PRODUCTS = (
    "nationalExpress",
    "national",
    "regionalExpress",
    "regional",
    "suburban",
    "bus",
    "ferry",
    "subway",
    "tram",
    "taxi",
)
TTL = {"locations": 86400.0, "nearby": 86400.0, "departures": 30.0, "journeys": 60.0, "refresh": 30.0}
COORD_DECIMALS = 5
"""Coordinates leave the machine with about one metre of precision (as in the EFA client): enough for a
walking leg, without the extra digits of a raw phone fix."""


def _coord(value: float) -> str:
    return str(round(float(value), COORD_DECIMALS))


class TransitError(RuntimeError):
    pass


class RateLimiter:
    """Sliding one-minute window; waits for a free slot (up to `max_wait` s), else raises."""

    def __init__(
        self,
        per_minute: int = 90,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
        max_wait: float = 20,
    ) -> None:
        self.per_minute, self.clock, self.sleep, self.max_wait = per_minute, clock, sleep, max_wait
        self.stamps: list[float] = []

    async def acquire(self) -> None:
        while True:
            now = self.clock()
            self.stamps = [t for t in self.stamps if now - t < 60]
            if len(self.stamps) < self.per_minute:
                self.stamps.append(now)
                return
            wait = 60 - (now - self.stamps[0])
            if wait > self.max_wait:
                raise TransitError("transit rate limit reached; try again in a minute")
            await self.sleep(wait)


@dataclass(frozen=True)
class Place:
    """A stop (has `id`) or an address/POI (has coordinates)."""

    name: str
    id: str | None = None
    lat: float | None = None
    lon: float | None = None
    kind: str = "stop"  # "stop" | "location"

    def as_param(self, prefix: str) -> dict[str, str]:
        if self.kind == "stop" and self.id:
            return {prefix: self.id}
        if self.lat is None or self.lon is None:
            raise TransitError(f"no coordinates for {self.name}")
        return {
            f"{prefix}.address": self.name,
            f"{prefix}.latitude": _coord(self.lat),
            f"{prefix}.longitude": _coord(self.lon),
        }

    def to_json(self) -> dict[str, Any]:
        return {"name": self.name, "id": self.id, "lat": self.lat, "lon": self.lon, "kind": self.kind}

    @classmethod
    def from_json(cls, d: dict[str, Any]) -> Place:
        return cls(d["name"], d.get("id"), d.get("lat"), d.get("lon"), d.get("kind", "stop"))


def parse_place(d: dict[str, Any]) -> Place | None:
    loc = d.get("location") or d
    lat, lon = loc.get("latitude"), loc.get("longitude")
    name = d.get("name") or d.get("address")
    if not name:
        return None
    if d.get("type") in ("stop", "station"):
        return Place(str(name), str(d["id"]), lat, lon, "stop")
    if lat is None or lon is None:
        return None
    return Place(str(d.get("address") or name), None, float(lat), float(lon), "location")


def _dt(v: Any) -> datetime | None:
    if not v:
        return None
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        return None


@dataclass(frozen=True)
class Leg:
    origin: str
    destination: str
    departure: datetime | None
    """Realtime if known, else planned."""
    planned_departure: datetime | None
    arrival: datetime | None
    planned_arrival: datetime | None
    line: str = ""
    walking: bool = False
    cancelled: bool = False
    delay_min: int | None = None
    """Departure delay in minutes (None = no realtime data)."""


@dataclass(frozen=True)
class Journey:
    legs: list[Leg] = field(default_factory=list)
    refresh_token: str | None = None

    @property
    def departure(self) -> datetime | None:
        return self.legs[0].departure if self.legs else None

    @property
    def arrival(self) -> datetime | None:
        return self.legs[-1].arrival if self.legs else None

    @property
    def first_ride(self) -> Leg | None:
        return next((g for g in self.legs if not g.walking), None)

    @property
    def rides(self) -> list[Leg]:
        return [g for g in self.legs if not g.walking]

    @property
    def cancelled(self) -> bool:
        return any(g.cancelled for g in self.legs)


def parse_leg(d: dict[str, Any]) -> Leg:
    line = d.get("line") or {}
    delay = d.get("departureDelay")
    planned_dep = _dt(d.get("plannedDeparture"))
    planned_arr = _dt(d.get("plannedArrival"))
    return Leg(
        origin=str((d.get("origin") or {}).get("name") or (d.get("origin") or {}).get("address") or ""),
        destination=str(
            (d.get("destination") or {}).get("name") or (d.get("destination") or {}).get("address") or ""
        ),
        departure=_dt(d.get("departure")) or planned_dep,
        planned_departure=planned_dep,
        arrival=_dt(d.get("arrival")) or planned_arr,
        planned_arrival=planned_arr,
        line=str(line.get("name") or ""),
        walking=bool(d.get("walking")),
        cancelled=bool(d.get("cancelled")),
        delay_min=None if delay is None else round(int(delay) / 60),
    )


def parse_journey(d: dict[str, Any]) -> Journey:
    return Journey([parse_leg(x) for x in d.get("legs") or []], d.get("refreshToken"))


@dataclass(frozen=True)
class Departure:
    when: datetime | None
    planned: datetime | None
    line: str
    direction: str
    platform: str = ""
    delay_min: int | None = None
    cancelled: bool = False


def parse_departure(d: dict[str, Any]) -> Departure:
    delay = d.get("delay")
    planned = _dt(d.get("plannedWhen"))
    return Departure(
        when=_dt(d.get("when")) or planned,
        planned=planned,
        line=str((d.get("line") or {}).get("name") or ""),
        direction=str(d.get("direction") or ""),
        platform=str(d.get("platform") or d.get("plannedPlatform") or ""),
        delay_min=None if delay is None else round(int(delay) / 60),
        cancelled=bool(d.get("cancelled")),
    )


class TransitClient:
    def __init__(
        self,
        base_url: str = "https://v6.db.transport.rest",
        products: list[str] | None = None,
        limiter: RateLimiter | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        clock: Callable[[], float] = time.monotonic,
        timeout: float = 12,
    ) -> None:
        self.base = base_url.rstrip("/")
        self.products = [p for p in (products or []) if p in PRODUCTS]
        self.limiter = limiter or RateLimiter()
        self.transport, self.clock, self.timeout = transport, clock, timeout
        self._cache: dict[str, tuple[float, Any]] = {}
        self.requests = 0

    async def _get(self, kind: str, path: str, params: dict[str, Any] | None = None) -> Any:
        params = {k: v for k, v in (params or {}).items() if v is not None}
        key = path + "?" + "&".join(f"{k}={params[k]}" for k in sorted(params))
        hit = self._cache.get(key)
        if hit and hit[0] > self.clock():
            return hit[1]
        await self.limiter.acquire()
        self.requests += 1
        try:
            async with httpx.AsyncClient(timeout=self.timeout, transport=self.transport) as c:
                r = await c.get(self.base + path, params=params)
        except httpx.HTTPError as e:
            raise TransitError(f"transit API unreachable ({type(e).__name__})") from e
        if r.status_code >= 400:
            raise TransitError(f"transit API {r.status_code}")
        try:
            data = r.json()
        except ValueError as e:
            raise TransitError("transit API sent no JSON") from e
        if len(self._cache) > 500:
            now = self.clock()
            self._cache = {k: v for k, v in self._cache.items() if v[0] > now}
        self._cache[key] = (self.clock() + TTL[kind], data)
        return data

    def _product_params(self) -> dict[str, str]:
        if not self.products:
            return {}
        return {p: "true" if p in self.products else "false" for p in PRODUCTS}

    async def locations(self, query: str, results: int = 1) -> list[Place]:
        data = await self._get(
            "locations",
            "/locations",
            {"query": query, "results": results, "addresses": "true", "poi": "true", "stops": "true"},
        )
        return [p for d in data or [] if (p := parse_place(d))]

    async def nearby(self, lat: float, lon: float, results: int = 1) -> list[Place]:
        data = await self._get(
            "nearby",
            "/locations/nearby",
            {"latitude": _coord(lat), "longitude": _coord(lon), "results": results},
        )
        return [p for d in data or [] if (p := parse_place(d))]

    async def departures(self, stop_id: str, limit: int = 8, duration: int = 60) -> list[Departure]:
        data = await self._get(
            "departures",
            f"/stops/{quote(stop_id, safe='')}/departures",
            {"results": limit, "duration": duration, **self._product_params()},
        )
        rows = data.get("departures", []) if isinstance(data, dict) else data or []
        return [parse_departure(d) for d in rows][:limit]

    async def journeys(
        self,
        origin: Place,
        dest: Place,
        *,
        arrival: datetime | None = None,
        departure: datetime | None = None,
        results: int = 3,
    ) -> list[Journey]:
        params: dict[str, Any] = {
            **origin.as_param("from"),
            **dest.as_param("to"),
            "results": results,
            "stopovers": "false",
            **self._product_params(),
        }
        if arrival is not None:
            params["arrival"] = arrival.isoformat()
        elif departure is not None:
            params["departure"] = departure.isoformat()
        data = await self._get("journeys", "/journeys", params)
        return [parse_journey(j) for j in (data or {}).get("journeys", [])]

    async def refresh(self, token: str) -> Journey:
        data = await self._get("refresh", f"/journeys/{quote(token, safe='')}", {"stopovers": "false"})
        j = (data or {}).get("journey")
        if not j:
            raise TransitError("journey refresh returned nothing")
        return parse_journey(j)
