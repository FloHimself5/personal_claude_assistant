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


def recommendation(car_min: int, train_min: int, train_delayed: bool) -> str:
    if train_min + 5 < car_min and not train_delayed:
        return f"Recommendation: take the train ({train_min} vs {car_min} min by car)."
    if car_min + 5 < train_min:
        return f"Recommendation: drive ({car_min} vs {train_min} min by train)."
    return "Recommendation: similar travel time; the train is the more relaxed option."


class CommuteService:
    def __init__(
        self, cfg: CommuteConfig, driving: Any | None, transit: Any | None, tz: str | tzinfo | None = None
    ) -> None:
        self.cfg, self.driving, self.transit = cfg, driving, transit
        self.tz = ZoneInfo(tz) if isinstance(tz, str) and tz else (tz or None)

    def _now(self) -> datetime:
        return datetime.now(self.tz)

    # --- modes ---------------------------------------------------------------------------------

    async def _route(self) -> Any | None:
        """The driving result (route + leave-by) or None."""
        if self.driving is None:
            return None
        try:
            _, res = await self.driving.drive_time(self.cfg.destination, "", self.cfg.arrive_by or "")
        except Exception as e:
            log.info("commute car unavailable: %s", type(e).__name__)
            return None
        return res

    async def car_line(self) -> tuple[str, int] | None:
        """('🚗 Car: 34 min (+6 traffic) → leave 07:50', minutes) or None."""
        res = await self._route()
        if res is None:
            return None
        from ..driving.service import duration_text

        r = res.route
        mins = round(r.travel_s / 60)
        delay = round(r.delay_s / 60)
        traffic = f" (+{delay} traffic)" if delay else ""
        leave = f" → leave {res.leave_by}" if res.leave_by else ""
        return f"🚗 Car: {duration_text(r.travel_s)}{traffic}, {r.length_m / 1000:.0f} km{leave}", mins

    async def _journeys(self, n: int) -> list[Any]:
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
        return list(js)

    async def transit_lines(self, n: int = 3) -> list[tuple[str, int, bool]]:
        """[('🚆 Train: 07:42 → 08:31 (S6, 1 change)', minutes, delayed)] for the next connections."""
        out = []
        for j in await self._journeys(n):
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
            out.append(recommendation(car[1], trains[0][1], trains[0][2]))
        return [f"{self.cfg.label}:"] + out if out else []

    def until(self) -> str:
        """The commute window ends at the arrive-by time, else 10:00."""
        return self.cfg.arrive_by or "10:00"

    def active(self, now: datetime | None = None) -> bool:
        """Configured day and before [until]: the app's commute widget is worth showing."""
        now = now or self._now()
        return day_matches(self.cfg.days, now) and now.strftime("%H:%M") < self.until()

    async def snapshot(self) -> dict[str, Any]:
        """Structured data for ``GET /api/v1/commute``: car {minutes, traffic_min, km, leave_by}, trains
        [{dep, arr, line, changes, delay_min, minutes}], recommendation. No routing outside the window."""
        out: dict[str, Any] = {
            "label": self.cfg.label,
            "active": self.active(),
            "until": self.until(),
            "car": None,
            "trains": [],
            "recommendation": None,
        }
        if not out["active"]:
            return out
        modes = self.cfg.modes
        res = await self._route() if "car" in modes else None
        if res is not None:
            r = res.route
            out["car"] = {
                "minutes": round(r.travel_s / 60),
                "traffic_min": round(r.delay_s / 60),
                "km": round(r.length_m / 1000),
                "leave_by": res.leave_by or None,
            }
        for j in await self._journeys(3) if "transit" in modes else []:
            if j.cancelled or j.departure is None or j.arrival is None:
                continue
            first = j.first_ride
            ch = max(0, len(j.rides) - 1)
            out["trains"].append(
                {
                    "dep": plan.hm(j.departure, self.tz),
                    "arr": plan.hm(j.arrival, self.tz),
                    "line": next((r.line for r in j.rides[:1] if r.line), "") or "walk",
                    "changes": ch,
                    "delay_min": (first.delay_min if first and first.delay_min else 0),
                    "minutes": round((j.arrival - j.departure).total_seconds() / 60),
                }
            )
        if out["car"] and out["trains"]:
            t0 = out["trains"][0]
            out["recommendation"] = recommendation(out["car"]["minutes"], t0["minutes"], t0["delay_min"] > 0)
        return out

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
