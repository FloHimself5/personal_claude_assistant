"""Daily commute suggestion: car (TomTom, live traffic) and public transport (EFA) home -> work.

Reuses DrivingService (origin, geocoding, route) and TransitService (origin, address lookup, journeys);
either may be missing or fail, the other mode is still shown."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, tzinfo
from typing import Any
from zoneinfo import ZoneInfo

from ..config import CommuteConfig
from ..transit import plan

log = logging.getLogger(__name__)

DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def day_matches(spec: str, d: datetime) -> bool:
    spec = spec.strip().lower()
    if spec == "daily":
        return True
    if spec == "weekdays":
        return d.weekday() < 5
    return DAYS[d.weekday()] in {x.strip()[:3] for x in spec.split(",")}


class CommuteService:
    def __init__(
        self, cfg: CommuteConfig, driving: Any | None, transit: Any | None, tz: str | tzinfo | None = None
    ) -> None:
        self.cfg, self.driving, self.transit = cfg, driving, transit
        self.tz = ZoneInfo(tz) if isinstance(tz, str) and tz else (tz or None)

    def _now(self) -> datetime:
        return datetime.now(self.tz)

    # --- modes ---------------------------------------------------------------------------------

    async def car_line(self) -> tuple[str, int] | None:
        """('🚗 Car: 34 min (+6 traffic) → leave 07:50', minutes) or None."""
        if self.driving is None:
            return None
        try:
            _, res = await self.driving.drive_time(self.cfg.destination, "", self.cfg.arrive_by or "")
        except Exception as e:
            log.info("commute car unavailable: %s", type(e).__name__)
            return None
        if res is None:
            return None
        from ..driving.service import duration_text

        r = res.route
        mins = round(r.travel_s / 60)
        delay = round(r.delay_s / 60)
        traffic = f" (+{delay} traffic)" if delay else ""
        leave = f" → leave {res.leave_by}" if res.leave_by else ""
        return f"🚗 Car: {duration_text(r.travel_s)}{traffic}, {r.length_m / 1000:.0f} km{leave}", mins

    async def transit_lines(self, n: int = 3) -> list[tuple[str, int, bool]]:
        """[('🚆 Train: 07:42 → 08:31 (S6, 1 change)', minutes, delayed)] for the next connections."""
        t = self.transit
        if t is None:
            return []
        try:
            origin = await t.origin()
            dest = await t.resolve(self.cfg.destination)
            if origin is None or dest is None:
                return []
            now = t._now()
            arrival = self._arrive_dt(now)
            js = await t.client.journeys(
                origin, dest, arrival=arrival, departure=None if arrival else now, results=n
            )
        except Exception as e:
            log.info("commute transit unavailable: %s", type(e).__name__)
            return []
        out = []
        for j in js:
            if j.cancelled or j.departure is None or j.arrival is None:
                continue
            rides = j.rides
            lines = ", ".join(dict.fromkeys(r.line for r in rides[:1] if r.line)) or "walk"
            ch = max(0, len(rides) - 1)
            extra = f", {ch} change{'s' if ch != 1 else ''}" if ch else ""
            first = j.first_ride
            delay = first.delay_min if first and first.delay_min else 0
            d = f", +{delay} min delay" if delay > 0 else ""
            span = f"{plan.hm(j.departure, self.tz)} → {plan.hm(j.arrival, self.tz)}"
            line = f"🚆 Train: {span} ({lines}{extra}{d})"
            mins = round((j.arrival - j.departure).total_seconds() / 60)
            out.append((line, mins, delay > 0))
        return out

    def _arrive_dt(self, now: datetime) -> datetime | None:
        if not self.cfg.arrive_by:
            return None
        h, m = self.cfg.arrive_by.split(":")
        dt = now.replace(hour=int(h), minute=int(m), second=0, microsecond=0)
        return dt if dt > now else dt + timedelta(days=1)

    # --- output --------------------------------------------------------------------------------

    async def lines(self) -> list[str]:
        """Car line, up to 3 train lines, one recommendation; [] when nothing could be routed."""
        modes = self.cfg.modes
        car = await self.car_line() if "car" in modes else None
        trains = await self.transit_lines() if "transit" in modes else []
        out = ([car[0]] if car else []) + [t[0] for t in trains]
        if car and trains:
            best = trains[0]
            if best[1] + 5 < car[1] and not best[2]:
                out.append(f"Recommendation: take the train ({best[1]} vs {car[1]} min by car).")
            elif car[1] + 5 < best[1]:
                out.append(f"Recommendation: drive ({car[1]} vs {best[1]} min by train).")
            else:
                out.append("Recommendation: similar travel time; the train is the more relaxed option.")
        return [f"{self.cfg.label}:"] + out if out else []

    async def briefing(self, now: datetime | None = None) -> list[str] | None:
        """Lines for the morning briefing on the configured days, else None."""
        now = now or self._now()
        if not day_matches(self.cfg.days, now):
            return None
        try:
            return await self.lines() or None
        except Exception as e:
            log.warning("commute briefing unavailable: %s", type(e).__name__)
            return None

    async def now_text(self) -> str:
        return "\n".join(await self.lines()) or "No route found (check driving / transit setup)."
