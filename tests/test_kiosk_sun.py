"""Sunrise/sunset maths and the glance `sun` key (public city coordinates only)."""

from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

from personal_claude_assistant.kiosk.glance import KioskGlance
from personal_claude_assistant.kiosk.sun import sun_times

BERLIN = (52.52, 13.405)
TZ = ZoneInfo("Europe/Berlin")


def _mins(dt: datetime) -> int:
    return dt.hour * 60 + dt.minute


def _close(dt: datetime, hh: int, mm: int, tol: int = 6) -> bool:
    return abs(_mins(dt) - (hh * 60 + mm)) <= tol


def test_berlin_summer_and_winter():
    rise, sset = sun_times(*BERLIN, date(2024, 6, 21), TZ)
    assert _close(rise, 4, 43) and _close(sset, 21, 33)
    rise, sset = sun_times(*BERLIN, date(2024, 12, 21), TZ)
    assert _close(rise, 8, 15) and _close(sset, 15, 54)


def test_polar_day_and_night_are_none():
    assert sun_times(69.65, 18.96, date(2024, 6, 21), ZoneInfo("Europe/Oslo")) == (None, None)
    assert sun_times(69.65, 18.96, date(2024, 12, 21), ZoneInfo("Europe/Oslo")) == (None, None)


def test_equator_is_about_twelve_hours():
    rise, sset = sun_times(0.0, 0.0, date(2024, 3, 20), UTC)
    assert _close(rise, 6, 0, 10) and _close(sset, 18, 6, 10)


def test_timezone_offset_and_dst_day():
    ny = ZoneInfo("America/New_York")
    rise, sset = sun_times(40.71, -74.0, date(2024, 3, 10), ny)  # DST starts that day
    assert rise.utcoffset().total_seconds() == -4 * 3600 and _close(rise, 7, 15)
    assert _close(sset, 18, 58)
    utc_rise, _ = sun_times(*BERLIN, date(2024, 12, 21), UTC)
    assert _close(utc_rise, 7, 15)


async def test_is_day_with_injected_clock_and_no_home():
    def at(h, m):
        return lambda: datetime(2024, 6, 21, h, m, tzinfo=TZ)

    for h, m, expect in [(3, 0, False), (12, 0, True), (22, 0, False)]:
        g = KioskGlance("Europe/Berlin", home=lambda: BERLIN, now=at(h, m))
        sun = (await g("en"))["sun"]
        assert sun["is_day"] is expect
        assert sun["sunrise"] in ("04:42", "04:43", "04:44")
        assert (sun["lat"], sun["lon"]) == (round(BERLIN[0], 2), round(BERLIN[1], 2))
    assert (await KioskGlance("Europe/Berlin", now=at(12, 0))("en"))["sun"] is None
    assert (await KioskGlance("Europe/Berlin", home=lambda: None)("en"))["sun"] is None
