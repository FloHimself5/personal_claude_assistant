"""Car travel times with live traffic (TomTom): Jarvis `drive_time` and a compact line for located
calendar events (transit briefing / leave-by reminder). Origin like transit: the fresh phone position
when away from home, else the saved home zone, else the `transit.home` address."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, time, timedelta, tzinfo
from typing import Any

from ..config import DrivingConfig
from .client import DrivingClient, DrivingError, Route

log = logging.getLogger(__name__)

Pos = Callable[[], tuple[float, float] | None]
PlaceFor = Callable[[str], Any]
"""Saved place by name (location service `place_for`): an object with name, lat, lon, or None."""


def _mins(seconds: int) -> int:
    return max(0, round(seconds / 60))


def duration_text(seconds: int) -> str:
    m = _mins(seconds)
    return f"{m // 60} h {m % 60:02d} min" if m >= 60 else f"{m} min"


def route_text(r: Route) -> str:
    delay = _mins(r.delay_s)
    traffic = f"+{delay} min traffic" if delay else "no traffic delay"
    if not r.live_traffic:
        traffic = (
            f"estimate, no live traffic, incl. {delay} min margin" if delay else "estimate, no live traffic"
        )
    return f"{duration_text(r.travel_s)} ({traffic}), {r.length_m / 1000:.1f} km"


@dataclass
class DriveResult:
    """One checked car route: what the route card shows."""

    origin: str
    destination: str
    start: tuple[float, float]
    end: tuple[float, float]
    route: Route
    leave_by: str = ""
    """'HH:MM' when an arrival time was given, else empty."""
    arrive_by: str = ""


class DrivingService:
    def __init__(
        self,
        cfg: DrivingConfig,
        client: DrivingClient,
        *,
        here: Pos | None = None,
        home_pos: Pos | None = None,
        home_text: str = "",
        buffer_minutes: int = 0,
        place_for: PlaceFor | None = None,
        tz: tzinfo | None = None,
        now_fn: Callable[[], datetime] | None = None,
    ) -> None:
        self.cfg, self.client = cfg, client
        self.here, self.home_pos, self.home_text = here, home_pos, home_text
        self.place_for = place_for
        self.buffer = timedelta(minutes=buffer_minutes)
        self.tz = tz or datetime.now().astimezone().tzinfo
        self._now = now_fn or (lambda: datetime.now(self.tz))

    def _hm(self, dt: datetime | None) -> str:
        return f"{dt.astimezone(self.tz):%H:%M}" if dt else "?"

    async def _find(self, query: str) -> tuple[str, tuple[float, float], bool] | None:
        """(name, (lat, lon), is_saved_place): a saved place first, else geocoded."""
        if self.place_for is not None and (z := self.place_for(query)) is not None:
            return z.name, (z.lat, z.lon), True
        s = await self.client.geocode(query)
        return (s.name, (s.lat, s.lon), False) if s else None

    async def origin(self, query: str = "") -> tuple[str, tuple[float, float]] | None:
        if query:
            f = await self._find(query)
            return (f[0], f[1]) if f else None
        if self.here is not None and (p := self.here()):
            return "current location", p
        if self.home_pos is not None and (p := self.home_pos()):
            return "home", p
        if self.home_text and (s := await self.client.geocode(self.home_text)):
            return "home", (s.lat, s.lon)
        return None

    def _parse_when(self, s: str) -> datetime:
        s, now = s.strip(), self._now()
        if len(s) <= 5 and ":" in s:
            h, m = s.split(":")
            dt = datetime.combine(now.date(), time(int(h), int(m)), self.tz)
            return dt if dt >= now - timedelta(minutes=5) else dt + timedelta(days=1)
        dt = datetime.fromisoformat(s)
        return dt if dt.tzinfo else dt.replace(tzinfo=self.tz)

    def _arrive(self, target: datetime | None) -> datetime | None:
        """TomTom needs a future arriveAt; a target (almost) now means "leave now"."""
        return target if target is not None and target > self._now() + timedelta(minutes=2) else None

    async def drive_time_text(self, destination: str, origin: str = "", arrive_by: str = "") -> str:
        return (await self.drive_time(destination, origin, arrive_by))[0]

    async def drive_time(
        self, destination: str, origin: str = "", arrive_by: str = ""
    ) -> tuple[str, DriveResult | None]:
        """(answer text, the route for a card; None on errors)."""
        try:
            target = self._parse_when(arrive_by) if arrive_by else None
        except ValueError:
            return "Error: arrive_by must be HH:MM or ISO (YYYY-MM-DDTHH:MM).", None
        try:
            start = await self.origin(origin)
            if start is None:
                return "Origin unknown (no current location or home; name an origin).", None
            dest = await self._find(destination)
            if dest is None:
                return f"Could not find {destination!r}.", None
            r = await self.client.route(start[1], dest[1], self._arrive(target))
        except DrivingError as e:
            return f"Car routing unavailable ({e}).", None
        res = DriveResult(start[0], dest[0], start[1], dest[1], r)
        out = f"🚗 {start[0]} → {dest[0]}: {route_text(r)}"
        if dest[2]:
            out += f" (saved place: {dest[0]})"
        if target is not None:
            leave = r.departure if self._arrive(target) else self._now()
            res.leave_by, res.arrive_by = self._hm(leave), self._hm(target)
            out += f"; leave by {res.leave_by} to arrive by {res.arrive_by}"
        return out, res

    async def event_line(self, event: Any) -> str | None:
        """'🚗 Car: leave by HH:MM — 25 min (+4 min traffic), 18.2 km' for a located event; None on error."""
        loc = (getattr(event, "location", "") or "").strip()
        start_at = getattr(event, "start", None)
        if not loc or not isinstance(start_at, datetime):
            return None
        try:
            start = await self.origin()
            dest = await self._find(loc)
            if start is None or dest is None:
                return None
            arrive = self._arrive(start_at - self.buffer)
            r = await self.client.route(start[1], dest[1], arrive)
        except Exception as e:  # never break the briefing / reminder
            log.info("driving line unavailable: %s", type(e).__name__)
            return None
        lead = f"leave by {self._hm(r.departure)} — " if arrive is not None else ""
        return f"🚗 Car: {lead}{route_text(r)}"
