"""Device actions: timer/alarm payloads, the action card, the tools posting it, the wake-alarm suggestion."""

from datetime import date, datetime

import pytest
from fakes import FakeChannel

from personal_claude_assistant.core.device_actions import action_card, parse_days, set_alarm, set_timer
from personal_claude_assistant.device_actions.tools import create_device_server, device_tools, suggest_alarm

NOW = datetime(2026, 12, 11, 18, 32)


def test_timer_payload():
    a = set_timer(10, "pasta", NOW)
    assert a == {
        "type": "set_timer",
        "seconds": 600,
        "label": "pasta",
        "ends_at": "18:42",
        "summary": "⏱ 10 min · pasta · ends 18:42",
    }
    assert set_timer(1.5, "", NOW)["seconds"] == 90
    for bad in (0, -1, 2000, True, "x"):
        with pytest.raises(ValueError):
            set_timer(bad, "", NOW)


def test_alarm_payload_and_days():
    a = set_alarm("07:05", "gym", "weekdays")
    assert (a["hour"], a["minute"], a["days"]) == (7, 5, ["mon", "tue", "wed", "thu", "fri"])
    assert a["summary"].startswith("⏰ 07:05 mon,tue,wed,thu,fri")
    assert set_alarm("6:45")["days"] == [] and set_alarm("6:45")["summary"] == "⏰ 06:45"
    assert parse_days("Mon, thu") == ["mon", "thu"] and len(parse_days("daily")) == 7
    for bad in ("25:00", "7", "07:60", ""):
        with pytest.raises(ValueError):
            set_alarm(bad)
    with pytest.raises(ValueError):
        parse_days("someday")


def test_action_card_shape():
    text, card = action_card([set_timer(5, "tea", NOW)])
    assert card.kind == "action" and card.data["auto"] is True and card.data["actions"][0]["seconds"] == 300
    assert text == card.title
    _, ask = action_card([set_alarm("07:30")], auto=False, confirm_label="Set 07:30")
    assert ask.data["auto"] is False and ask.data["confirm_label"] == "Set 07:30"


async def test_suggest_alarm_from_calendar():
    async def first(day: date):
        return datetime(day.year, day.month, day.day, 9, 0) if day == date(2026, 12, 12) else None

    res = await suggest_alarm(first, 90, NOW)
    assert (res["hour"], res["minute"]) == (7, 30) and "09:00" in res["label"]
    assert "No timed" in await suggest_alarm(first, 90, datetime(2026, 12, 12, 18, 0))
    assert "not connected" in await suggest_alarm(None, 90, NOW)


async def test_tools_post_the_card():
    ch = FakeChannel("app")

    async def first(day):
        return datetime(day.year, day.month, day.day, 8, 0)

    server, names = create_device_server(ch, "42", first, lambda: NOW)
    assert len(names) == 3 and server is not None
    tools = {t.name: t for t in device_tools(ch, "42", first, lambda: NOW)}
    r = await tools["set_timer"].handler({"minutes": 10, "label": "pasta"})
    assert "18:42" in r["content"][0]["text"]
    assert ch.sent[-1].card.kind == "action" and ch.sent[-1].card.data["actions"][0]["seconds"] == 600
    r = await tools["set_alarm"].handler({"time": "99:00"})
    assert r["content"][0]["text"].startswith("Error")
    r = await tools["suggest_wake_alarm"].handler({})
    assert ch.sent[-1].card.data["auto"] is False and ch.sent[-1].card.data["actions"][0]["hour"] == 6
