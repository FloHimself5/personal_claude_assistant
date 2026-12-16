"""GET /api/v1/today: timeline of events, leave-by, todos, decisions and routines; cache; auth; fakes only."""

import json
from dataclasses import dataclass
from datetime import date, datetime, timedelta

import pytest
from test_app_api import USER, Clock, make_client, pair
from test_app_widgets import EVENTS, NOW, Ev, FakeCalendar, FakeTodos, FakeTransit, make_trip, todo

from personal_claude_assistant.app_api.devices import DeviceStore
from personal_claude_assistant.app_api.today import (
    TodayFeed,
    car_item,
    event_items,
    slipped_block,
    sort_items,
    sort_week,
    todo_items,
    week_event_items,
    week_todo_items,
)
from personal_claude_assistant.channels.app_ch import AppChannel
from personal_claude_assistant.channels.app_log import AppLog
from personal_claude_assistant.routines.schedule import parse_schedule
from personal_claude_assistant.routines.service import Builtin
from personal_claude_assistant.routines.store import Routine


@dataclass
class FakeJob:
    agent: str
    task: str
    status: str
    updated_at: str
    report_json: str | None = None
    id: str = "j1"


class FakeJobs:
    def __init__(self, jobs):
        self.jobs = jobs

    def list(self, limit=20):
        return self.jobs[:limit]


class FakeRoutineStore:
    def __init__(self, routines, runs):
        self.routines, self.runs = routines, runs

    def list(self):
        return self.routines

    def last_slot(self, key):
        return self.runs.get(key)


class FakeRoutines:
    def __init__(self, builtins, store):
        self._b, self.store = builtins, store

    def builtins(self):
        return self._b


async def _noop():
    return None


def routines() -> FakeRoutines:
    b = [
        Builtin("briefing", "Morning briefing", "", parse_schedule("daily 08:00"), _noop),
        Builtin("briefing_mail", "mail prefetch", "", parse_schedule("daily 07:50"), _noop, hidden=True),
        Builtin("evening", "Evening wrap-up", "daily 21:00", parse_schedule("daily 21:00"), _noop),
        Builtin("weekly", "Weekly review", "sun 18:00", parse_schedule("sun 18:00"), _noop),  # NOW is a Thu
    ]
    chat = [
        Routine(
            3, "Lights at dusk", "daily 17:30", "turn the living room lights on", None, "2026-12-01T00:00:00"
        )
    ]
    return FakeRoutines(b, FakeRoutineStore(chat, {"builtin:briefing": datetime(2026, 12, 10, 8, 0)}))


def report(**kw) -> str:
    base = {"status": "done", "headline": "3 new matches", "needs_user": ["Apply to A?", "Skip B?"]}
    return json.dumps({**base, **kw})


def jobs() -> FakeJobs:
    today = NOW.replace(hour=7).isoformat()
    return FakeJobs(
        [
            FakeJob("research", "compare flights", "waiting", today),
            FakeJob("jobhunt", "daily search", "done", today, report()),
            FakeJob("jobhunt", "old search", "done", (NOW - timedelta(days=1)).isoformat(), report()),
            FakeJob("email", "sort", "done", today, report(needs_user=[])),
        ]
    )


def full_feed(t=None) -> TodayFeed:
    t = t if t is not None else [0.0]
    todos = FakeTodos(
        [todo(1, "Pay rent", "2026-12-08"), todo(2, "Call", "2026-12-10 15:00"), todo(3, "Later")]
    )
    return TodayFeed(
        todos=todos,
        calendar=FakeCalendar(EVENTS),
        transit=FakeTransit(make_trip()),
        jobs=jobs(),
        routines=routines(),
        now_fn=lambda: NOW,
        clock=lambda: t[0],
    )


async def test_today_builds_sorted_timeline():
    d = await full_feed().get()
    items = d["items"]
    assert d["date"] == "2026-12-10"
    assert d["sources"] == {"calendar": True, "todos": True, "jobs": True, "routines": True}
    titles = [i["title"] for i in items]
    # untimed first: all-day event, overdue todo, waiting job
    assert set(titles[:3]) == {"Holiday", "Pay rent", "research is waiting for you"}
    assert next(i for i in items if "waiting" in i["title"])["inbox_id"] == "job:j1"
    timed = [i["time"] for i in items if i["time"]]
    assert timed == sorted(timed)
    by = {i["title"]: i for i in items}
    assert by["Standup"]["done"] is True
    assert by["Morning briefing"]["kind"] == "briefing" and by["Morning briefing"]["done"] is True
    assert by["Morning briefing"]["action"] == {
        "label": "Run now",
        "kind": "action",
        "value": "/routine run briefing",
    }
    assert by["Evening wrap-up"]["done"] is False and "Weekly review" not in by
    assert "mail prefetch" not in by
    assert by["Lights at dusk"]["time"].startswith("2026-12-10T17:30")
    leave = by["Leave for Dentist"]
    assert leave["kind"] == "leave" and leave["time"].startswith("2026-12-10T10:12")
    assert leave["detail"] == "U2 10:17 · +4 min" and leave["action"]["kind"] == "url"
    assert by["Dentist"]["action"]["label"] == "Map"
    assert by["Call"]["time"].startswith("2026-12-10T15:00") and by["Call"]["action"]["value"] == "/done 2"
    assert "Later" not in by
    dec = by["jobhunt: 3 new matches"]
    assert dec["kind"] == "decision" and dec["detail"] == "Apply to A? (+1)"
    assert sum(1 for i in items if i["kind"] == "decision") == 1  # yesterday's + no-question jobs skipped


