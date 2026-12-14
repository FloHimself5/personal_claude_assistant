"""Week agenda, EN/DE event phrases, confirm-before-save, and the fast-path "calendar" intent. Fakes only."""

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest

from personal_claude_assistant.calendar_g.client import Cal, Event
from personal_claude_assistant.calendar_g.nlp import evening_free, parse_event, week_agenda
from personal_claude_assistant.core import actions as A
from personal_claude_assistant.fastpath.service import FastPath
from personal_claude_assistant.tools import calendar as tools

TZ = ZoneInfo("Europe/Berlin")
FRI = datetime(2026, 12, 11, 10, 0, tzinfo=TZ)  # a Friday


def ev(title, day, start=None, end=None, cal="Me"):
    if start is None:
        return Event(title, "c", cal, title, day, day + timedelta(days=1))
    s = datetime.combine(day, time(*start), TZ)
    e = datetime.combine(day, time(*end), TZ)
    return Event(title, "c", cal, title, s, e)


class FakeClient:
    def __init__(self, events=()):
        self.tz = TZ
        self._events = list(events)
        self.created: list[dict] = []

    def today(self):
        return FRI.date()

    async def events(self, start, end):
        return [
            e
            for e in self._events
            if start.date() <= (e.start.date() if isinstance(e.start, datetime) else e.start) < end.date()
        ]

    async def resolve(self, name):
        return Cal("c", "Me", primary=True)

    async def create(self, cal_id, body):
        self.created.append(body)
        return Event("new1", cal_id, "Me", body["summary"], FRI, FRI)


# ---- date and time parsing -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "title", "day", "at"),
    [
        ("Dentist Tuesday 3 pm", "Dentist", date(2026, 12, 15), time(15, 0)),
        ("Zahnarzt Dienstag 15 Uhr", "Zahnarzt", date(2026, 12, 15), time(15, 0)),
        ("Zahnarzt übermorgen 9:30", "Zahnarzt", date(2026, 12, 13), time(9, 30)),
        ("Zahnarzt uebermorgen 9 Uhr", "Zahnarzt", date(2026, 12, 13), time(9, 0)),
        ("lunch tomorrow 12:30", "Lunch", date(2026, 12, 12), time(12, 30)),
        ("Brunch morgen um 11 Uhr", "Brunch", date(2026, 12, 12), time(11, 0)),
        ("Call today at 5pm", "Call", date(2026, 12, 11), time(17, 0)),
        ("Meeting heute 8.15 Uhr", "Meeting", date(2026, 12, 11), time(8, 15)),
        ("Lunch with Bob next Tuesday at 12:30 pm", "Lunch with Bob", date(2026, 12, 15), time(12, 30)),
        ("Friseur nächsten Montag 14:00", "Friseur", date(2026, 12, 14), time(14, 0)),
        ("Dentist Friday 3pm", "Dentist", date(2026, 12, 18), time(15, 0)),  # today is Friday: next week
        ("Dentist Monday 12 am", "Dentist", date(2026, 12, 14), time(0, 0)),
        ("Dentist Monday 12 pm", "Dentist", date(2026, 12, 14), time(12, 0)),
        ("Dentist Monday 12:15 am", "Dentist", date(2026, 12, 14), time(0, 15)),
        ("Arzt am 24.12. um 10 Uhr", "Arzt", date(2026, 12, 24), time(10, 0)),
        ("Arzt am 5.1. 10:00", "Arzt", date(2027, 1, 5), time(10, 0)),  # already past this year: next year
        ("Party 2026-12-31 21:00", "Party", date(2026, 12, 31), time(21, 0)),
        ("Party on December 31 at 9 pm", "Party", date(2026, 12, 31), time(21, 0)),
        ("Party am 31. Dezember 21 Uhr", "Party", date(2026, 12, 31), time(21, 0)),
        ("Add dentist Wednesday 4 pm to my calendar", "Dentist", date(2026, 12, 16), time(16, 0)),
        ("Termin: Zahnarzt Mittwoch 16 Uhr", "Zahnarzt", date(2026, 12, 16), time(16, 0)),
    ],
)
def test_parse_event(text, title, day, at):
    d = parse_event(text, FRI)
    assert d is not None, text
    assert (d.title, d.day, d.at) == (title, day, at)
    assert not d.ambiguous_time


