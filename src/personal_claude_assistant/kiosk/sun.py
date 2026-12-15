"""Sunrise and sunset (NOAA solar equations, pure Python, accurate to about a minute)."""

from __future__ import annotations

import math
from datetime import UTC, date, datetime, timedelta, tzinfo


def _event(lat: float, lon: float, day: date, rising: bool) -> float | None:
    """UTC minutes after 00:00 UTC of `day` for the sun crossing -0.833 degrees, None for polar day/night."""
    jd = day.toordinal() + 1721424.5  # Julian day at 00:00 UTC
    minutes = 720 - 4 * lon  # first guess: solar noon
    for _ in range(3):  # refine with the sun's position at the event itself
        t = (jd + minutes / 1440 - 2451545.0) / 36525.0
        l0 = math.radians((280.46646 + t * (36000.76983 + t * 0.0003032)) % 360)
        m = math.radians(357.52911 + t * (35999.05029 - 0.0001537 * t))
        ecc = 0.016708634 - t * (0.000042037 + 0.0000001267 * t)
        c = (
            math.sin(m) * (1.914602 - t * (0.004817 + 0.000014 * t))
            + math.sin(2 * m) * (0.019993 - 0.000101 * t)
            + math.sin(3 * m) * 0.000289
        )
        lam = math.radians(
            math.degrees(l0) + c - 0.00569 - 0.00478 * math.sin(math.radians(125.04 - 1934.136 * t))
        )
        eps0 = 23 + (26 + (21.448 - t * (46.815 + t * (0.00059 - t * 0.001813))) / 60) / 60
        eps = math.radians(eps0 + 0.00256 * math.cos(math.radians(125.04 - 1934.136 * t)))
        decl = math.asin(math.sin(eps) * math.sin(lam))
        y = math.tan(eps / 2) ** 2
        eqt = 4 * math.degrees(
            y * math.sin(2 * l0)
            - 2 * ecc * math.sin(m)
            + 4 * ecc * y * math.sin(m) * math.cos(2 * l0)
            - 0.5 * y * y * math.sin(4 * l0)
            - 1.25 * ecc * ecc * math.sin(2 * m)
        )
        phi = math.radians(lat)
        cos_ha = math.cos(math.radians(90.833)) / (math.cos(phi) * math.cos(decl)) - math.tan(phi) * math.tan(
            decl
        )
        if cos_ha < -1 or cos_ha > 1:
            return None
        ha = math.degrees(math.acos(cos_ha))
        minutes = 720 - 4 * (lon + (ha if rising else -ha)) - eqt
    return minutes


def sun_times(lat: float, lon: float, day: date, tz: tzinfo) -> tuple[datetime | None, datetime | None]:
    """(sunrise, sunset) of the local calendar `day` as aware datetimes in `tz`; None for polar day/night."""
    out: list[datetime | None] = []
    for rising in (True, False):
        # the UTC day of the event may differ from the local day: try the neighbours and keep the local match
        found = None
        for shift in (-1, 0, 1):
            d = day + timedelta(days=shift)
            mins = _event(lat, lon, d, rising)
            if mins is None:
                continue
            base = datetime(d.year, d.month, d.day, tzinfo=UTC)
            at = (base + timedelta(minutes=mins)).astimezone(tz)
            if at.date() == day:
                found = at
                break
        out.append(found)
    return out[0], out[1]
