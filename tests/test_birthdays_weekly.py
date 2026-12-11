"""Birthdays (sync, reminders, gift ideas, tools) and the weekly health card. Fakes only, no network."""

from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest

from personal_claude_assistant.birthdays.commands import birthdays_command, gift_command, gifts_command
from personal_claude_assistant.birthdays.service import BirthdayService
from personal_claude_assistant.birthdays.store import BirthdayStore, next_occurrence, parse_birthday
from personal_claude_assistant.birthdays.tools import create_birthdays_server, upcoming_text
from personal_claude_assistant.config import BirthdaysConfig, HealthWeeklyConfig
from personal_claude_assistant.connections.commands import DONE, UNREACHABLE, Outcome
from personal_claude_assistant.core.feature import FeatureContext
from personal_claude_assistant.health.models import DaySummary, Workout
from personal_claude_assistant.health_weekly.feature import (
    HealthWeeklyFeature,
    WeeklyHealth,
    build_card,
    workouts_lookup,
)

TODAY = datetime(2026, 12, 11, 10, 0).astimezone()


class FakeCommands:
    def __init__(self, contacts, state=DONE) -> None:
        self.contacts, self.state, self.calls = contacts, state, []

    async def send(self, kind, payload, *, timeout, persist=False):
        self.calls.append(kind)
        return Outcome(self.state, "x", {"ok": True, "contacts": self.contacts})


class FakeConnections:
    def __init__(self, contacts, enabled=True, state=DONE) -> None:
        self.commands = FakeCommands(contacts, state)
        self.on = enabled
        self.settings = SimpleNamespace(connections=SimpleNamespace(media_timeout_seconds=1))

    def enabled(self, name) -> bool:
        return self.on and name == "contacts"


CONTACTS = [
    {"name": "Sam Example", "birthday": "1990-12-18"},
    {"name": "Alex Sample", "birthday": "--12-11"},
    {"name": "Robin Test", "birthday": "1985-07-01"},
    {"name": "No Date", "birthday": "garbage"},
]


def make(tmp_path, contacts=CONTACTS, **kw):
    posts = []

    async def post(text, kind, title):
        posts.append((text, kind, title))

    conns = FakeConnections(contacts, **kw)
    svc = BirthdayService(BirthdayStore(tmp_path / "b.db"), conns, post, clock=lambda: TODAY)
    return svc, conns, posts


def test_parse_and_next_occurrence():
    assert parse_birthday("1990-05-12") == (5, 12, 1990)
    assert parse_birthday("--05-12") == (5, 12, None)
    assert parse_birthday("nonsense") is None
    assert parse_birthday("--02-30") is None
    assert next_occurrence(2, 29, date(2027, 1, 1)) == date(2027, 2, 28)
    assert next_occurrence(12, 11, date(2026, 12, 11)) == date(2026, 12, 11)
    assert next_occurrence(1, 5, date(2026, 12, 11)) == date(2027, 1, 5)


async def test_sync_keeps_only_name_and_date(tmp_path):
    svc, conns, _ = make(tmp_path)
    assert await svc.sync() is None
    assert conns.commands.calls == ["contacts.birthdays"]
    people = svc.store.people()
    assert {p["name"] for p in people} == {"Sam Example", "Alex Sample", "Robin Test"}
    assert set(people[0]) == {"key", "name", "month", "day", "year"}


async def test_not_connected_or_unreachable(tmp_path):
    svc, _, _ = make(tmp_path, enabled=False)
    assert "not connected" in (await svc.sync() or "")
    svc2, _, _ = make(tmp_path / "x", state=UNREACHABLE)
    assert "could not be reached" in (await svc2.sync() or "")


async def test_reminders_seven_days_and_on_the_day_once(tmp_path):
    svc, conns, posts = make(tmp_path)
    svc.add_gift("Sam", "a pottery course")
    # Sam's birthday is in 7 days, Alex has it today
    assert await svc.check(TODAY) == 2
    texts = {t for t, _, _ in posts}
    assert any(
        "Sam Example's birthday is in 7 days" in t and "pottery course" in t and "turns 36" in t
        for t in texts
    )
    assert any("Alex Sample's birthday is today" in t for t in texts)
    assert {k for _, k, _ in posts} == {"ahead", "today"}
    assert await svc.check(TODAY) == 0  # not twice
    assert await svc.check(TODAY.replace(hour=3)) == 0  # before the check hour
    assert conns.commands.calls == ["contacts.birthdays"]  # synced once, then the saved list


async def test_gift_ideas_and_tools(tmp_path):
    svc, _, _ = make(tmp_path)
    assert "No gift ideas" in svc.ideas_text("Sam")
    assert svc.add_gift("", "x").startswith("Error")
    svc.add_gift("Sam", "a pottery course")
    svc.add_gift("Sam Example", "good tea")
    assert svc.ideas_text("sam").count("- ") == 2
    assert "No gift ideas" in svc.ideas_text("Robin")
    text = await upcoming_text(svc, 10)
    assert "Alex Sample: today" in text and "Sam Example: in 7 days" in text and "2 gift idea(s)" in text
    assert "Robin" not in text
    server, names = create_birthdays_server(svc)
    assert server is not None and len(names) == 3


