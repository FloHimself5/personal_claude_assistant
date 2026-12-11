"""Sunset from coordinates, computed locally (NOAA solar position formulas, no network). Accurate to a minute
or two outside polar regions, which is plenty for "after dark"."""

from __future__ import annotations

import math
from datetime import UTC, date, datetime, timedelta, tzinfo

ZENITH = 90.833
"""Sun centre 90.833 deg from the zenith = upper limb on the horizon incl. refraction."""


def _sunset_utc(day: date, lat: float, lon: float) -> datetime | None:
    n = day.timetuple().tm_yday
    lng_hour = lon / 15
    t = n + (18 - lng_hour) / 24
    m = 0.9856 * t - 3.289
    lam = (m + 1.916 * math.sin(math.radians(m)) + 0.020 * math.sin(math.radians(2 * m)) + 282.634) % 360
    ra = math.degrees(math.atan(0.91764 * math.tan(math.radians(lam)))) % 360
    ra += math.floor(lam / 90) * 90 - math.floor(ra / 90) * 90
    ra /= 15
    sin_dec = 0.39782 * math.sin(math.radians(lam))
    cos_dec = math.cos(math.asin(sin_dec))
    cos_h = (math.cos(math.radians(ZENITH)) - sin_dec * math.sin(math.radians(lat))) / (
        cos_dec * math.cos(math.radians(lat))
    )
    if not -1 <= cos_h <= 1:
        return None  # polar day / night
    h = math.degrees(math.acos(cos_h)) / 15
    ut = (h + ra - 0.06571 * t - 6.622 - lng_hour) % 24
    return datetime(day.year, day.month, day.day, tzinfo=UTC) + timedelta(hours=ut)


def sunset(day: date, lat: float, lon: float, tz: tzinfo) -> datetime | None:
    """Sunset on `day` (local calendar date) in `tz`; None when the sun does not set."""
    ev = _sunset_utc(day, lat, lon)
    if ev is None:
        return None
    local = ev.astimezone(tz)
    if local.date() != day:  # the UT day can land one off for far-east/west longitudes
        local = (ev + timedelta(days=(day - local.date()).days)).astimezone(tz)
    return local


def is_dark_window(now: datetime, lat: float, lon: float, end_hour: int = 1) -> bool:
    """True from sunset until `end_hour` (local, after midnight) the same night. `now` must be tz-aware."""
    if now.hour < end_hour:
        return True
    ss = sunset(now.date(), lat, lon, now.tzinfo or UTC)
    return ss is not None and now >= ss
