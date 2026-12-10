"""Location service: ingest OwnTracks messages, zone state + events, pause, queries for Jarvis.

Zone state (kv ``location:zones``) is the set of zones the phone is in. It changes from
config/phone-waypoint circles and ``inregions`` on accurate points, and from OwnTracks transitions;
every change becomes an ``arrived``/``left`` event (stored, logged, emitted on the bus, optional note)."""

from __future__ import annotations

import asyncio
import json
import logging
import math
import time
from collections.abc import Awaitable, Callable
from datetime import date, datetime, timedelta, tzinfo
from typing import Any

from ..config import LocationConfig
from .events import EventBus
from .owntracks import Message, Point, Transition, Waypoint
from .store import LocationStore, ZoneEvent
from .zones import Zone, diff, distance_m, fmt_distance, inside

log = logging.getLogger(__name__)

PAUSE_KEY = "location:paused_until"
ZONES_KEY = "location:zones"
WAYPOINTS_KEY = "location:waypoints"
FOREVER = "forever"
PRUNE_EVERY = 3600.0
ZONE_STALE = 6 * 3600
"""The glance "at <zone>" is dropped when the newest point is older than this."""
HISTORY_POINTS = 12

Send = Callable[[str], Awaitable[None]]


class LocationService:
    def __init__(
        self,
        cfg: LocationConfig,
        store: LocationStore,
        kv: Any,
        geocoder: Any | None = None,
        send: Send | None = None,
        tz: tzinfo | None = None,
        now_fn: Callable[[], float] = time.time,
    ) -> None:
        self.cfg, self.store, self.kv, self.geocoder, self.send = cfg, store, kv, geocoder, send
        self.tz = tz
        self._now = now_fn
        self.bus = EventBus()
        self.bus.subscribe(self._log_event)

    # --- zones ---------------------------------------------------------------------------------

    def waypoints(self) -> list[Zone]:
        try:
            return [Zone(**d) for d in json.loads(self.kv.get(WAYPOINTS_KEY) or "[]")]
        except (ValueError, TypeError):
            return []

    def zones(self) -> list[Zone]:
        """Config zones first (they win on a name clash), then regions defined on the phone."""
        out = [Zone(z.name, z.lat, z.lon, z.radius_m) for z in self.cfg.zones]
        names = {z.name.lower() for z in out}
        return out + [w for w in self.waypoints() if w.name.lower() not in names]

    def home(self) -> Zone | None:
        return next((z for z in self.zones() if z.name.lower() == "home"), None)

    def current_zones(self) -> set[str]:
        try:
            return set(json.loads(self.kv.get(ZONES_KEY) or "[]"))
        except ValueError:
            return set()

    async def _set_zones(self, after: set[str], ts: float, source: str) -> list[ZoneEvent]:
        before = self.current_zones()
        entered, left = diff(before, after)
        if not entered and not left:
            return []
        self.kv.set(ZONES_KEY, json.dumps(sorted(after)))
        events = [ZoneEvent(ts, "left", z, source) for z in left]
        events += [ZoneEvent(ts, "arrived", z, source) for z in entered]
        for e in events:
            self.store.add_event(e)
            await self.bus.emit(e)
        return events

    async def _log_event(self, e: ZoneEvent) -> None:
        log.info("location: %s %s (%s)", e.kind, e.zone, e.source)
        if self.cfg.notify_zones and self.send is not None:
            word = "Arrived at" if e.kind == "arrived" else "Left"
            await self.send(f"📍 {word} {e.zone} ({self._hm(e.ts)})")

    # --- pause ---------------------------------------------------------------------------------

    def paused_until(self) -> float | None:
        """Epoch seconds, ``math.inf`` (until resumed) or None (not paused)."""
        raw = self.kv.get(PAUSE_KEY)
        if not raw:
            return None
        if raw == FOREVER:
            return math.inf
        try:
            until = float(raw)
        except ValueError:
            return None
        return until if until > self._now() else None

    def is_paused(self) -> bool:
        return self.paused_until() is not None

    def pause(self, hours: float | None = None) -> str:
        if hours is not None and hours > 0:
            until = self._now() + hours * 3600
            self.kv.set(PAUSE_KEY, repr(until))
            return f"Location paused until {self._when(until)}; new points are dropped."
        self.kv.set(PAUSE_KEY, FOREVER)
        return "Location paused until you resume (/location resume); new points are dropped."

    def resume(self) -> str:
        self.kv.delete(PAUSE_KEY)
        return "Location tracking resumed."

    def status(self) -> str:
        until = self.paused_until()
        if until is None:
            state = "on"
        elif until == math.inf:
            state = "paused until resumed"
        else:
            state = f"paused until {self._when(until)}"
        p = self.current()
        last = f"last point {self._age(p.ts)} ago" if p else "no points yet"
        zones = ", ".join(sorted(self.current_zones())) or "none"
        return (
            f"Location: {state}; {last}; zones: {zones}; "
            f"{self.store.count()} point(s) kept {self.cfg.history_days:g} days."
        )

    # --- ingest --------------------------------------------------------------------------------

    async def ingest(self, msg: Message | None) -> str:
        """Handle one parsed message: "stored" | "paused" | "ignored" | "waypoints"."""
        if msg is None:
            return "ignored"
        if isinstance(msg, list):
            self._merge_waypoints(msg)
            return "waypoints"
        if self.is_paused():
            return "paused"
        if isinstance(msg, Transition):
            after = self.current_zones()
            (after.add if msg.event == "enter" else after.discard)(msg.zone)
            await self._set_zones(after, msg.ts, "transition")
            return "stored"
        self.store.add(msg)
        if msg.acc is None or msg.acc <= self.cfg.zone_accuracy_m:
            await self._set_zones(inside(self.zones(), msg.lat, msg.lon) | set(msg.regions), msg.ts, "zone")
        return "stored"

    def _merge_waypoints(self, wps: list[Waypoint]) -> None:
        current = {z.name: z for z in self.waypoints()}
        for w in wps:
            current[w.name] = Zone(w.name, w.lat, w.lon, w.radius_m)
        rows = [vars(z) for z in list(current.values())[-50:]]
        self.kv.set(WAYPOINTS_KEY, json.dumps(rows))

    # --- queries -------------------------------------------------------------------------------

    def current(self) -> Point | None:
        return self.store.latest()

    def fresh(self) -> Point | None:
        """Newest point if younger than fresh_minutes and at least fresh_accuracy_m accurate."""
        p = self.current()
        if p is None or self._now() - p.ts > self.cfg.fresh_minutes * 60:
            return None
        if p.acc is None or p.acc > self.cfg.fresh_accuracy_m:
            return None
        return p

    def at_home(self, p: Point) -> bool:
        if any(z.lower() == "home" for z in self.current_zones()):
            return True
        h = self.home()
        return h is not None and distance_m(p.lat, p.lon, h.lat, h.lon) <= h.radius_m

    def away_position(self) -> tuple[float, float] | None:
        """Fresh position when not at home (transit origin); None = use the configured home."""
        p = self.fresh()
        return (p.lat, p.lon) if p is not None and not self.at_home(p) else None

    def fresh_position(self) -> tuple[float, float] | None:
        p = self.fresh()
        return (p.lat, p.lon) if p is not None else None

    def zone_label(self) -> str | None:
        """Current zone name for the glance ("home" first), None when unknown or stale."""
        p = self.current()
        if p is None or self._now() - p.ts > ZONE_STALE:
            return None
        zones = sorted(self.current_zones(), key=lambda z: (z.lower() != "home", z.lower()))
        return zones[0] if zones else None

    async def where_am_i(self) -> str:
        p = self.current()
        if p is None:
            return "No location received yet (OwnTracks not set up or paused)."
        zones = sorted(self.current_zones(), key=lambda z: (z.lower() != "home", z.lower()))
        if zones:
            place = "at " + " / ".join(zones)
        else:
            addr = await self.geocoder.reverse(p.lat, p.lon) if self.geocoder is not None else None
            place = f"near {addr}" if addr else f"at {p.lat:.4f}, {p.lon:.4f}"
        bits = [f"{self._age(p.ts)} ago"]
        if p.acc is not None:
            bits.append(f"±{p.acc:.0f} m")
        if p.batt is not None:
            bits.append(f"battery {p.batt}%")
        out = f"You are {place} ({', '.join(bits)})."
        h = self.home()
        if h is not None and "home" not in (z.lower() for z in zones):
            out += f" {fmt_distance(distance_m(p.lat, p.lon, h.lat, h.lon))} from home."
        if self.is_paused():
            out += " Tracking is paused, so this may be outdated."
        return out

    def _day(self, day: str) -> date:
        today = datetime.fromtimestamp(self._now(), self.tz).date()
        d = (day or "today").strip().lower()
        if d == "today":
            return today
        if d == "yesterday":
            return today - timedelta(days=1)
        return date.fromisoformat(d)

    def history(self, day: str = "today") -> str:
        try:
            d = self._day(day)
        except ValueError:
            return "Error: day must be today, yesterday or YYYY-MM-DD."
        start = datetime.combine(d, datetime.min.time(), self.tz).timestamp()
        end = start + 86400
        points = self.store.between(start, end)
        events = self.store.events_between(start, end)
        if not points and not events:
            return f"No location history for {d:%a %d.%m.} (kept {self.cfg.history_days:g} days)."
        lines = [f"Location {d:%a %d.%m.}: {len(points)} point(s)."]
        for e in events:
            lines.append(f"• {self._hm(e.ts)} {e.kind} {e.zone}")
        step = max(1, math.ceil(len(points) / HISTORY_POINTS))
        sample = points[::step]
        if points and sample[-1] is not points[-1]:
            sample.append(points[-1])
        zones = self.zones()
        for p in sample:
            where = ", ".join(sorted(inside(zones, p.lat, p.lon))) or f"{p.lat:.4f}, {p.lon:.4f}"
            lines.append(f"· {self._hm(p.ts)} {where}")
        return "\n".join(lines)

    # --- chat command --------------------------------------------------------------------------

    async def command(self, msg: Any, arg: str) -> str:
        """`/location [status|pause [hours]|resume|where]`."""
        words = arg.split()
        sub = words[0].lower() if words else "status"
        if sub == "pause":
            if len(words) > 1:
                try:
                    hours = float(words[1].rstrip("h"))
                except ValueError:
                    return "Usage: /location pause [hours]"
                if not 0 < hours <= 24 * 365:
                    return "Usage: /location pause [hours] (hours > 0)"
                return self.pause(hours)
            return self.pause()
        if sub == "resume":
            return self.resume()
        if sub == "where":
            return await self.where_am_i()
        if sub == "status":
            return self.status()
        return "Usage: /location status | pause [hours] | resume | where"

    # --- background ----------------------------------------------------------------------------

    def prune(self) -> int:
        n = self.store.prune(self._now() - self.cfg.history_days * 86400)
        if n:
            log.info("location: pruned %d old row(s)", n)
        return n

    async def run(self, stop_event: asyncio.Event) -> None:
        while not stop_event.is_set():
            try:
                self.prune()
            except Exception:
                log.exception("location prune failed")
            try:
                await asyncio.wait_for(stop_event.wait(), PRUNE_EVERY)
            except TimeoutError:
                pass

    # --- formatting ----------------------------------------------------------------------------

    def _hm(self, ts: float) -> str:
        return datetime.fromtimestamp(ts, self.tz).strftime("%H:%M")

    def _when(self, ts: float) -> str:
        dt = datetime.fromtimestamp(ts, self.tz)
        today = datetime.fromtimestamp(self._now(), self.tz).date()
        return f"{dt:%H:%M}" if dt.date() == today else f"{dt:%a %d.%m. %H:%M}"

    def _age(self, ts: float) -> str:
        s = max(0, self._now() - ts)
        if s < 90:
            return f"{s:.0f} s"
        if s < 5400:
            return f"{s / 60:.0f} min"
        if s < 2 * 86400:
            return f"{s / 3600:.1f} h"
        return f"{s / 86400:.0f} days"
