"""Small time helpers shared by the nightly loops."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from datetime import datetime, timedelta

CHUNK = 300.0
"""Longest single wait of `stopped_within` (seconds)."""


MAX_LATE = timedelta(days=30)
"""How old something from the phone's offline queue may be for its own time to count."""


def written_at(at: object, now: datetime) -> datetime:
    """When the phone's user wrote something (`at` = epoch seconds from the app), so that "tomorrow" is right
    after hours offline; `now` when it is missing, in the future or older than `MAX_LATE`."""
    if isinstance(at, bool) or not isinstance(at, (int, float)):
        return now
    try:
        then = datetime.fromtimestamp(at, now.tzinfo)
    except (ValueError, OverflowError, OSError):
        return now
    return then if now - MAX_LATE <= then <= now else now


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
