"""Location service: ingest OwnTracks messages, zone state + events, pause, queries for Jarvis.

Zone state (kv ``location:zones``) is the set of zones the phone is in. It changes from
config/phone-waypoint circles and ``inregions`` on accurate points, and from OwnTracks transitions;
every change becomes an ``arrived``/``left`` event (stored, logged, emitted on the bus, optional note).

Two different things: *stored points* (raw position history, pruned after history_days) and *saved places*
(zones: named circles). Zones come from the ``location_zones`` table (saved by the user via chat, they
override config zones of the same name), config ``location.zones`` (``placeholder: true`` ones are ignored)
and OwnTracks regions defined on the phone."""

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
from .zones import Zone, diff, distance_m, fmt_distance, inside, match_zone

log = logging.getLogger(__name__)

PAUSE_KEY = "location:paused_until"
ZONES_KEY = "location:zones"
WAYPOINTS_KEY = "location:waypoints"
FOREVER = "forever"
PRUNE_EVERY = 3600.0
ZONE_STALE = 6 * 3600
"""The glance "at <zone>" is dropped when the newest point is older than this."""
HISTORY_POINTS = 12
SET_MAX_AGE = 15 * 60
SET_MAX_ACC = 100.0
"""Saving a zone at the current position needs a point at most this old (s) and this accurate (m)."""
RADIUS_RANGE = (25.0, 5000.0)
PUBLISH_HINT = 'Open OwnTracks and tap "Publish" (the upload arrow) to send a fresh position, then ask again.'
NO_HOME_HINT = "No home saved yet — say 'set my current location as home'."

