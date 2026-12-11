"""Small time helpers shared by the nightly loops."""

from __future__ import annotations

from datetime import datetime, timedelta


def seconds_until(hhmm: str, now: datetime) -> float:
    """Real seconds from `now` to the next ``HH:MM`` on its clock (today, else tomorrow). Counted in real
    time, so a night with a clock change neither wakes the loop an hour early nor an hour late."""
    hh, mm = (int(x) for x in hhmm.split(":"))
    nxt = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if nxt <= now:
        nxt += timedelta(days=1)
    return nxt.timestamp() - now.timestamp()
