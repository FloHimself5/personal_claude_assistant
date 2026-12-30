"""Time zones for the demo: pictures should look like a morning whenever they are taken.

Changing a clock needs root (on the Mac and on the emulator); a time zone does not. ``zone_for_hour`` names
the whole-hour zone in which it is the wanted hour right now; server, browser and emulator use it."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

NEW_MOON = datetime(2000, 1, 6, 18, 14, tzinfo=UTC)
MONTH = timedelta(days=29.530588)


def zone_for_hour(now_utc: datetime, hour: int) -> tuple[str, int]:
    """(IANA name, hours east of UTC) of a zone where the local hour is ``hour`` at ``now_utc``."""
    offset = (hour - now_utc.hour) % 24
    if offset > 12:  # zones go from UTC-12 to UTC+14
        offset -= 24
    if offset == 0:
        return "Etc/GMT", 0
    return f"Etc/GMT{'-' if offset > 0 else '+'}{abs(offset)}", offset  # POSIX sign: Etc/GMT+5 = UTC-5


def dark_night(now_utc: datetime) -> datetime:
    """The same time of day around the next new moon: no bright disc behind the kiosk's clock."""
    left = MONTH - (now_utc - NEW_MOON) % MONTH
    return now_utc + timedelta(days=round(left / timedelta(days=1)))
