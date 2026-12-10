"""GET /api/v1/widgets: next appointment + leave-by, top todos, job-hunt line; cache; auth; fakes only."""

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

import pytest
from test_app_api import USER, Clock, make_client, pair

from personal_claude_assistant.app_api.devices import DeviceStore
from personal_claude_assistant.app_api.widgets import WidgetFeed, next_event, todos_block
from personal_claude_assistant.channels.app_ch import AppChannel
from personal_claude_assistant.channels.app_log import AppLog
from personal_claude_assistant.todos.store import Todo
from personal_claude_assistant.transit.plan import Trip

TZ = timezone(timedelta(hours=1))
NOW = datetime(2026, 12, 10, 9, 0, tzinfo=TZ)


@dataclass
class Ev:
    id: str
    title: str
    start: datetime | date
    end: datetime | date
    location: str = ""

    @property
    def all_day(self) -> bool:
        return not isinstance(self.start, datetime)


def todo(i: int, text: str, due: str | None = None) -> Todo:
    return Todo(i, text, "short", due, "open", "2026-12-01T00:00:00", None)


class FakeTodos:
    def __init__(self, items: list[Todo]) -> None:
        self.items = items

    def list(self, status: str) -> list[Todo]:
        return list(self.items)


class FakeCalendar:
    def __init__(self, events: list[Ev]) -> None:
        self.events_list, self.calls = events, 0

    async def events(self, start, end):
        self.calls += 1
        return self.events_list


class FakeTransit:
    def __init__(self, trip: Trip | None) -> None:
        self.trip, self.asked = trip, []

    async def trip_for_event(self, e):
        self.asked.append(e.title)
        return self.trip


def make_trip() -> Trip:
    return Trip(
        event_id="e2",
        title="Dentist",
        start="2026-12-10T11:00:00+01:00",
        target="2026-12-10T10:50:00+01:00",
        dest={},
        leave_by="2026-12-10T10:12:00+01:00",
        line="U2",
        ride_departure="2026-12-10T10:17:00+01:00",
        delay_min=4,
    )


EVENTS = [
    Ev("e0", "Holiday", date(2026, 12, 10), date(2026, 12, 11)),
    Ev("e1", "Standup", NOW - timedelta(hours=2), NOW - timedelta(hours=1)),  # over
    Ev("e2", "Dentist", NOW + timedelta(hours=2), NOW + timedelta(hours=3), "Main St 1"),
    Ev("e3", "Dinner", NOW + timedelta(hours=10), NOW + timedelta(hours=12)),
]


def test_next_event_prefers_timed_and_skips_finished():
    assert next_event(EVENTS, NOW).id == "e2"
    assert next_event(EVENTS[:2], NOW).id == "e0"  # only the all-day one left
    assert next_event([], NOW) is None


def test_todos_block_overdue_first_top_five():
    items = [todo(i, f"later {i}", "2027-01-0" + str(i)) for i in range(1, 5)]
    items += [todo(9, "late", "2026-12-08"), todo(10, "now", "2026-12-10 18:00"), todo(11, "someday")]
    b = todos_block(items, NOW)
    assert [t["text"] for t in b["items"]] == ["late", "now", "later 1", "later 2", "later 3"]
    assert b["items"][0]["overdue"] and b["items"][1]["today"]
    assert b["open"] == 7 and b["overdue"] == 1


async def test_feed_builds_and_caches():
    t = [0.0]
    cal, transit = FakeCalendar(EVENTS), FakeTransit(make_trip())

    async def job(today):
        return "job hunt: 2 new lead(s) since yesterday (A, B)"

    feed = WidgetFeed(
        FakeTodos([todo(1, "Call mum")]),
        calendar=cal,
        transit=transit,
        job_hunt=job,
        now_fn=lambda: NOW,
        clock=lambda: t[0],
    )
    d = await feed.get()
    up = d["next_up"]
    assert up["title"] == "Dentist" and up["time"] == "11:00" and up["day"] == "today"
    assert up["leave_by"] == "10:12" and up["ride"] == "U2 10:17" and up["delay_min"] == 4
    assert d["todos"]["items"][0]["text"] == "Call mum"
    assert d["job_hunt"] == {"line": "2 new lead(s) since yesterday (A, B)"}
    t[0] = 100.0
    await feed.get()
    assert cal.calls == 1  # cached
    t[0] = 301.0
    await feed.get()
    assert cal.calls == 2
    await feed.get(force=True)
    assert cal.calls == 3


async def test_feed_degrades_without_sources():
    class Broken:
        async def events(self, s, e):
            raise RuntimeError("offline")

    feed = WidgetFeed(FakeTodos([]), calendar=Broken(), now_fn=lambda: NOW)
    d = await feed.get()
    assert d["next_up"] is None and d["job_hunt"] is None
    assert d["todos"] == {"items": [], "open": 0, "overdue": 0}


@pytest.fixture
def parts(tmp_path):
    clock = Clock()
    log = AppLog(tmp_path / "app.db", keep_events=20, clock=clock)
    ch = AppChannel(log, USER, clock=clock)
    devices = DeviceStore(tmp_path / "app.db", clock=clock)
    yield ch, devices, clock
    log.close()
    devices.close()


async def test_widgets_endpoint(parts, tmp_path):
    ch, devices, clock = parts
    feed = WidgetFeed(FakeTodos([todo(1, "Buy milk")]), calendar=FakeCalendar(EVENTS), now_fn=lambda: NOW)
    async with make_client(ch, devices, clock, tmp_path, widgets=feed) as c:
        assert (await c.get("/api/v1/widgets")).status_code == 401
        r = await c.get("/api/v1/widgets", headers=pair(devices))
        assert r.status_code == 200
        body = r.json()
        assert body["next_up"]["title"] == "Dentist" and body["next_up"]["leave_by"] is None
        assert body["todos"]["items"][0]["text"] == "Buy milk"
    async with make_client(ch, devices, clock, tmp_path) as c:
        assert (await c.get("/api/v1/widgets", headers=pair(devices, "Other"))).status_code == 404


async def test_status_reports_widgets_and_upload_cap(parts, tmp_path):
    ch, devices, clock = parts
    feed = WidgetFeed(FakeTodos([]), now_fn=lambda: NOW)
    async with make_client(ch, devices, clock, tmp_path, widgets=feed, max_upload=1234) as c:
        st = (await c.get("/api/v1/status", headers=pair(devices))).json()
        assert st["features"]["widgets"] is True and st["max_upload_bytes"] == 1234
    async with make_client(ch, devices, clock, tmp_path, inbox=None) as c:
        st = (await c.get("/api/v1/status", headers=pair(devices, "B"))).json()
        assert st["features"]["widgets"] is False and st["max_upload_bytes"] == 0
