"""Leave-by reminders, briefing line and Jarvis queries over the transport.rest HAFAS API.

Background tick: for today's/tomorrow's located calendar events, plan a journey from home that arrives
`buffer_minutes` early (once, stored in the kv table), remind at leave-by − `lead_minutes` with an
"Other connections" button, and re-check delays ~30 and ~10 min before leaving (note on a shift of
≥5 min or a cancellation). Every network failure degrades to "no line / no reminder this tick"."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, time, timedelta, tzinfo
from typing import Any

from ..config import TransitConfig
from ..core.interfaces import ActionCallback
from ..core.notice import LIVE_LEAD_MINUTES
from . import plan
from .client import Journey, Place, TransitClient, TransitError
from .plan import Trip

log = logging.getLogger(__name__)

HOME_KEY = "transit:home"
TRIPS_KEY = "transit:trips"
LOC_KEY = "transit:loc:"
RETRY = timedelta(minutes=60)
"""Wait before planning again after a failed plan (no route, API down)."""
OTHER = "Other connections"

Send = Callable[[str, dict[str, ActionCallback] | None], Awaitable[None]]
LiveSend = Callable[[str, dict[str, Any]], Awaitable[None]]
"""(text, live payload): one in-place live leave-by update for the phone app (`core.notice.live_notice`)."""
Here = Callable[[], tuple[float, float] | None]
"""Fresh phone position when away from home (location service), else None."""
HERE_NAME = "Current location"
HomePos = Callable[[], tuple[float, float] | None]
"""Home saved in the location service (coordinates), else None -> transit.home text."""
HOME_NAME = "Home"
PlaceFor = Callable[[str], Any]
"""Saved place by name (location service `place_for`): an object with name, lat, lon, or None."""


class TransitService:
    def __init__(
        self,
        cfg: TransitConfig,
        client: TransitClient,
        kv: Any,
        calendar: Any | None = None,
        send: Send | None = None,
        tz: tzinfo | None = None,
        now_fn: Callable[[], datetime] | None = None,
        here: Here | None = None,
        home_pos: HomePos | None = None,
        place_for: PlaceFor | None = None,
    ) -> None:
        self.cfg, self.client, self.kv, self.calendar, self.send = cfg, client, kv, calendar, send
        self.here = here
        self.home_pos = home_pos
        self.place_for = place_for
        self.tz = tz or datetime.now().astimezone().tzinfo
        self._now = now_fn or (lambda: datetime.now(self.tz))
        self._failed: dict[str, datetime] = {}
        self.driving: Any | None = None
        self.live_send: LiveSend | None = None
        """Optional DrivingService: its `event_line(event)` is appended to briefing and reminder."""

    # --- places --------------------------------------------------------------------------------

    def _ns(self, key: str) -> str:
        """Cached places hold provider-specific stop ids: keep EFA's apart from HAFAS's (old keys)."""
        provider = getattr(self.cfg, "provider", "hafas")
        return key if provider == "hafas" else f"{key.rstrip(':')}@{provider}:"

    async def home(self) -> Place | None:
        """Saved home zone (location service) first, then transit.home_stop_id / transit.home."""
        pos = self.home_pos() if self.home_pos is not None else None
        if pos is not None:
            return Place(HOME_NAME, None, pos[0], pos[1], "location")
        if self.cfg.home_stop_id:
            return Place(self.cfg.home or "home", self.cfg.home_stop_id, kind="stop")
        if not self.cfg.home:
            return None
        raw = self.kv.get(self._ns(HOME_KEY))
        if raw:
            d = json.loads(raw)
            if d.get("query") == self.cfg.home:
                return Place.from_json(d["place"])
        found = await self.client.locations(self.cfg.home)
        if not found:
            return None
        self.kv.set(self._ns(HOME_KEY), json.dumps({"query": self.cfg.home, "place": found[0].to_json()}))
        return found[0]

    def current_place(self) -> Place | None:
        """The phone's fresh position (not at home) as a journey origin, else None."""
        pos = self.here() if self.here is not None else None
        return Place(HERE_NAME, None, pos[0], pos[1], "location") if pos else None

    async def origin(self) -> Place | None:
        """Journey start: the current position when fresh and away from home, else home."""
        return self.current_place() or await self.home()

    async def home_stop(self) -> Place | None:
        h = await self.home()
        if h is None or h.kind == "stop":
            return h
        near = await self.client.nearby(h.lat, h.lon)  # type: ignore[arg-type]
        return near[0] if near else None

    async def _saved(self, query: str) -> tuple[Place, str] | None:
        """A saved place (zone) as the stop nearest to it, else a coordinate place; with its name."""
        z = self.place_for(query) if self.place_for is not None else None
        if z is None:
            return None
        near = await self.client.nearby(z.lat, z.lon)
        return (near[0] if near else Place(z.name, None, z.lat, z.lon, "location")), z.name

    async def resolve(self, query: str) -> Place | None:
        if (saved := await self._saved(query)) is not None:
            return saved[0]
        key = self._ns(LOC_KEY) + plan._norm(query)
        if raw := self.kv.get(key):
            return Place.from_json(json.loads(raw))
        found = await self.client.locations(query)
        if not found:
            return None
        self.kv.set(key, json.dumps(found[0].to_json()))
        return found[0]

    # --- stored trips --------------------------------------------------------------------------

    def _trips(self) -> dict[str, dict[str, Any]]:
        raw = self.kv.get(TRIPS_KEY)
        try:
            return json.loads(raw) if raw else {}
        except ValueError:
            return {}

    def _save(self, trips: dict[str, dict[str, Any]]) -> None:
        cutoff = self._now() - timedelta(days=1)
        keep = {k: v for k, v in trips.items() if datetime.fromisoformat(v["start"]) > cutoff}
        self.kv.set(TRIPS_KEY, json.dumps(keep))

    @staticmethod
    def key(event: Any) -> str:
        return f"{event.id}|{event.start.isoformat()}|{plan._norm(event.location or '')}"

    # --- planning ------------------------------------------------------------------------------

    async def candidates(self, now: datetime) -> list[Any]:
        """Today's and tomorrow's timed, located, not-online events that start after `now`."""
        if self.calendar is None:
            return []
        end = datetime.combine(now.date() + timedelta(days=2), time(0), self.tz)
        events = await self.calendar.events(now, end)
        return [
            e
            for e in events
            if not plan.skip_reason(e, self.cfg.home) and isinstance(e.start, datetime) and e.start > now
        ]

    async def plan_event(self, event: Any) -> Trip | None:
        """Plan a journey for `event` (None: no route, location unknown, or the location is home)."""
        home = await self.home()
        if home is None:
            return None
        dest = await self.resolve(event.location)
        if dest is None or plan.same_place(home, dest):
            return None
        start = self.current_place() or home
        target = event.start - timedelta(minutes=self.cfg.buffer_minutes)
        j = plan.choose(await self.client.journeys(start, dest, arrival=target, results=3), target)
        return Trip.from_journey(event, dest, target, j) if j else None

    async def _fresh(self, t: Trip) -> tuple[Journey | None, bool]:
        """Current journey for a stored trip: refreshed by token, else (or when the refreshed one is
        cancelled) replanned. Returns (journey or None, whether the stored connection was cancelled)."""
        cancelled = False
        if t.refresh:
            try:
                j = await self.client.refresh(t.refresh)
                if not j.cancelled:
                    return j, False
                cancelled = True
            except TransitError as e:
                log.info("journey refresh failed (%s); replanning", e)
        start = await self.origin()
        if start is None:
            return None, cancelled
        target = datetime.fromisoformat(t.target)
        try:
            js = await self.client.journeys(start, Place.from_json(t.dest), arrival=target, results=3)
        except TransitError as e:  # the stored plan still holds: the leave-by reminder must go out
            log.info("replanning failed (%s); keeping the stored plan", e)
            return None, cancelled
        return plan.choose(js, target), cancelled

    async def alternatives(self, t: Trip, n: int = 3) -> list[Journey]:
        start = await self.origin()
        if start is None:
            return []
        target = datetime.fromisoformat(t.target)
        js = await self.client.journeys(start, Place.from_json(t.dest), arrival=target, results=n + 1)
        js = [j for j in js if j.departure and j.departure.isoformat() != t.leave_by]
        return sorted(js, key=lambda j: j.departure, reverse=True)[:n]  # type: ignore[arg-type,return-value]

    async def other_connections_text(self, t: Trip) -> str:
        try:
            alts = await self.alternatives(t)
        except TransitError as e:
            return f"Other connections unavailable ({e})."
        if not alts:
            return f"No other connections found for {t.title}."
        lines = [plan.journey_line(j, self.tz) for j in alts]
        return f"Other connections for {t.title}:\n" + "\n".join(f"• {x}" for x in lines)

    async def _with_car(self, text: str, event: Any) -> str:
        """`text` plus the car line for `event` when driving is on (silently unchanged on any error)."""
        if self.driving is None:
            return text
        try:
            line = await self.driving.event_line(event)
        except Exception as e:
            log.info("car line unavailable: %s", type(e).__name__)
            line = None
        return f"{text}\n{line}" if line else text

    # --- background ----------------------------------------------------------------------------

    async def _notify(self, text: str, trip: Trip | None = None) -> None:
        if self.send is None:
            return
        actions: dict[str, ActionCallback] | None = None
        if trip is not None:
            snapshot = Trip.from_json(trip.to_json())

            async def other() -> None:
                if self.send is not None:
                    await self.send(await self.other_connections_text(snapshot), None)

            actions = {OTHER: other}
        await self.send(text, actions)

    async def _update(self, t: Trip, now: datetime) -> list[str]:
        """Re-check delays; returns the notes sent (cancellation or a leave-by shift)."""
        old = f"{t.line} {plan.hm(t.dt('ride_departure'), self.tz)}" if t.line else ""
        j, cancelled = await self._fresh(t)
        if cancelled:
            if j is not None:
                t.apply(j)
                t.notified_leave_by = t.leave_by
            else:
                t.cancelled = True
            text = plan.cancel_text(old, t if j is not None else None, t.title, self.tz)
            await self._notify(text, t if j is not None else None)
            return [text]
        if j is None:  # API down / no route right now: keep the stored plan
            return []
        t.apply(j)
        leave = t.dt("leave_by")
        reminder_now = (
            not t.reminded and leave is not None and now >= leave - timedelta(minutes=self.cfg.lead_minutes)
        )
        if plan.shifted(t) and not reminder_now:  # a reminder in this tick carries the new time
            text = plan.shift_text(t, self.tz)
            t.notified_leave_by = t.leave_by
            await self._notify(text, t)
            return [text]
        return []

    async def tick(self, now: datetime | None = None) -> list[str]:
        """One pass over the candidate events; returns the texts sent."""
        now = now or self._now()
        try:
            events = await self.candidates(now)
        except Exception as e:  # calendar auth/network
            log.warning("transit: calendar unavailable: %s", type(e).__name__)
            return []
        trips = self._trips()
        sent: list[str] = []
        for e in events:
            k = self.key(e)
            try:
                sent += await self._tick_event(e, k, trips, now)
            except TransitError as err:
                log.warning("transit: %s", err)
            finally:
                self._save(trips)
        return sent

    async def _tick_event(self, e: Any, k: str, trips: dict[str, Any], now: datetime) -> list[str]:
        if k not in trips:
            if (f := self._failed.get(k)) and now - f < RETRY:
                return []
            t = await self.plan_event(e)
            if t is None:
                self._failed[k] = now
                return []
            trips[k] = t.to_json()
        t = Trip.from_json(trips[k])
        leave = t.dt("leave_by")
        if leave is None:
            return []
        sent: list[str] = []
        refreshed = False
        due = [cp for cp in plan.CHECKPOINTS if cp not in t.checks and now >= leave - timedelta(minutes=cp)]
        if due and now < leave:
            sent += await self._update(t, now)
            t.checks += due
            refreshed = True
            leave = t.dt("leave_by") or leave
        if not t.reminded and now >= leave - timedelta(minutes=self.cfg.lead_minutes):
            t.reminded = True
            if now <= leave + timedelta(minutes=5):  # bot was down past leave-by: skip quietly
                if not refreshed:
                    sent += await self._update(t, now)
                text = await self._with_car(plan.reminder_text(t, self.tz), e)
                t.notified_leave_by = t.leave_by
                await self._notify(text, t)
                sent.append(text)
        await self._live(t, now)
        trips[k] = t.to_json()
        return sent

    async def _live(self, t: Trip, now: datetime) -> None:
        """The live leave-by: updates from `LIVE_LEAD_MINUTES` before departure, only when something the
        user would notice changed; a final "done" at departure (not when the bot was down past it)."""
        leave = t.dt("leave_by")
        if self.live_send is None or leave is None or t.live_done or t.cancelled:
            return
        if now < leave - timedelta(minutes=LIVE_LEAD_MINUTES):
            return
        late = now >= leave
        data = plan.live_data(t, self.tz, "done" if late else "active", LIVE_LEAD_MINUTES)
        sig = plan.live_signature(data)
        if sig == t.live_sig:
            return
        if late and now > leave + timedelta(minutes=5) and not t.live_sig:
            t.live_done = True
            return
        try:
            await self.live_send(plan.live_text(t, self.tz), data)
        except Exception as e:
            log.warning("transit: live update failed: %s", type(e).__name__)
            return
        t.live_sig = sig
        t.live_done = late

    async def run(self, stop_event: asyncio.Event) -> None:
        while not stop_event.is_set():
            try:
                await self.tick()
            except Exception:
                log.exception("transit tick failed")
            try:
                await asyncio.wait_for(stop_event.wait(), self.cfg.check_interval_seconds)
            except TimeoutError:
                pass

    # --- briefing + tools ----------------------------------------------------------------------

    async def _trip_for(self, e: Any) -> Trip | None:
        """The stored plans are read again after the network wait and written back at once: the
        background tick (or a second lookup) may have saved in between, and its reminder flags and
        other plans must not be overwritten by the copy from before the wait."""
        k = self.key(e)
        stored = self._trips().get(k)
        if stored is not None:
            j, _ = await self._fresh(Trip.from_json(stored))
            trips = self._trips()
            t = Trip.from_json(trips.get(k, stored))
            if j is not None:
                t.apply(j)
        else:
            planned = await self.plan_event(e)
            if planned is None:
                return None
            trips = self._trips()
            t = Trip.from_json(trips[k]) if k in trips else planned  # planned meanwhile: keep that one
        trips[k] = t.to_json()
        self._save(trips)
        return t

    async def trip_for_event(self, event: Any) -> Trip | None:
        """Leave-by plan for one upcoming located event (app widgets); None when skipped or unavailable."""
        if not isinstance(event.start, datetime) or event.start <= self._now():
            return None
        if plan.skip_reason(event, self.cfg.home):
            return None
        try:
            return await self._trip_for(event)
        except Exception as e:
            log.warning("transit plan for widget unavailable: %s", type(e).__name__)
            return None

    async def briefing(self, now: datetime | None = None) -> str | None:
        """First located appointment today: leave-by time + current delay."""
        now = now or self._now()
        try:
            today = [e for e in await self.candidates(now) if e.start.date() == now.date()]
            for e in today:
                if t := await self._trip_for(e):
                    return await self._with_car(plan.briefing_text(t, self.tz), e)
        except Exception as e:
            log.warning("transit briefing unavailable: %s", type(e).__name__)
        return None

    async def leave_by(self, query: str = "") -> str:
        now = self._now()
        try:
            events = await self.candidates(now)
        except Exception as e:
            return f"Calendar unavailable ({type(e).__name__})."
        if query:
            q = query.lower()
            events = [e for e in events if q in e.title.lower() or q in (e.location or "").lower()]
        if not events:
            return "No upcoming appointment with a location today or tomorrow."
        for e in events:
            try:
                t = await self._trip_for(e)
            except TransitError as err:
                return f"Transit unavailable ({err})."
            if t is not None:
                start = t.dt("start")
                day = "today" if start and start.date() == now.date() else "tomorrow"
                return (
                    f"{t.title} ({day} {plan.hm(start, self.tz)}, {e.location}): "
                    f"leave by {plan.hm(t.dt('leave_by'), self.tz)} — {t.ride_text(self.tz)} "
                    f"(arrive by {plan.hm(t.dt('target'), self.tz)})"
                )
        return "No public-transport connection found for the upcoming located appointments."

    async def departures_text(self, stop: str = "", limit: int = 8) -> str:
        try:
            here = self.current_place() if not stop else None
            if here is not None:
                near = await self.client.nearby(here.lat, here.lon)  # type: ignore[arg-type]
                place = near[0] if near else await self.home_stop()
            else:
                place = await self.resolve(stop) if stop else await self.home_stop()
            if place is None or place.kind != "stop" or not place.id:
                if place is not None and place.lat is not None:
                    near = await self.client.nearby(place.lat, place.lon)  # type: ignore[arg-type]
                    place = near[0] if near else None
            if place is None or not place.id:
                return "Stop not found (set transit.home or name a stop)."
            deps = await self.client.departures(place.id, max(1, min(limit, 20)))
        except TransitError as e:
            return f"Transit unavailable ({e})."
        if not deps:
            return f"No departures from {place.name} in the next hour."
        out = [f"Departures from {place.name}:"]
        for d in deps:
            delay = plan.delay_text(d.delay_min)
            tail = " ❌ cancelled" if d.cancelled else (f" ({delay})" if delay else "")
            track = f" [{d.platform}]" if d.platform else ""
            out.append(f"• {plan.hm(d.when, self.tz)} {d.line} → {d.direction}{track}{tail}")
        return "\n".join(out)

    def _parse_when(self, s: str) -> datetime:
        s = s.strip()
        now = self._now()
        if len(s) <= 5 and ":" in s:
            h, m = s.split(":")
            dt = datetime.combine(now.date(), time(int(h), int(m)), self.tz)
            return dt if dt >= now - timedelta(minutes=5) else dt + timedelta(days=1)
        dt = datetime.fromisoformat(s)
        return dt if dt.tzinfo else dt.replace(tzinfo=self.tz)

    async def journey_text(self, to: str, arrive_by: str = "", depart_at: str = "") -> str:
        try:
            arrival = self._parse_when(arrive_by) if arrive_by else None
            departure = self._parse_when(depart_at) if depart_at and arrival is None else None
        except ValueError:
            return "Error: times must be HH:MM or ISO (YYYY-MM-DDTHH:MM)."
        try:
            home = await self.origin()
            saved = await self._saved(to)
            dest = saved[0] if saved else await self.resolve(to)
            if home is None:
                return "Home not set (transit.home in config.yaml)."
            if dest is None:
                return f"Could not find {to!r}."
            js = await self.client.journeys(
                home, dest, arrival=arrival, departure=departure or (None if arrival else self._now())
            )
        except TransitError as e:
            return f"Transit unavailable ({e})."
        if not js:
            return f"No connection found to {dest.name}."
        head = (
            f"{home.name} → {dest.name}"
            + (f" (saved place: {saved[1]})" if saved else "")
            + (f" (arrive by {plan.hm(arrival, self.tz)})" if arrival else "")
        )
        return head + ":\n" + "\n".join(f"• {plan.journey_line(j, self.tz)}" for j in js)