async def test_today_caches_and_refreshes():
    t = [0.0]
    feed = full_feed(t)
    await feed.get()
    t[0] = 30.0
    await feed.get()
    assert feed.calendar.calls == 1
    t[0] = 61.0
    await feed.get()
    assert feed.calendar.calls == 2
    await feed.get(force=True)
    assert feed.calendar.calls == 3


async def test_today_degrades_gracefully():
    class Broken:
        async def events(self, s, e):
            raise RuntimeError("offline")

        def list(self, *a, **kw):
            raise RuntimeError("db gone")

    d = await TodayFeed(calendar=Broken(), todos=Broken(), now_fn=lambda: NOW).get()
    assert d["items"] == []
    assert d["sources"] == {"calendar": False, "todos": False, "jobs": False, "routines": False}


async def test_today_car_fallback_when_no_transit_plan():
    class Driving:
        async def event_line(self, e):
            return "🚗 Car: leave by 10:20 — 25 min (+4 min traffic), 18.2 km"

    feed = TodayFeed(
        calendar=FakeCalendar(EVENTS), transit=FakeTransit(None), driving=Driving(), now_fn=lambda: NOW
    )
    leave = next(i for i in (await feed.get())["items"] if i["kind"] == "leave")
    assert leave["time"].startswith("2026-12-10T10:20") and leave["detail"].startswith("Car · 25 min")
    assert "travelmode=driving" in leave["action"]["value"]
    assert car_item(EVENTS[2], "no time here", NOW) is None


def test_todo_items_and_sort():
    items = todo_items([todo(1, "x", "2026-12-11"), todo(2, "y", "bad"), todo(3, "z", "2026-12-10")], NOW)
    assert [i["title"] for i in items] == ["z"] and items[0]["time"] is None
    rows = [{"time": "b"}, {"time": None}, {"time": "a"}]
    assert sort_items(rows) == [{"time": None}, {"time": "a"}, {"time": "b"}]


def test_slipped_after_three_days_keeps_overdue_and_counts():
    rows = [todo(1, "fresh", "2026-12-08"), todo(2, "old", "2026-12-01"), todo(3, "today", "2026-12-10")]
    items = {i["title"]: i["detail"] for i in todo_items(rows, NOW)}
    assert items["fresh"] == "overdue since 08.12." and items["old"] == "slipped, due 01.12."
    block = slipped_block(rows, NOW)
    assert block["count"] == 1 and block["items"][0]["id"] == 2 and block["items"][0]["days"] == 9
    bill = todo(4, "bill", "2026-11-01")
    bill.kind = "bill"
    assert slipped_block([bill], NOW)["count"] == 0  # bills keep their deadline


@pytest.fixture
def parts(tmp_path):
    clock = Clock()
    log = AppLog(tmp_path / "app.db", keep_events=20, clock=clock)
    ch = AppChannel(log, USER, clock=clock)
    devices = DeviceStore(tmp_path / "app.db", clock=clock)
    yield ch, devices, clock
    log.close()
    devices.close()


async def test_today_endpoint_and_status(parts, tmp_path):
    ch, devices, clock = parts
    feed = TodayFeed(todos=FakeTodos([todo(1, "Buy milk", "2026-12-10")]), now_fn=lambda: NOW)
    async with make_client(ch, devices, clock, tmp_path, today=feed) as c:
        assert (await c.get("/api/v1/today")).status_code == 401
        h = pair(devices)
        r = await c.get("/api/v1/today?refresh=1", headers=h)
        assert r.status_code == 200 and r.json()["items"][0]["title"] == "Buy milk"
        assert (await c.get("/api/v1/status", headers=h)).json()["features"]["today"] is True
    async with make_client(ch, devices, clock, tmp_path) as c:
        h = pair(devices, "Other")
        assert (await c.get("/api/v1/today", headers=h)).status_code == 404
        assert (await c.get("/api/v1/status", headers=h)).json()["features"]["today"] is False


