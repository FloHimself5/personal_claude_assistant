"""EFA (Mentz) client for the VRR endpoint (https://efa.vrr.de/standard, free, no key; covers NRW incl.
DB regional and long-distance trains). Same interface and data types as the HAFAS `TransitClient`
(rate limit, cache, `TransitError`), so the service, briefing, reminders and widgets don't care which
backend is configured. Uses rapidJSON output of XML_STOPFINDER_REQUEST, XML_TRIP_REQUEST2 and XML_DM_REQUEST.

EFA has no journey refresh tokens: journeys carry `refresh_token=None`, so the service replans instead."""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from .client import Departure, Journey, Leg, Place, TransitClient, TransitError, _dt

TZ = ZoneInfo("Europe/Berlin")  # EFA expects local date/time in requests (answers are UTC)
COORD_FMT = "WGS84[DD.ddddd]"
BASE = {"outputFormat": "rapidJSON", "coordOutputFormat": COORD_FMT}
WALK_CLASSES = {97, 98, 99, 100, 105}  # footpaths / "stay in vehicle" / bike
# HAFAS-style product names -> EFA means-of-transport classes (for `products` filtering).
PRODUCT_CLASSES: dict[str, set[int]] = {
    "nationalExpress": {0, 14, 15, 16},
    "national": {0, 14, 15, 16},
    "regionalExpress": {0, 13},
    "regional": {0, 13},
    "suburban": {1},
    "subway": {2, 3},
    "tram": {3, 4},
    "bus": {5, 6, 7, 10, 11, 12, 17, 19},
    "ferry": {9},
    "taxi": {10},
}
ALL_CLASSES = set().union(*PRODUCT_CLASSES.values()) | {8}
ADDRESS_TYPES = {"singlehouse", "address", "street"}


def _coord(d: dict[str, Any]) -> tuple[float | None, float | None]:
    c = d.get("coord")
    if isinstance(c, list) and len(c) == 2:
        return float(c[0]), float(c[1])
    return None, None


def _stop_name(d: dict[str, Any]) -> str:
    """'Köln, Köln Hbf' -> 'Köln Hbf' (keep the city when the short name lacks it)."""
    name, short = str(d.get("name") or ""), str(d.get("disassembledName") or "")
    city = str((d.get("parent") or {}).get("name") or "")
    if short and city and short.startswith(city):
        return short
    return name or short


def parse_efa_place(d: dict[str, Any]) -> Place | None:
    lat, lon = _coord(d)
    if not d.get("name"):
        return None
    if d.get("type") == "stop" and d.get("id"):
        return Place(_stop_name(d), str(d["id"]), lat, lon, "stop")
    if lat is None or lon is None:
        return None
    return Place(str(d["name"]), None, lat, lon, "location")


def _line(t: dict[str, Any]) -> str:
    if t.get("disassembledName"):
        return str(t["disassembledName"])
    kind = str((t.get("properties") or {}).get("trainType") or "")
    num = str(t.get("number") or "")
    if kind and num and not num.startswith(kind):
        return f"{kind} {num}"
    return num or str(t.get("name") or "")


def _cancelled(d: dict[str, Any]) -> bool:
    return bool(d.get("isCancelled")) or any("CANCEL" in str(s) for s in d.get("realtimeStatus") or [])


def _delay(planned: datetime | None, estimated: datetime | None, realtime: bool) -> int | None:
    if not realtime or planned is None or estimated is None:
        return None
    return round((estimated - planned).total_seconds() / 60)


def parse_efa_leg(d: dict[str, Any]) -> Leg:
    o, de, t = d.get("origin") or {}, d.get("destination") or {}, d.get("transportation") or {}
    walking = (t.get("product") or {}).get("class") in WALK_CLASSES
    pdep, edep = _dt(o.get("departureTimePlanned")), _dt(o.get("departureTimeEstimated"))
    parr, earr = _dt(de.get("arrivalTimePlanned")), _dt(de.get("arrivalTimeEstimated"))
    status = d.get("realtimeStatus") or []
    realtime = not walking and (bool(d.get("isRealtimeControlled")) or "MONITORED" in status)
    return Leg(
        origin=str(o.get("name") or ""),
        destination=str(de.get("name") or ""),
        departure=edep or pdep,
        planned_departure=pdep,
        arrival=earr or parr,
        planned_arrival=parr,
        line="" if walking else _line(t),
        walking=walking,
        cancelled=_cancelled(d),
        delay_min=_delay(pdep, edep, realtime),
    )


def parse_efa_journey(d: dict[str, Any]) -> Journey:
    return Journey([parse_efa_leg(x) for x in d.get("legs") or []], None)


