"""Small time helpers shared by the nightly loops."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from datetime import datetime, timedelta

CHUNK = 300.0
"""Longest single wait of `stopped_within` (seconds)."""


def seconds_until(hhmm: str, now: datetime) -> float:
    """Real seconds from `now` to the next ``HH:MM`` on its clock (today, else tomorrow). Counted in real
    time, so a night with a clock change neither wakes the loop an hour early nor an hour late."""
    hh, mm = (int(x) for x in hhmm.split(":"))
    nxt = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if nxt <= now:
        nxt += timedelta(days=1)
    return nxt.timestamp() - now.timestamp()


def missed(hhmm: str, now: datetime, last: datetime | None) -> bool:
    """Whether the latest ``HH:MM`` up to `now` has passed without a run (`last` = the latest one, None =
    never ran): the machine was off, or the time has just come."""
    hh, mm = (int(x) for x in hhmm.split(":"))
    slot = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if slot > now:
        slot -= timedelta(days=1)
    return last is None or last < slot


async def stopped_within(
    stop: asyncio.Event, seconds: float, *, wall: Callable[[], float] = time.time, chunk: float = CHUNK
) -> bool:
    """Wait `seconds` by the wall clock; True as soon as `stop` is set. The event loop's own clock stands
    still while the machine sleeps, so one long wait would end as many hours late as it slept: a nightly
    job then moves into the day and in the end skips days. Here it runs minutes after waking up."""
    end = wall() + seconds
    while (left := end - wall()) > 0:
        try:
            await asyncio.wait_for(stop.wait(), min(left, chunk))
            return True
        except TimeoutError:
            pass
    return stop.is_set()