def test_all_day_event_outside_today_skipped():
    ev = Ev("x", "Trip", date(2026, 12, 11), date(2026, 12, 12))
    assert event_items([ev], NOW) == []


def test_week_event_and_todo_items():
    evs = EVENTS + [
        Ev("w1", "Trip", date(2026, 12, 9), date(2026, 12, 13)),  # began before: on its first day ahead
        Ev("w2", "Concert", NOW + timedelta(days=2, hours=10), NOW + timedelta(days=2, hours=12), "Hall"),
        Ev("w3", "Far away", NOW + timedelta(days=9), NOW + timedelta(days=9, hours=1)),
    ]
    week = week_event_items(evs, NOW)
    assert {i["title"]: (i["date"], i["time"]) for i in week} == {
        "Trip": ("2026-12-11", None),
        "Concert": ("2026-12-12", "19:00"),
    }
    todos = [todo(1, "Rent", "2026-12-08"), todo(2, "Call", "2026-12-15 15:00"), todo(3, "Tax", "2026-12-17")]
    rows = week_todo_items(todos, NOW)
    assert [(i["title"], i["date"], i["time"]) for i in rows] == [
        ("Call", "2026-12-15", "15:00"),
        ("Tax", "2026-12-17", None),
    ]
    assert [i["title"] for i in sort_week(rows + week)] == ["Trip", "Concert", "Call", "Tax"]


async def test_today_week_and_weather():
    calls = []

    async def weather():
        calls.append(1)
        return {"city": "Town", "min": 2, "max": 7, "rain_pct": 40, "sky": "cloudy"}

    def meal_week(start, days):
        assert (start, days) == (date(2026, 12, 11), 7)
        return [{"date": "2026-12-11", "time": "18:30", "kind": "meal", "title": "Dinner: Soup"}]

    def broken(start, days):
        raise RuntimeError("db gone")

    t = [0.0]
    tomorrow = Ev("w", "Concert", NOW + timedelta(days=1), NOW + timedelta(days=1, hours=1))
    feed = TodayFeed(
        calendar=FakeCalendar(EVENTS + [tomorrow]),
        todos=FakeTodos([todo(2, "Call", "2026-12-12")]),
        week_extras=[meal_week, broken],
        weather=weather,
        now_fn=lambda: NOW,
        clock=lambda: t[0],
    )
    d = await feed.get()
    assert [(i["date"], i["title"]) for i in d["week"]] == [
        ("2026-12-11", "Concert"),
        ("2026-12-11", "Dinner: Soup"),
        ("2026-12-12", "Call"),
    ]
    assert d["weather"]["max"] == 7 and feed.calendar.calls == 1  # one calendar call covers today + the week
    assert "Concert" not in {i["title"] for i in d["items"]}
    t[0] = 120.0
    await feed.get()
    assert len(calls) == 1  # the weather is cached longer than the feed
    t[0] = 2000.0
    await feed.get()
    assert len(calls) == 2


async def test_today_network_sources_run_side_by_side():
    """Calendar and weather overlap; the leave-by lookups stay one at a time (they share stored plans)."""
    import asyncio

    running = {"now": 0, "peak": 0, "leave_peak": 0, "leave": 0}

    async def busy(kind: str | None = None) -> None:
        running["now"] += 1
        running["peak"] = max(running["peak"], running["now"])
        if kind:
            running[kind] += 1
            running["leave_peak"] = max(running["leave_peak"], running[kind])
        await asyncio.sleep(0.01)
        running["now"] -= 1
        if kind:
            running[kind] -= 1

    class Cal(FakeCalendar):
        async def events(self, start, end):
            await busy()
            return await super().events(start, end)

    class Transit(FakeTransit):
        async def trip_for_event(self, e):
            await busy("leave")
            return await super().trip_for_event(e)

    async def weather():
        await busy()
        return {"max": 7}

    events = [*EVENTS, Ev("e4", "Cinema", NOW + timedelta(hours=5), NOW + timedelta(hours=7), "Film St 2")]
    transit = Transit(make_trip())
    d = await TodayFeed(calendar=Cal(events), transit=transit, weather=weather, now_fn=lambda: NOW).get()
    assert running["peak"] == 2 and running["leave_peak"] == 1
    assert transit.asked == ["Dentist", "Cinema"] and d["weather"] == {"max": 7}
    leaves = [i["title"] for i in d["items"] if i["kind"] == "leave"]
    assert leaves == ["Leave for Dentist", "Leave for Cinema"]


async def test_today_weather_failure_is_null():
    async def weather():
        raise OSError("offline")

    d = await TodayFeed(weather=weather, now_fn=lambda: NOW).get()
    assert d["weather"] is None and d["week"] == []