def parse_efa_departure(d: dict[str, Any]) -> Departure:
    t, loc = d.get("transportation") or {}, d.get("location") or {}
    planned, est = _dt(d.get("departureTimePlanned")), _dt(d.get("departureTimeEstimated"))
    props = loc.get("properties") or {}
    return Departure(
        when=est or planned,
        planned=planned,
        line=_line(t),
        direction=str((t.get("destination") or {}).get("name") or ""),
        platform=str(props.get("platformName") or props.get("platform") or ""),
        delay_min=_delay(planned, est, bool(d.get("isRealtimeControlled"))),
        cancelled=_cancelled(d),
    )


def _point(p: Place, prefix: str) -> dict[str, str]:
    if p.kind == "stop" and p.id:
        return {f"type_{prefix}": "any", f"name_{prefix}": p.id}
    if p.lat is None or p.lon is None:
        raise TransitError(f"no coordinates for {p.name}")
    return {f"type_{prefix}": "coord", f"name_{prefix}": f"{p.lon:.5f}:{p.lat:.5f}:{COORD_FMT}"}


def _local(dt: datetime) -> datetime:
    return dt.astimezone(TZ) if dt.tzinfo else dt


class EfaClient(TransitClient):
    def __init__(self, base_url: str = "https://efa.vrr.de/standard", *args: Any, **kwargs: Any) -> None:
        super().__init__(base_url, *args, **kwargs)
        self.products = [p for p in self.products if p in PRODUCT_CLASSES]

    def _product_params(self) -> dict[str, str]:
        if not self.products:
            return {}
        keep = set().union(*(PRODUCT_CLASSES[p] for p in self.products))
        excl = sorted(ALL_CLASSES - keep)
        return {"excludedMeans": "checkbox", **{f"exclMOT_{c}": "1" for c in excl}} if excl else {}

    async def locations(self, query: str, results: int = 1) -> list[Place]:
        data = await self._get(
            "locations", "/XML_STOPFINDER_REQUEST", {**BASE, "type_sf": "any", "name_sf": query}
        )
        # A house number in the query means an address: EFA ranks nearby stops above it, so prefer it.
        addr = bool(re.search(r"\d", query)) and not query.startswith("de:")
        rows = sorted(
            (data or {}).get("locations") or [],
            key=lambda d: (
                not (addr and d.get("type") in ADDRESS_TYPES),
                -int(d.get("matchQuality") or 0),
            ),
        )
        return [p for d in rows if (p := parse_efa_place(d))][:results]

    async def nearby(self, lat: float, lon: float, results: int = 1) -> list[Place]:
        data = await self._get(
            "nearby",
            "/XML_STOPFINDER_REQUEST",
            {**BASE, "type_sf": "coord", "name_sf": f"{lon:.5f}:{lat:.5f}:{COORD_FMT}"},
        )
        stops: list[dict[str, Any]] = []
        for loc in (data or {}).get("locations") or []:
            stops += loc.get("assignedStops") or []
        stops.sort(key=lambda d: d.get("distance") or 0)
        return [p for d in stops if (p := parse_efa_place({**d, "type": "stop"}))][:results]

    async def departures(self, stop_id: str, limit: int = 8, duration: int = 60) -> list[Departure]:
        data = await self._get(
            "departures",
            "/XML_DM_REQUEST",
            {
                **BASE,
                "type_dm": "any",
                "name_dm": stop_id,
                "mode": "direct",
                "useRealtime": "1",
                "useAllStops": "1",
                "limit": limit,
                **self._product_params(),
            },
        )
        rows = [parse_efa_departure(d) for d in (data or {}).get("stopEvents") or []]
        rows.sort(key=lambda r: r.when or r.planned or datetime.max.replace(tzinfo=TZ))
        horizon = datetime.now(TZ) + timedelta(minutes=duration)
        rows = [r for r in rows if r.when is None or r.when <= horizon] or rows
        return rows[:limit]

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
            **BASE,
            **_point(origin, "origin"),
            **_point(dest, "destination"),
            "calcNumberOfTrips": results,
            "useRealtime": "1",
            **self._product_params(),
        }
        when = arrival if arrival is not None else departure
        if when is not None:
            loc = _local(when)
            params |= {"itdDate": f"{loc:%Y%m%d}", "itdTime": f"{loc:%H%M}"}
            params["itdTripDateTimeDepArr"] = "arr" if arrival is not None else "dep"
        data = await self._get("journeys", "/XML_TRIP_REQUEST2", params)
        return [parse_efa_journey(j) for j in (data or {}).get("journeys") or []]

    async def refresh(self, token: str) -> Journey:
        raise TransitError("EFA has no journey refresh; replan instead")
