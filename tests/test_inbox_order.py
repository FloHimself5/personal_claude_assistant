"""Inbox ordering (app_api/inbox.py): sources give `created` as a number, a numeric string or an ISO time."""

from personal_claude_assistant.app_api.inbox import created_ts, order


def test_created_ts_accepts_the_formats_sources_use():
    assert created_ts(1_700_000_000) == 1_700_000_000.0
    assert created_ts("1700000000.5") == 1_700_000_000.5
    assert created_ts("2023-11-14T22:13:20+00:00") == 1_700_000_000.0
    assert created_ts("2023-11-14T22:13:20Z") == 1_700_000_000.0
    assert created_ts(None) is None and created_ts("") is None
    assert created_ts("not a time") is None and created_ts(True) is None


def test_order_mixes_text_and_number_times_without_crashing():
    items = [
        {"id": "a", "urgency": "normal", "created": "2023-11-14T22:13:20+00:00"},  # text, oldest
        {"id": "b", "urgency": "normal", "created": 1_700_000_100.0},  # number, newer
        {"id": "c", "urgency": "normal", "created": None},  # no time: last in its urgency
        {"id": "d", "urgency": "high", "created": "garbage"},  # unusable time, but high urgency first
    ]
    assert [i["id"] for i in order(items)] == ["d", "a", "b", "c"]
