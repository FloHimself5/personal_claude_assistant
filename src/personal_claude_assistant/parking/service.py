"""ParkingService: car Bluetooth events -> parking spot; `where_did_i_park` text; `/park` command."""

from __future__ import annotations

import logging
import time
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from typing import Any

from ..config import ParkingConfig
from ..location.zones import Zone, distance_m, fmt_distance
from .store import ParkingStore, Spot

log = logging.getLogger(__name__)

Zones = Callable[[], list[Zone]]
Reverse = Callable[[float, float], Awaitable[str | None]]
Post = Callable[[str], Awaitable[Any]]
ROUTE_WINDOW = timedelta(hours=3)
WALK_M_PER_MIN = 80.0
WALK_DETOUR = 1.3
"""Straight line -> street distance factor for the walking-minutes estimate."""


def age_text(seconds: float) -> str:
    m = int(max(0, seconds) // 60)
    if m < 1:
        return "just now"
    if m < 60:
        return f"{m} min ago"
    h = m // 60
    return f"{h} h ago" if h < 24 else f"{h // 24} d ago"


class ParkingService:
    def __init__(
        self,
        cfg: ParkingConfig,
        store: ParkingStore,
        zones: Zones | None = None,
        reverse: Reverse | None = None,
        *,
        driving: Any = None,
        calendar: Any = None,
        post: Post | None = None,
        clock: Callable[[], float] = time.time,
        instance: str = "",
        person: str = "",
    ) -> None:
        self.instance, self.person = instance, person
        self.cfg, self.store = cfg, store
        self.zones, self.reverse = zones or (lambda: []), reverse
        self.driving, self.calendar, self.post, self.clock = driving, calendar, post, clock

    def known_zone(self, lat: float, lon: float) -> str | None:
        """Name of a saved place the point is in (zone radius, at least `ignore_radius_m`), else None."""
        for z in self.zones():
            if distance_m(lat, lon, z.lat, z.lon) <= max(z.radius_m, self.cfg.ignore_radius_m):
                return z.name
        return None

    async def event(
        self, kind: str, lat: float | None, lon: float | None, acc: float | None, ts: float | None
    ) -> str:
        """Handles one car event; returns what happened (stored|ignored|left|nofix|noop)."""
        ts = ts if ts and ts > 0 else self.clock()
        if kind == "connected":
            left = self.store.mark_left(ts)
            log.info("parking: car connected (spot %s)", "marked as left" if left else "unchanged")
            if self.cfg.route_on_connect:
                try:
                    await self._route_hint()
                except Exception:  # a hint is a bonus
                    log.exception("parking: route hint failed")
            return "left" if left else "noop"
        if lat is None or lon is None:
            log.info("parking: car disconnected without a position fix; nothing stored")
            return "nofix"
        if zone := self.known_zone(lat, lon):
            log.info("parking: car disconnected at saved place %r; ignored", zone)
            return "ignored"
        spot = self.store.add(ts, lat, lon, acc, self.instance, self.person)
        log.info("parking: spot stored")
        if self.reverse is not None:
            try:
                if addr := await self.reverse(lat, lon):
                    self.store.set_address(spot.id, addr)
            except Exception:
                log.info("parking: reverse geocoding failed")
        return "stored"

    async def _route_hint(self) -> None:
        if self.driving is None or self.calendar is None or self.post is None:
            return
        now = datetime.now().astimezone()
        events = await self.calendar.events(now, now + ROUTE_WINDOW)
        nxt = next(
            (
                e
                for e in sorted(events, key=lambda e: str(e.start))
                if getattr(e, "location", "") and isinstance(e.start, datetime) and e.start >= now
            ),
            None,
        )
        if nxt is None:
            return
        text = await self.driving.drive_time_text(nxt.location, "", nxt.start.strftime("%H:%M"))
        await self.post(f"🚗 Next up: {nxt.title}\n{text}")

    def parked_by(self, s: Spot) -> str:
        """Who parked it when that was not this instance (shared car), else ""."""
        if s.by_instance and s.by_instance != self.instance:
            return s.by_person or s.by_instance
        return ""

    def address(self, s: Spot) -> str:
        return s.address or f"{s.lat:.5f}, {s.lon:.5f}"

    def current(self, here: tuple[float, float] | None = None) -> dict[str, Any] | None:
        """The latest spot for the app's widget: {ts, address, left, walk_min|null, maps_url} or None."""
        s = self.store.latest()
        if s is None:
            return None
        walk = None
        if here is not None:
            walk = max(1, round(distance_m(here[0], here[1], s.lat, s.lon) * WALK_DETOUR / WALK_M_PER_MIN))
        return {
            "ts": s.ts,
            "address": self.address(s),
            "left": s.left_ts is not None,
            **({"by": by} if (by := self.parked_by(s)) else {}),
            "walk_min": walk,
            "maps_url": f"https://www.google.com/maps/dir/?api=1&destination={s.lat:.6f},{s.lon:.6f}&travelmode=walking",
        }

    def describe(self, s: Spot) -> str:
        by = self.parked_by(s)
        out = (
            f"{'Parked by ' + by if by else 'Parked'} {age_text(self.clock() - s.ts)} near {self.address(s)}"
        )
        if s.acc is not None:
            out += f" (±{s.acc:.0f} m)"
        if s.left_ts is not None:
            out += f"; the car has been in use since {age_text(self.clock() - s.left_ts)}"
        return out + "."

    def where_did_i_park(self) -> tuple[str, Spot | None]:
        s = self.store.latest()
        if s is None:
            return (
                "No parking spot remembered yet (car Bluetooth not set up, or only parked at saved places).",
                None,
            )
        return self.describe(s), s

    async def command(self, msg: Any, arg: str) -> str:
        """`/park [status|clear]`."""
        sub = (arg.split() or ["status"])[0].lower()
        if sub == "clear":
            return f"Cleared {self.store.clear()} remembered spot(s)."
        if sub != "status":
            return "Usage: /park [status|clear]"
        text, s = self.where_did_i_park()
        if s is not None:
            text += f"\n{len(self.store.history(50))} spot(s) kept for {self.store.keep_days:.0f} days."
        return text

    def distance_text(self, lat: float, lon: float, s: Spot) -> str:
        return fmt_distance(distance_m(lat, lon, s.lat, s.lon))