def test_bare_hour_is_ambiguous_and_missing_time_or_date_is_none():
    d = parse_event("Dentist Tuesday at 3", FRI)
    assert d is not None and d.at is None and d.ambiguous_time
    d2 = parse_event("Dentist Tuesday", FRI)
    assert d2 is not None and d2.at is None and not d2.ambiguous_time
    assert parse_event("Dentist 3 pm", FRI) is None  # no day
    assert parse_event("tomorrow 3 pm", FRI) is None  # no title
    assert parse_event("", FRI) is None


def test_next_weekday_rules_from_a_monday():
    mon = datetime(2026, 12, 14, 9, 0, tzinfo=TZ)
    assert parse_event("X Tuesday 10:00", mon).day == date(2026, 12, 15)  # bare: the coming one
    assert parse_event("X next Tuesday 10:00", mon).day == date(2026, 12, 22)  # next calendar week
    assert parse_event("X Monday 10:00", mon).day == date(2026, 12, 21)  # not today


# ---- week agenda ----------------------------------------------------------------------------------


def test_week_agenda_headings_times_and_free_evenings():
    d0 = FRI.date()
    events = [
        ev("Standup", d0, (9, 0), (9, 30)),
        ev("Concert", d0 + timedelta(days=1), (19, 30), (22, 30)),
        ev("Holiday", d0 + timedelta(days=2)),  # all-day: does not block the evening
        ev("Late workshop", d0 + timedelta(days=3), (16, 0), (18, 30)),  # runs into the evening
        ev("Early", d0 + timedelta(days=4), (8, 0), (9, 0)),
    ]
    out = week_agenda(events, d0, 7)
    lines = out.splitlines()
    assert lines[0] == "Fri 11.12. (today) · free evening"
    assert "  09:00–09:30 Standup" in lines
    assert "Sat 12.12." in lines  # concert: not free
    assert "  19:30–22:30 Concert" in lines
    assert "Sun 13.12. · free evening" in lines and "  all day Holiday" in lines
    assert "Mon 14.12." in lines  # 16:00-18:30 blocks 18:00
    assert "Tue 15.12. · free evening" in lines and "  08:00–09:00 Early" in lines
    assert "Wed 16.12. · free evening · no events" in lines
    assert sum(1 for x in lines if not x.startswith(" ")) == 7  # one heading per day


def test_evening_free_edges():
    d = FRI.date()
    assert evening_free([ev("A", d, (17, 0), (18, 0))], d)  # ends exactly at 18:00
    assert not evening_free([ev("A", d, (21, 59), (23, 0))], d)
    assert evening_free([ev("A", d, (22, 0), (23, 0))], d)


async def test_calendar_week_tool_covers_seven_days_by_default():
    client = FakeClient(
        [
            ev("In range", FRI.date() + timedelta(days=6), (10, 0), (11, 0)),
            ev("Out", FRI.date() + timedelta(days=7), (10, 0), (11, 0)),
        ]
    )
    out = await tools.calendar_week(client, {})
    assert "In range" in out and "Out" not in out
    assert len([x for x in out.splitlines() if not x.startswith(" ")]) == 7
    assert len((await tools.calendar_week(client, {"days": 99})).splitlines()) >= 14  # capped at 14, not 99


# ---- quick add: always confirms ------------------------------------------------------------------


async def test_quick_add_asks_before_saving_and_saves_on_yes(monkeypatch):
    class FridayClock(datetime):  # quick add reads the real clock; the asserted date must not depend on it
        @classmethod
        def now(cls, tz=None):
            return FRI

    monkeypatch.setattr(tools, "datetime", FridayClock)
    client = FakeClient()
    asked = []

    async def yes(summary):
        asked.append(summary)
        return True

    out = await tools.calendar_quick_add(client, {"text": "Zahnarzt Dienstag 15 Uhr"}, yes)
    assert out.startswith("Added") and len(asked) == 1
    assert "Dentist" not in asked[0] and "Zahnarzt" in asked[0] and "15:00–16:00" in asked[0]
    assert client.created[0]["summary"] == "Zahnarzt"
    assert client.created[0]["start"]["dateTime"].startswith("2026-12-15T15:00")


