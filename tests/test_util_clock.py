from datetime import datetime
from zoneinfo import ZoneInfo

from personal_claude_assistant.util.clock import seconds_until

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
