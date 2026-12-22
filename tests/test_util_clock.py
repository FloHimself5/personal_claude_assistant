import asyncio
from datetime import datetime
from zoneinfo import ZoneInfo

from personal_claude_assistant.util.clock import seconds_until, stopped_within

BERLIN = ZoneInfo("Europe/Berlin")


def test_seconds_until_today_and_tomorrow():
    now = datetime(2026, 6, 10, 3, 0, tzinfo=BERLIN)
    assert seconds_until("03:30", now) == 1800
    assert seconds_until("03:00", now) == 24 * 3600  # exactly now: the next day
    assert seconds_until("02:15", now) == 23 * 3600 + 15 * 60
    assert seconds_until("04:00", datetime(2026, 6, 10, 3, 0)) == 3600  # a clock without a zone


def test_seconds_until_counts_real_time_across_a_clock_change():
    # autumn: 03:00 happens twice, the night is an hour longer
    assert seconds_until("03:30", datetime(2026, 10, 25, 0, 0, tzinfo=BERLIN)) == 4.5 * 3600
    # spring: 02:00-03:00 is skipped, the night is an hour shorter
    assert seconds_until("03:30", datetime(2026, 3, 29, 0, 0, tzinfo=BERLIN)) == 2.5 * 3600
    # after the autumn run at 03:30 the next one is a day away, not an hour
    assert seconds_until("03:30", datetime(2026, 10, 25, 3, 30, 5, tzinfo=BERLIN)) == 24 * 3600 - 5


async def test_a_long_wait_ends_on_time_although_the_machine_slept():
    """The wall clock jumps by 8 hours (closed lid) while the loop's clock only counts one short wait."""
    now = [0.0]

    def wall():
        now[0] += 1.0 if now[0] < 5 else 8 * 3600
        return now[0]

    started = asyncio.get_running_loop().time()
    assert await stopped_within(asyncio.Event(), 4 * 3600, wall=wall, chunk=0.01) is False
    assert asyncio.get_running_loop().time() - started < 2


async def test_a_long_wait_ends_at_once_on_stop():
    stop = asyncio.Event()
    task = asyncio.create_task(stopped_within(stop, 3600))
    await asyncio.sleep(0)
    stop.set()
    assert await asyncio.wait_for(task, 1) is True