async def test_commands(tmp_path):
    svc, _, _ = make(tmp_path)
    assert (
        await gift_command(svc)(None, "Sam: a pottery course")
        == "Saved a gift idea for Sam: a pottery course"
    )
    assert "Usage" in await gift_command(svc)(None, "Sam")
    assert "pottery" in await gifts_command(svc)(None, "Sam")
    assert "Sam Example" in await birthdays_command(svc)(None, "10")


def test_feature_needs_connections(tmp_path):
    from personal_claude_assistant.birthdays.feature import BirthdaysFeature

    ctx = FeatureContext(None, {}, tmp_path, notify=object())
    assert BirthdaysFeature().build(ctx, BirthdaysConfig()) is None
    ctx.services["connections"] = FakeConnections([])
    f = BirthdaysFeature()
    assert f.build(ctx, BirthdaysConfig()) is not None
    assert set(f.commands()) == {"birthdays", "gift", "gifts"} and len(f.background()) == 1


async def test_feature_today_and_week_items(tmp_path):
    from personal_claude_assistant.birthdays.feature import BirthdaysFeature

    ctx = FeatureContext(None, {}, tmp_path, notify=object())
    ctx.services["connections"] = FakeConnections(CONTACTS)
    f = BirthdaysFeature()
    f.build(ctx, BirthdaysConfig())
    f.svc.clock = lambda: TODAY
    assert await f.svc.sync() is None
    today = f.today_items(TODAY)
    assert [i["title"] for i in today] == ["🎂 Alex Sample"] and today[0]["kind"] == "birthday"
    week = f.week_items(TODAY.date() + timedelta(1), 7)
    assert week == [
        {"date": "2026-12-18", "time": None, "kind": "birthday", "title": "🎂 Sam Example (turns 36)",
         "detail": "birthday"}
    ]  # fmt: skip
    assert f.week_items(TODAY.date() + timedelta(1), 6) == []  # the 18th is the 7th day


# ---- weekly health card -------------------------------------------------------------------


def day(offset, steps, sleep, workouts=0):
    d = (TODAY.date() - timedelta(days=offset)).isoformat()
    return DaySummary(
        date=d, steps=steps, sleep_min=sleep, workouts=[Workout(0, "run", 30) for _ in range(workouts)]
    )


class FakeHealth:
    def __init__(self, days) -> None:
        self._days = days

    async def days(self, n):
        return self._days


def test_build_card_compares_and_stays_calm():
    week = [day(i, 8000, 420, 1 if i == 0 else 0) for i in range(7)]
    prev = [day(i, 6000, 420) for i in range(7, 14)]
    text, card = build_card(week, prev)
    assert "56,000 in total" in text and "33% more than the week before" in text
    assert "about the same" in text and "Workouts: 1" in text
    assert not any(w in text.lower() for w in ("score", "streak", "goal"))
    assert card.kind == "quiet"
    assert build_card([], []) is None


def test_workouts_feature_count_wins_and_lookup_is_safe():
    week = [day(i, 5000, 400) for i in range(7)]
    text, _ = build_card(week, [], (3, 2))
    assert "Workouts: 3" in text and "week before: 2" in text
    assert workouts_lookup(None) is None
    assert workouts_lookup(object()) is None
    assert workouts_lookup(SimpleNamespace(count_between=lambda a, b: 4))(None, None) == 4


async def test_weekly_sends_once_on_the_day(tmp_path):
    posts = []

    async def post(text, card):
        posts.append(card)

    days = [day(i, 7000, 430) for i in range(14)]
    w = WeeklyHealth(
        HealthWeeklyConfig(), FakeHealth(days), post, tmp_path / "s.json", lambda a, b: 2, lambda: sunday
    )
    sunday = datetime(2026, 12, 13, 19, 5).astimezone()
    assert w.due(sunday)
    assert not w.due(sunday.replace(hour=18))
    assert not w.due(TODAY)  # a Friday
    assert await w.send(sunday)
    assert not w.due(sunday)
    assert len(posts) == 1


async def test_weekly_without_data_posts_nothing(tmp_path):
    async def post(text, card):
        raise AssertionError

    w = WeeklyHealth(HealthWeeklyConfig(), FakeHealth([]), post, tmp_path / "s.json")
    assert await w.send(TODAY) is False


def test_weekly_feature_build(tmp_path):
    ctx = FeatureContext(None, {}, tmp_path, notify=SimpleNamespace(send=None))
    assert HealthWeeklyFeature().build(ctx, HealthWeeklyConfig()) is None  # health off
    ctx.services["health"] = FakeHealth([])
    f = HealthWeeklyFeature()
    assert f.build(ctx, HealthWeeklyConfig()) is not None and len(f.background()) == 1


@pytest.mark.parametrize("cfg", [BirthdaysConfig(), HealthWeeklyConfig()])
def test_defaults(cfg):
    assert cfg.enabled
    assert getattr(cfg, "time", "19:00") == "19:00"