async def test_quick_add_declined_or_unanswered_writes_nothing():
    client = FakeClient()

    async def no(summary):
        return False

    async def silent(summary):
        return None

    assert "declined" in await tools.calendar_quick_add(client, {"text": "Dentist Tuesday 3 pm"}, no)
    assert "No answer" in await tools.calendar_quick_add(client, {"text": "Dentist Tuesday 3 pm"}, silent)
    assert client.created == []


async def test_quick_add_without_a_confirm_callback_needs_the_second_call():
    client = FakeClient()
    first = await tools.calendar_quick_add(client, {"text": "Dentist Tuesday 3 pm"}, None)
    assert "Not done yet" in first and client.created == []
    second = await tools.calendar_quick_add(client, {"text": "Dentist Tuesday 3 pm", "confirm": True}, None)
    assert second.startswith("Added") and len(client.created) == 1


async def test_quick_add_refuses_unclear_phrases():
    client = FakeClient()
    for text in ("Dentist Tuesday", "Dentist Tuesday at 3", "Dentist 3 pm", "blah"):
        out = await tools.calendar_quick_add(client, {"text": text}, None)
        assert out.startswith("Error"), text
    assert client.created == []


# ---- fast path: the same confirm card, durable ----------------------------------------------------


class CardChannel:
    name = "fake"

    def __init__(self):
        self.sent = []
        self.cards = []

    async def send(self, msg):
        self.sent.append(msg)
        return ["1"]

    async def send_actions(self, chat_id, text, actions, on_action, durable=None, **kw):
        self.cards.append((text, list(actions), durable or {}))
        return ["2"]


@pytest.fixture
def fastpath(tmp_path):
    old = A._registry
    A.set_registry(A.ActionRegistry(tmp_path / "actions.db"))
    client, ch = FakeClient(), CardChannel()
    fp = FastPath({"calendar"}, calendar=client, channels={"fake": ch}, now=lambda: FRI.replace(tzinfo=None))
    yield fp, client, ch
    A.set_registry(old)


@pytest.mark.parametrize(
    "text", ["Dentist Tuesday 3 pm", "Zahnarzt Dienstag 15 Uhr", "Hey Jarvis, Zahnarzt morgen 9:30"]
)
async def test_fastpath_shows_the_confirm_card_and_saves_only_on_yes(fastpath, text):
    fp, client, ch = fastpath
    p = await fp.plan(text, "fake", "c1")
    assert p is not None and p.intent == "calendar"
    assert await p.run() == ""
    card_text, labels, ids = ch.cards[0]
    assert card_text.startswith("Calendar: Add ") and labels == ["Yes", "No"]
    assert client.created == []  # nothing before the click
    A.set_registry(
        A.ActionRegistry(A.registry()._db.execute("PRAGMA database_list").fetchone()[2])
    )  # restart
    assert await A.registry().run(ids["Yes"]) == "ok"
    assert len(client.created) == 1 and ch.sent[-1].text.startswith("⚡ Added")
    assert A.registry().state(ids["No"]) == "used"


async def test_fastpath_no_button_writes_nothing(fastpath):
    fp, client, ch = fastpath
    p = await fp.plan("Dentist Tuesday 3 pm", "fake", "c1")
    await p.run()
    ids = ch.cards[0][2]
    assert await A.registry().run(ids["No"]) == "ok"
    assert client.created == [] and "not added" in ch.sent[-1].text


@pytest.mark.parametrize(
    "text",
    [
        "Dentist Tuesday",  # no time
        "Dentist Tuesday at 3",  # am or pm?
        "Dentist 3 pm",  # no day
        "What do I have on Tuesday at 3 pm?",  # a question
        "I have a dentist appointment Tuesday 3 pm",  # a sentence
        "Dentist Tuesday 3 pm and then call mom",  # second clause
        "Remind me Tuesday 3 pm to call mom",
        "Dentist yesterday 3 pm",
        "Meeting with the whole team and the board of directors Tuesday 3 pm",  # too long
    ],
)
async def test_fastpath_leaves_unsure_phrases_to_claude(fastpath, text):
    fp, client, ch = fastpath
    assert await fp.plan(text, "fake", "c1") is None


async def test_fastpath_needs_a_calendar_and_a_button_channel():
    assert "calendar" not in FastPath({"calendar"}, calendar=None).intents
    fp = FastPath({"calendar"}, calendar=FakeClient(), channels={}, now=lambda: FRI.replace(tzinfo=None))
    assert await fp.plan("Dentist Tuesday 3 pm", "fake", "c1") is None
