"""Live car leave-by for the phone app: mirrors the transit loop (`transit.service._live`).

For located calendar events that transit does not already track, the leave time is computed from the
drive estimate (TomTom, or the keyless estimate marked "no live traffic"). From `LIVE_LEAD_MINUTES`
before departure one `Notice.live` is sent, then updated in place (same id) only when the leave time or
the traffic delay changes; a final "done" at departure."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, time, timedelta
from typing import Any

import httpx

from ..calendar_g.client import CalendarError
from ..core.notice import LIVE_LEAD_MINUTES
from .service import DrivingService, route_text

log = logging.getLogger(__name__)

LiveSend = Callable[[str, dict[str, Any]], Awaitable[None]]
"""(text, live payload): one in-place update (`core.notice.live_notice`)."""
WATCH_HOURS = 4
"""Events starting later than this are not routed yet (saves routing calls)."""


def live_signature(live: dict[str, Any]) -> str:
    return "|".join(str(live.get(k)) for k in ("state", "depart_at", "delay_min"))


class DrivingLive:
    def __init__(
        self,
        driving: DrivingService,
        calendar: Any,
        live_send: LiveSend,
        *,
        interval_seconds: int = 120,
        skip: Callable[[Any], bool] | None = None,
        handled_elsewhere: Callable[[Any], bool] | None = None,
    ) -> None:
        self.driving, self.calendar, self.live_send = driving, calendar, live_send
        self.interval = interval_seconds
        self.skip = skip or _default_skip
        self.elsewhere = handled_elsewhere or (lambda e: False)
        self._state: dict[str, tuple[str, bool]] = {}
        """event key -> (last signature, done)."""

    @staticmethod
    def key(event: Any) -> str:
        return f"{event.id}|{event.start.isoformat()}"

    async def tick(self, now: datetime | None = None) -> int:
        """One pass; returns the number of updates sent."""
        d = self.driving
        now = now or d._now()
        end = datetime.combine(now.date() + timedelta(days=2), time(0), d.tz)
        events = await self.calendar.events(now, end)
        sent = 0
        live_keys = set()
        for e in events:
            if not isinstance(e.start, datetime) or e.start <= now or self.skip(e) or self.elsewhere(e):
                continue
            if e.start - d.buffer - now > timedelta(hours=WATCH_HOURS):
                continue
            live_keys.add(self.key(e))
            try:
                sent += await self._event(e, now)
            except Exception as ex:  # one bad event never stops the loop
                log.info("driving live: %s", type(ex).__name__)
        self._state = {k: v for k, v in self._state.items() if k in live_keys or v[1]}
        return sent

    async def _event(self, e: Any, now: datetime) -> int:
        d, k = self.driving, self.key(e)
        sig, done = self._state.get(k, ("", False))
        if done:
            return 0
        origin = await d.origin()
        dest = await d.client.geocode(e.location.strip())
        if origin is None or dest is None:
            return 0
        arrive = e.start - d.buffer
        r = await d.client.route(origin[1], (dest.lat, dest.lon), d._arrive(arrive))
        leave = r.departure or (arrive - timedelta(seconds=r.travel_s))
        if now < leave - timedelta(minutes=LIVE_LEAD_MINUTES):
            return 0
        late = now >= leave
        if late and now > leave + timedelta(minutes=5) and not sig:
            self._state[k] = ("", True)  # was down past departure: skip quietly
            return 0
        state = "done" if late else "active"
        data = self.live_data(e, dest.name, (dest.lat, dest.lon), leave, arrive, r, state)
        new_sig = live_signature(data)
        if new_sig == sig:
            return 0
        text = f"Leave {leave.astimezone(d.tz):%H:%M} · 🚗 {route_text(r)}"
        try:
            await self.live_send(text, data)
        except Exception as ex:
            log.warning("driving: live update failed: %s", type(ex).__name__)
            return 0
        self._state[k] = (new_sig, late)
        return 1

    def live_data(
        self,
        e: Any,
        dest_name: str,
        dest: tuple[float, float],
        leave: datetime,
        arrive: datetime,
        r: Any,
        state: str,
    ) -> dict[str, Any]:
        tz = self.driving.tz
        return {
            "id": f"leave:car:{e.id}",
            "state": state,
            "mode": "car",
            "title": str(e.title),
            "depart_at": leave.astimezone(tz).replace(second=0, microsecond=0).isoformat(),
            "starts_at": (leave - timedelta(minutes=LIVE_LEAD_MINUTES)).astimezone(tz).isoformat(),
            "ride_at": "",
            "line": "",
            "from": "",
            "delay_min": round(r.delay_s / 60) if r.live_traffic else None,
            "arrive_at": arrive.astimezone(tz).isoformat(),
            "dest": {"name": dest_name, "lat": dest[0], "lon": dest[1]},
            "live_traffic": bool(r.live_traffic),
        }

    async def run(self, stop_event: asyncio.Event) -> None:
        while not stop_event.is_set():
            try:
                await self.tick()
            except httpx.HTTPError as e:  # transient network trouble: no traceback
                log.warning("driving live tick: network error (%s)", type(e).__name__)
            except CalendarError as e:
                log.warning("driving live tick skipped: %s", e)
            except Exception:
                log.exception("driving live tick failed")
            try:
                await asyncio.wait_for(stop_event.wait(), self.interval)
            except TimeoutError:
                pass


def _default_skip(event: Any) -> bool:
    from ..transit.plan import skip_reason

    return skip_reason(event) is not None
