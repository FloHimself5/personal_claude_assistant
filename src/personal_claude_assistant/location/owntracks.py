"""Pure parsing of OwnTracks JSON messages (https://owntracks.org/booklet/tech/json/).

Only ``location``, ``transition``, ``waypoint`` and ``waypoints`` are used; every other ``_type``
(lwt, card, cmd, status, ...) parses to nothing. Invalid values raise ``PayloadError``."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

CONN = {"w": "wifi", "m": "mobile", "o": "offline"}
TRIGGERS = {
    "p": "ping",
    "c": "region",
    "b": "beacon",
    "r": "report",
    "u": "manual",
    "t": "timer",
    "v": "frequent",
}
MAX_REGIONS = 20
MAX_WAYPOINTS = 50


class PayloadError(ValueError):
    pass


@dataclass(frozen=True)
class Point:
    ts: float
    lat: float
    lon: float
    acc: float | None = None
    alt: float | None = None
    vel: float | None = None
    batt: int | None = None
    conn: str | None = None
    trigger: str | None = None
    regions: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Transition:
    ts: float
    event: str  # "enter" | "leave"
    zone: str
    lat: float | None = None
    lon: float | None = None
    acc: float | None = None


@dataclass(frozen=True)
class Waypoint:
    """A region defined on the phone (sent with ``_type: waypoint(s)``)."""

    name: str
    lat: float
    lon: float
    radius_m: float


Message = Point | Transition | list[Waypoint]


def _num(d: dict[str, Any], key: str, lo: float, hi: float, required: bool = False) -> float | None:
    v = d.get(key)
    if v is None:
        if required:
            raise PayloadError(f"missing {key}")
        return None
    if isinstance(v, bool) or not isinstance(v, int | float) or not math.isfinite(v) or not lo <= v <= hi:
        raise PayloadError(f"bad {key}")
    return float(v)


def _name(v: Any) -> str:
    if not isinstance(v, str) or not v.strip():
        raise PayloadError("bad region name")
    return " ".join(v.split())[:60]


def _ts(d: dict[str, Any]) -> float:
    return _num(d, "tst", 0, 1e11, required=True)  # type: ignore[return-value]


def _waypoint(d: Any) -> Waypoint:
    if not isinstance(d, dict):
        raise PayloadError("bad waypoint")
    return Waypoint(
        _name(d.get("desc")),
        _num(d, "lat", -90, 90, True),  # type: ignore[arg-type]
        _num(d, "lon", -180, 180, True),  # type: ignore[arg-type]
        _num(d, "rad", 0, 100_000) or 100.0,
    )


def parse(data: Any) -> Message | None:
    """One OwnTracks message -> Point / Transition / [Waypoint]; None for ignored types."""
    if not isinstance(data, dict):
        raise PayloadError("not a JSON object")
    kind = data.get("_type")
    if kind == "location":
        regions = data.get("inregions") or []
        if not isinstance(regions, list):
            raise PayloadError("bad inregions")
        batt = _num(data, "batt", 0, 100)
        trigger = data.get("t")
        conn = data.get("conn")
        return Point(
            ts=_ts(data),
            lat=_num(data, "lat", -90, 90, True),  # type: ignore[arg-type]
            lon=_num(data, "lon", -180, 180, True),  # type: ignore[arg-type]
            acc=_num(data, "acc", 0, 1e6),
            alt=_num(data, "alt", -1e4, 1e5),
            vel=_num(data, "vel", 0, 2000),
            batt=None if batt is None else int(batt),
            conn=CONN.get(conn, None) if isinstance(conn, str) else None,
            trigger=TRIGGERS.get(trigger, None) if isinstance(trigger, str) else None,
            regions=[_name(r) for r in regions[:MAX_REGIONS]],
        )
    if kind == "transition":
        event = data.get("event")
        if event not in ("enter", "leave"):
            raise PayloadError("bad transition event")
        return Transition(
            ts=_ts(data),
            event=event,
            zone=_name(data.get("desc")),
            lat=_num(data, "lat", -90, 90),
            lon=_num(data, "lon", -180, 180),
            acc=_num(data, "acc", 0, 1e6),
        )
    if kind == "waypoint":
        return [_waypoint(data)]
    if kind == "waypoints":
        wps = data.get("waypoints")
        if not isinstance(wps, list):
            raise PayloadError("bad waypoints")
        return [_waypoint(w) for w in wps[:MAX_WAYPOINTS]]
    return None