Send = Callable[[str], Awaitable[None]]
Choose = Callable[[str, list[str]], Awaitable[str | None]]
"""Show text with buttons; returns the clicked label, or None on timeout."""
Chooser = Callable[[str, str], Choose | None]
"""(channel, chat_id) -> Choose for that chat, or None when buttons aren't possible."""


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
        self.chooser: Chooser | None = None
        """Set by the app: confirmation buttons for `/location sethome`."""

    # --- zones ---------------------------------------------------------------------------------

    def waypoints(self) -> list[Zone]:
        try:
            rows = json.loads(self.kv.get(WAYPOINTS_KEY) or "[]")
            return [Zone(**{**d, "source": "owntracks"}) for d in rows]
        except (ValueError, TypeError):
            return []

    def config_zones(self) -> list[Zone]:
        """Real config zones (``placeholder: true`` entries are templates and count as unset)."""
        return [Zone(z.name, z.lat, z.lon, z.radius_m, "config") for z in self.cfg.zones if not z.placeholder]

    def placeholders(self) -> list[str]:
        return [z.name for z in self.cfg.zones if z.placeholder]

    def zones(self) -> list[Zone]:
        """Effective zones: saved (DB) first, then config, then phone regions; first wins on a name clash."""
        out: list[Zone] = []
        names: set[str] = set()
        for z in self.store.zones() + self.config_zones() + self.waypoints():
            if z.name.lower() not in names:
                names.add(z.name.lower())
                out.append(z)
        return out

    def zone(self, name: str) -> Zone | None:
        return next((z for z in self.zones() if z.name.lower() == name.strip().lower()), None)

    def place_for(self, query: str) -> Zone | None:
        """A saved place named by `query` ("the gym", "zum Gym"), else None: for directions and transit."""
        return match_zone(self.zones(), query)

    def home(self) -> Zone | None:
        return self.zone("home")

    def saved_home(self) -> Zone | None:
        """Home saved by the user (DB), else None."""
        return next((z for z in self.store.zones() if z.name.lower() == "home"), None)

    def home_position(self) -> tuple[float, float] | None:
        """Saved home coordinates (transit origin, warnings fallback), None when not saved."""
        h = self.saved_home()
        return (h.lat, h.lon) if h is not None else None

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
        places = ", ".join(z.name for z in self.zones()) or "none"
        return (
            f"Location: {state}; {last}; in zone(s): {zones}; saved places (zones): {places}; "
            f"{self.store.count()} stored point(s) (position history, kept {self.cfg.history_days:g} days)."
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

    def warn_position(self) -> tuple[float, float] | None:
        """Weather-warning location: fresh position, else the saved home, else None (configured place)."""
        return self.fresh_position() or self.home_position()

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
        if h is None:
            out += " " + NO_HOME_HINT
        elif "home" not in (z.lower() for z in zones):
            out += f" {fmt_distance(distance_m(p.lat, p.lon, h.lat, h.lon))} from home."
        if self.is_paused():
            out += " Tracking is paused, so this may be outdated."
        return out

    # --- saved places (zones) -------------------------------------------------------------------

    def zones_text(self) -> str:
        """Saved places (zones) by source, plus the stored-point count (they are not places)."""
        lines = ["Saved places (zones):"]
        labels = {"user": "saved by you", "config": "from config.yaml", "owntracks": "OwnTracks region"}
        zs = self.zones()
        for z in zs:
            lines.append(f"• {z.name} — radius {z.radius_m:.0f} m, {labels.get(z.source, z.source)}")
        if not zs:
            lines.append("• none")
        names = {z.name.lower() for z in zs}
        for n in self.placeholders():
            if n.lower() not in names:
                lines.append(f"• {n} — not set (config placeholder only)")
        if "home" not in names:
            lines.append(NO_HOME_HINT)
        lines.append(
            f"Stored points (position history, not places): {self.store.count()}, "
            f"kept {self.cfg.history_days:g} days."
        )
        return "\n".join(lines)

    async def _place(self, lat: float, lon: float) -> str:
        addr = await self.geocoder.reverse(lat, lon) if self.geocoder is not None else None
        return f"near {addr}" if addr else f"at {lat:.4f}, {lon:.4f}"

    async def set_zone(
        self,
        name: str,
        choose: Choose | None,
        radius_m: float = 150,
        lat: float | None = None,
        lon: float | None = None,
        address: str | None = None,
    ) -> str:
        """Save a zone (after Save/Cancel buttons) at lat/lon, a geocoded address or the fresh position."""
        name = " ".join((name or "").split())
        if not name or len(name) > 40:
            return "Error: give the place a short name (e.g. home, work)."
        try:
            radius = float(radius_m)
        except (TypeError, ValueError):
            return "Error: radius_m must be a number."
        if not RADIUS_RANGE[0] <= radius <= RADIUS_RANGE[1]:
            return f"Error: radius_m must be {RADIUS_RANGE[0]:.0f}–{RADIUS_RANGE[1]:.0f} m."
        if lat is not None or lon is not None:
            if lat is None or lon is None or not (-90 <= lat <= 90 and -180 <= lon <= 180):
                return "Error: give both lat and lon (valid coordinates)."
            how = "from the given coordinates"
        elif address and address.strip():
            search = getattr(self.geocoder, "search", None)
            if search is None:
                return "Error: address lookup is not available; save it at your current position instead."
            hit = await search(address)
            if hit is None:
                return f"Could not find the address '{address.strip()}'. Try a fuller address."
            lat, lon, _ = hit
            how = f"address '{address.strip()}'"
        else:
            p = self.current()
            if p is None:
                return f"No position received yet, so I can't save '{name}' here. {PUBLISH_HINT}"
            age = self._now() - p.ts
            if age > SET_MAX_AGE:
                old_s = self._age(p.ts)
                return f"Your last position is {old_s} old — too old to save '{name}'. {PUBLISH_HINT}"
            if p.acc is None or p.acc > SET_MAX_ACC:
                acc = "unknown" if p.acc is None else f"±{p.acc:.0f} m"
                return (
                    f"Your last position is too inaccurate ({acc}, need < {SET_MAX_ACC:.0f} m) to save "
                    f"'{name}'. {PUBLISH_HINT}"
                )
            lat, lon = p.lat, p.lon
            how = f"your current position ({self._age(p.ts)} old, ±{p.acc:.0f} m)"
        if choose is None:
            return "Can't ask for confirmation in this chat; place not saved."
        new = Zone(name, lat, lon, radius, "user")
        old = self.zone(name)
        where = await self._place(lat, lon)
        card = [f"Save place **{name}**?", f"📍 {where} ({how})", f"Radius {radius:.0f} m"]
        if old is not None:
            moved = fmt_distance(distance_m(old.lat, old.lon, lat, lon))
            card.append(f"Replaces the current {old.name} ({old.source}, moved {moved}).")
        elif name.lower() in (n.lower() for n in self.placeholders()):
            card.append("Replaces the config placeholder.")
        answer = await choose("\n".join(card), ["Save", "Cancel"])
        if answer != "Save":
            return "Not saved (cancelled)." if answer else "Not saved (no answer)."
        self.store.save_zone(new, self._now())
        await self._refresh_zone_state()
        return f"Saved place '{name}' (radius {radius:.0f} m)."

    async def remove_zone(self, name: str, choose: Choose | None) -> str:
        name = (name or "").strip()
        saved = next((z for z in self.store.zones() if z.name.lower() == name.lower()), None)
        if saved is None:
            z = self.zone(name)
            if z is not None and z.source == "config":
                return f"'{z.name}' is set in config.yaml (location.zones); remove it there."
            if z is not None and z.source == "owntracks":
                return f"'{z.name}' is a region defined in the OwnTracks app; remove it there."
            return f"No saved place named '{name}'."
        if choose is None:
            return "Can't ask for confirmation in this chat; not removed."
        if await choose(f"Remove saved place **{saved.name}**?", ["Remove", "Cancel"]) != "Remove":
            return "Not removed."
        self.store.remove_zone(saved.name)
        await self._refresh_zone_state()
        fallback = self.zone(saved.name)
        tail = f" ({fallback.source} '{fallback.name}' applies again)" if fallback is not None else ""
        return f"Removed saved place '{saved.name}'{tail}."

    async def _refresh_zone_state(self) -> None:
        """Re-evaluate the zone state against the newest accurate point after the zones changed."""
        p = self.current()
        if p is None or self._now() - p.ts > ZONE_STALE:
            return
        if p.acc is None or p.acc <= self.cfg.zone_accuracy_m:
            await self._set_zones(inside(self.zones(), p.lat, p.lon) | set(p.regions), self._now(), "zone")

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
        """`/location [status|pause [hours]|resume|where|zones|sethome [radius_m]]`."""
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
        if sub == "zones":
            return self.zones_text()
        if sub == "sethome":
            radius = 150.0
            if len(words) > 1:
                try:
                    radius = float(words[1].rstrip("m"))
                except ValueError:
                    return "Usage: /location sethome [radius_m]"
            choose = None
            if self.chooser is not None and msg is not None:
                choose = self.chooser(msg.channel, msg.chat_id)
            return await self.set_zone("home", choose, radius)
        return "Usage: /location status | pause [hours] | resume | where | zones | sethome [radius_m]"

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
