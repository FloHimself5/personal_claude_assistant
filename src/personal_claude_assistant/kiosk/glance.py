"""Read-only data for the kiosk's glance: server time, home weather, next departures. Nothing else.

Every source is optional (`None` = not configured or failing) and the output is built from an explicit
key list, so a richer source can never leak extra fields (calendar, jobs, mail, money, health and the
commute card are not reachable from here at all)."""

from __future__ import annotations

import logging
import time
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

log = logging.getLogger(__name__)

WEATHER_TTL = 1800.0
DEPARTURES_TTL = 45.0
MAX_DEPARTURES = 12  # the kiosk filters lines client-side: keep enough after a filter
HOURLY_HOURS = 8

WeatherFn = Callable[[], Awaitable[dict[str, Any] | None]]
HomeFn = Callable[[], tuple[float, float] | None]
"""`() -> (lat, lon) | None`, read on every call so "Set home here" applies live."""
DeparturesFn = Callable[[], Awaitable[tuple[str, list[Any]] | None]]
"""`async () -> (stop name, [transit.client.Departure]) | None`."""
HourlyFn = Callable[[], Awaitable[list[dict[str, Any]] | None]]
"""`async () -> [{h, temp, rain, wind}] | None` (today's hours, the briefing's `hourly` collector)."""

_SUMMARY = {"de": "{sky}, {lo} bis {hi} °C, Regen {rain} %", "en": "{sky}, {lo} to {hi} °C, rain {rain}%"}


def _num(v: Any) -> int | float | None:
    return v if isinstance(v, int | float) and not isinstance(v, bool) else None


def _r(v: int | float | None) -> str:
    return str(round(v)) if v is not None else "?"


def weather_view(raw: dict[str, Any] | None, lang: str) -> dict[str, Any] | None:
    if not raw:
        return None
    lo, hi, rain = _num(raw.get("min")), _num(raw.get("max")), _num(raw.get("rain_pct"))
    sky = str(raw.get("sky") or "")[:40]
    if lo is None and hi is None and not sky:
        return None
    summary = _SUMMARY.get(lang, _SUMMARY["en"]).format(sky=sky or "-", lo=_r(lo), hi=_r(hi), rain=_r(rain))
    return {"min": lo, "max": hi, "rain_pct": rain, "sky": sky, "summary": summary}


def hourly_view(raw: list[dict[str, Any]] | None, now: datetime) -> list[dict[str, Any]] | None:
    """The next HOURLY_HOURS hours from the current hour on: `[{time, temp, rain_pct}]` (whitelisted)."""
    if not raw:
        return None
    out = []
    for x in raw:
        h, temp = (
            _num(x.get("h")) if isinstance(x, dict) else None,
            _num(x.get("temp")) if isinstance(x, dict) else None,
        )
        if h is None or temp is None or not 0 <= h < 24 or h < now.hour:
            continue
        rain = _num(x.get("rain"))
        out.append(
            {
                "time": f"{int(h):02d}:00",
                "temp": round(temp),
                "rain_pct": round(rain) if rain is not None else None,
            }
        )
    return out[:HOURLY_HOURS] or None


def departures_view(raw: tuple[str, list[Any]] | None, tz: Any) -> dict[str, Any] | None:
    if not raw:
        return None
    stop, deps = raw
    items = []
    for d in list(deps)[:MAX_DEPARTURES]:
        when = getattr(d, "when", None)
        items.append(
            {
                "time": when.astimezone(tz).strftime("%H:%M") if when else "",
                "line": str(getattr(d, "line", ""))[:12],
                "direction": str(getattr(d, "direction", ""))[:40],
                "delay_min": _num(getattr(d, "delay_min", None)),
                "cancelled": bool(getattr(d, "cancelled", False)),
            }
        )
    return {"stop": str(stop)[:60], "items": items}


def sun_view(home: tuple[float, float] | None, now: datetime) -> dict[str, Any] | None:
    """Today's sunrise/sunset at the home location and whether the sun is up now; None without a location."""
    if home is None:
        return None
    from .sun import sun_times

    rise, sset = sun_times(home[0], home[1], now.date(), now.tzinfo)
    if rise is None or sset is None:  # polar day or night
        return None
    return {"sunrise": rise.strftime("%H:%M"), "sunset": sset.strftime("%H:%M"), "is_day": rise <= now < sset}


class KioskGlance:
    """Builds the glance with small caches (weather 30 min, departures 45 s)."""

    def __init__(
        self,
        tz: str | None = None,
        weather: WeatherFn | None = None,
        departures: DeparturesFn | None = None,
        hourly: HourlyFn | None = None,
        clock: Callable[[], float] = time.monotonic,
        home: HomeFn | None = None,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self.home, self._now = home, now
        self.tz = ZoneInfo(tz) if tz else None
        self.weather, self.departures, self.hourly, self._clock = weather, departures, hourly, clock
        self._cache: dict[str, tuple[float, Any]] = {}

    async def _cached(self, key: str, ttl: float, fn: Callable[[], Awaitable[Any]] | None) -> Any:
        if fn is None:
            return None
        hit = self._cache.get(key)
        if hit is not None and self._clock() - hit[0] < ttl:
            return hit[1]
        try:
            value = await fn()
        except Exception as e:  # a failing source is just missing, not an error page
            log.warning("kiosk glance: %s unavailable: %s", key, type(e).__name__)
            value = None
        self._cache[key] = (self._clock(), value)
        return value

    async def __call__(self, lang: str = "en") -> dict[str, Any]:
        now = (self._now() if self._now else datetime.now(self.tz)).astimezone(self.tz)
        weather = await self._cached("weather", WEATHER_TTL, self.weather)
        deps = await self._cached("departures", DEPARTURES_TTL, self.departures)
        hourly = await self._cached("hourly", WEATHER_TTL, self.hourly)
        return {
            "time": now.isoformat(timespec="seconds"),
            "timezone": str(self.tz) if self.tz else (now.tzname() or ""),
            "lang": lang,
            "weather": weather_view(weather, lang),
            "hourly": hourly_view(hourly, now),
            "departures": departures_view(deps, now.tzinfo),
            "sun": sun_view(self.home() if self.home else None, now),
        }


async def build_glance(lang: str = "en") -> dict[str, Any]:
    """No sources wired (tests, minimal setups): time only."""
    return await KioskGlance()(lang)
