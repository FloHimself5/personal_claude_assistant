# ruff: noqa: E501
"""Calendar and travel automations (A19, A21, A23, A24): trigger -> propose -> do -> undo through the autonomy
service, plus levels ("off" does nothing). Fakes only."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from fakes import Clock, FakeNotify

from personal_claude_assistant.birthdays.service import BirthdayService
from personal_claude_assistant.birthdays.store import BirthdayStore
from personal_claude_assistant.calendar_g.client import Cal, Event
from personal_claude_assistant.config import CommuteConfig, TravelAutoConfig
from personal_claude_assistant.core import actions as act
from personal_claude_assistant.core import autonomy as au
from personal_claude_assistant.core.autonomy import Policy
from personal_claude_assistant.core.autonomy_service import Autonomy, set_autonomy
from personal_claude_assistant.core.donelog import DoneLog
from personal_claude_assistant.lists.service import ListsService
from personal_claude_assistant.lists.store import ListStore
from personal_claude_assistant.todos.store import TodoStore
from personal_claude_assistant.travel_auto import service as S
from personal_claude_assistant.travel_auto.service import TravelAuto
from personal_claude_assistant.travel_auto.store import TravelStore

TZ = ZoneInfo("Europe/Berlin")
NOW = datetime(2026, 12, 11, 6, 40, tzinfo=TZ)  # a Friday


def _start(e):
    return e.start if isinstance(e.start, datetime) else datetime.combine(e.start, datetime.min.time(), TZ)


def _end(e):
    return e.end if isinstance(e.end, datetime) else datetime.combine(e.end, datetime.min.time(), TZ)


class FakeCal:
    def __init__(self) -> None:
        self.tz = TZ
        self._events: dict[str, Event] = {}
        self.deleted: list[str] = []

    async def resolve(self, name):
        return Cal("primary", "Main", True)

    def add(self, eid, title, start, end, location="", cal="primary"):
        self._events[eid] = Event(eid, cal, cal, title, start, end, location)

    def calendar_of(self, event_id):
        return self._events[event_id].calendar_id if event_id in self._events else "primary"

    async def create(self, cal_id, body):
        eid = f"blk{len(self._events)}"
        start, end = (datetime.fromisoformat(body[k]["dateTime"]) for k in ("start", "end"))
        self.add(eid, body["summary"], start, end, body.get("location", ""), cal_id)
        return self._events[eid]

    async def get(self, cal_id, event_id):
        return self._events[event_id]

    async def update(self, cal_id, event_id, patch):
        e = self._events[event_id]
        s = datetime.fromisoformat(patch["start"]["dateTime"]) if "start" in patch else e.start
        en = datetime.fromisoformat(patch["end"]["dateTime"]) if "end" in patch else e.end
        self._events[event_id] = Event(e.id, e.calendar_id, e.calendar, e.title, s, en, e.location)
        return self._events[event_id]

    async def delete(self, cal_id, event_id):
        self.deleted.append(event_id)
        del self._events[event_id]

    async def events(self, start, end):
        return [e for e in self._events.values() if _start(e) < end and _end(e) > start]


class FakeDriving:
    def __init__(self, minutes=28, km=20.0) -> None:
        self.minutes, self.km, self.asked = minutes, km, []

    async def drive_time(self, destination, origin="", arrive_by=""):
        self.asked.append(destination)
        route = SimpleNamespace(travel_s=self.minutes * 60, length_m=self.km * 1000)
        return "ok", SimpleNamespace(route=route)


class FakeCommute:
    def __init__(self, traffic=0, delay=0) -> None:
        self.cfg = CommuteConfig(enabled=True, destination="Work", days="weekdays")
        self.traffic, self.delay, self.calls = traffic, delay, 0

    async def snapshot(self):
        self.calls += 1
        return {
            "car": {"minutes": 30, "traffic_min": self.traffic, "km": 20, "leave_by": None},
            "trains": [{"dep": "07:42", "arr": "08:31", "line": "S6", "changes": 0, "delay_min": self.delay, "minutes": 49}],
        }  # fmt: skip


@pytest.fixture
def env(tmp_path):
    act.set_registry(act.ActionRegistry(clock=Clock()))
    notify = FakeNotify()
    auto = Autonomy(Policy(), DoneLog(clock=Clock()), notify)
    set_autonomy(auto)
    clock = SimpleNamespace(t=NOW)
    todos = TodoStore(tmp_path / "todos.db")
    lists = ListsService(ListStore(tmp_path / "lists.db", "alex"))
    bstore = BirthdayStore(tmp_path / "b.db")
    birthdays = BirthdayService(bstore, None, None, clock=lambda: clock.t)
    cal, driving, commute = FakeCal(), FakeDriving(), FakeCommute()
    svc = TravelAuto(
        TravelAutoConfig(), TravelStore(), calendar=cal, driving=driving, commute=commute, todos=todos,
        lists=lists, birthdays=birthdays, now=lambda: clock.t,
    )  # fmt: skip
    yield SimpleNamespace(svc=svc, auto=auto, notify=notify, cal=cal, driving=driving, commute=commute,
                          todos=todos, lists=lists, birthdays=birthdays, clock=clock)  # fmt: skip
    set_autonomy(None)
    for name in S.KINDS:
        au.unregister_kind(name)
    act.set_registry(None)
    todos.close()


def rows(e, kind=None):
    return [r for r in e.auto.log.recent(50) if kind is None or r["kind"] == kind]


# ---- A19 travel blocks ---------------------------------------------------------------------------


def dentist(e, hour=14, loc="Musterstrasse 1, Koeln", cal="primary", eid="ev1"):
    start = NOW.replace(hour=hour, minute=0)
    e.cal.add(eid, "Dentist", start, start + timedelta(hours=1), loc, cal)


async def test_block_do_undo(env):
    dentist(env)
    assert await env.svc.travel_blocks() == 1
    (row,) = rows(env, S.BLOCK)
    assert (row["level"], row["state"]) == ("tell", "done")
    (blk,) = [x for x in env.cal._events.values() if x.id != "ev1"]
    assert blk.title == "Travel: Dentist"
    assert (blk.start.hour, blk.start.minute, blk.end.hour) == (13, 25, 14)  # 28 + 5 buffer, rounded up to 35
    text, actions, _ = env.notify.sent[0]
    assert "Travel block 13:25-14:00" in text and "Undo" in actions
    # nothing more on the next round (deduped)
    assert await env.svc.travel_blocks() == 0 and len(env.cal._events) == 2
    # undo deletes the block
    assert await env.auto.undo(row["id"]) == "undone"
    assert env.cal.deleted == [blk.id] and list(env.cal._events) == ["ev1"]


async def test_block_follows_a_moved_event_and_undo_restores(env):
    dentist(env)
    await env.svc.travel_blocks()
    blk = next(x for x in env.cal._events.values() if x.id != "ev1")
    env.cal._events.pop("ev1")
    dentist(env, hour=16)
    assert await env.svc.travel_blocks() == 1
    assert len(env.cal._events) == 2  # updated, not duplicated
    moved = env.cal._events[blk.id]
    assert (moved.start.hour, moved.start.minute) == (15, 25)
    (upd,) = [r for r in rows(env, S.BLOCK) if "moved" in r["title"]]
    assert await env.auto.undo(upd["id"]) == "undone"
    assert env.cal._events[blk.id].start.hour == 13


async def test_block_skips_shared_calendar_home_video_and_short(env):
    dentist(env, cal="partner", eid="a")
    dentist(env, loc="https://meet.example/abc", eid="b")
    dentist(env, loc="Zoom", eid="c")
    assert await env.svc.travel_blocks() == 0
    env.driving.km = 0.1  # the place is at home
    dentist(env, eid="d")
    assert await env.svc.travel_blocks() == 0
    env.driving.km, env.driving.minutes = 20, 3  # 3 + 5 buffer < 10 min
    env.svc.store.delete(next(k for k in ["asked:d|" + env.cal._events["d"].start.isoformat()]))
    assert await env.svc.travel_blocks() == 0
    assert rows(env) == []


async def test_block_ask_waits_for_approval(env):
    env.auto.policy.levels[S.BLOCK] = "ask"
    dentist(env)
    await env.svc.travel_blocks()
    (row,) = rows(env, S.BLOCK)
    assert row["state"] == "pending" and len(env.cal._events) == 1
    assert await env.auto.approve(row["id"]) == "done" and len(env.cal._events) == 2
    assert await env.auto.undo(row["id"]) == "undone" and len(env.cal._events) == 1


# ---- A21 commute check ---------------------------------------------------------------------------


async def test_commute_silent_when_normal(env):
    env.clock.t = NOW.replace(hour=6, minute=45)
    assert await env.svc.commute_check() is False
    assert env.commute.calls == 1 and env.notify.sent == [] and rows(env) == []


async def test_commute_line_when_off_once_with_earlier_leave(env):
    env.clock.t = NOW.replace(hour=6, minute=45)
    env.commute.traffic = 14
    assert await env.svc.commute_check() is True
    (text, actions, _) = env.notify.sent[0]
    assert (
        text == "Commute: +14 min traffic on the drive. Leave around 07:15 instead of 07:30."
        and actions is None
    )
    env.clock.t = NOW.replace(hour=7, minute=5)
    assert await env.svc.commute_check() is False  # one line per day
    assert len(env.notify.sent) == 1


async def test_commute_train_delay_window_and_workdays(env):
    env.commute.delay = 8
    env.clock.t = NOW.replace(hour=5, minute=0)  # too early
    assert await env.svc.commute_check() is False and env.commute.calls == 0
    env.clock.t = NOW.replace(hour=7, minute=45)  # after the usual leave time
    assert await env.svc.commute_check() is False and env.commute.calls == 0
    env.clock.t = NOW.replace(day=12, hour=6, minute=45)  # Saturday
    assert await env.svc.commute_check() is False and env.commute.calls == 0
    env.clock.t = NOW.replace(hour=6, minute=45)
    assert await env.svc.commute_check() is True
    assert "07:42 train is 8 min late" in env.notify.sent[0][0]


async def test_commute_off_does_nothing(env):
    env.auto.policy.levels[S.COMMUTE] = "off"
    env.clock.t = NOW.replace(hour=6, minute=45)
    env.commute.traffic = 30
    assert await env.svc.commute_check() is False
    assert env.commute.calls == 0 and env.notify.sent == []


# ---- A23 trip prep -------------------------------------------------------------------------------


def trip(e, eid="trip1", loc="Berlin", title="Berlin trip", start=date(2026, 12, 14), end=date(2026, 12, 18)):
    e.cal.add(eid, title, start, end, loc)


async def test_trip_prep_do_undo(env):
    async def weather():
        return {"rain_pct": 70, "max": 5, "min": 1}

    env.svc.weather = weather
    trip(env)
    assert await env.svc.trip_prep() == 1
    (row,) = rows(env, S.TRIP)
    assert row["state"] == "done" and "packing list (10 items), 2 todos" in row["title"]
    (lst,) = env.lists.all()
    assert lst["name"].startswith("Packing: Berlin trip")
    items = [i["text"] for i in env.lists.view(lst["id"])["items"]]
    assert (
        "Umbrella / rain jacket" in items
        and "Warm jacket, hat and gloves" in items
        and "ID / passport" in items
    )
    todos = env.todos.list(inbox=True)
    assert [t.text for t in todos] == [
        "Check documents and tickets for Berlin trip",
        "Check in / confirm bookings for Berlin trip",
    ]
    assert await env.svc.trip_prep() == 0  # once per trip
    assert await env.auto.undo(row["id"]) == "undone"
    assert env.lists.all() == [] and env.todos.list(inbox=True) == []


async def test_trip_detection_and_window(env):
    trip(env, eid="far", start=date(2026, 12, 20), end=date(2026, 12, 23))  # 9 days away
    trip(
        env, eid="day", loc="Cafe Central", title="Lunch", start=date(2026, 12, 12), end=date(2026, 12, 13)
    )  # one day
    trip(env, eid="shared", start=date(2026, 12, 14), end=date(2026, 12, 18))
    env.cal._events["shared"] = Event(
        "shared", "partner", "p", "Their trip", date(2026, 12, 14), date(2026, 12, 18), "Rome"
    )
    assert await env.svc.trip_prep() == 0
    # a multi-day event without a place but with a trip word counts
    trip(env, eid="word", loc="", title="Urlaub", start=date(2026, 12, 13), end=date(2026, 12, 16))
    assert await env.svc.trip_prep() == 1


async def test_trip_levels(env):
    env.auto.policy.levels[S.TRIP] = "off"
    trip(env)
    assert await env.svc.trip_prep() == 0 and rows(env) == [] and env.lists.all() == []
    env.auto.policy.levels[S.TRIP] = "ask"
    assert await env.svc.trip_prep() == 1
    (row,) = rows(env)
    assert row["state"] == "pending" and env.lists.all() == []
    assert await env.auto.approve(row["id"]) == "done" and len(env.lists.all()) == 1


# ---- A24 birthday gift prep ----------------------------------------------------------------------


def sam(env, on=date(2026, 12, 21)):
    env.birthdays.store.replace_people([("Sam", on.month, on.day, 1990)])


async def test_gift_prep_local_ideas_first_do_undo(env):
    sam(env)
    env.birthdays.add_gift("Sam", "Sailing book")
    env.birthdays.add_gift("Sam", "Good coffee beans")
    env.birthdays.add_gift("Sam", "Pocket knife")
    calls = []

    async def oneshot(prompt, ref):
        calls.append(prompt)
        return "x"

    env.svc.oneshot = oneshot
    assert await env.svc.gift_prep() == 1
    assert calls == []  # three local ideas: no model
    (row,) = rows(env, S.GIFT)
    assert row["state"] == "done" and "Sam's birthday is Mon 21 Dec" in row["title"]
    (t,) = env.todos.list(inbox=True)
    assert (
        t.text == "Gift for Sam (21.12.): Sailing book; Good coffee beans; Pocket knife"
        and t.due == "2026-12-18"
    )
    assert await env.svc.gift_prep() == 0  # once per birthday
    assert await env.auto.undo(row["id"]) == "undone" and env.todos.list(inbox=True) == []


async def test_gift_prep_model_fills_gaps_only_with_budget(env):
    sam(env)
    env.birthdays.add_gift("Sam", "Sailing book")
    prompts = []

    async def oneshot(prompt, ref):
        prompts.append(prompt)
        return "1. Board game\n- Scarf\n3) Tea set"

    env.svc.oneshot = oneshot
    env.auto.policy.budget = lambda: SimpleNamespace(reached=lambda: True)
    assert await env.svc.gift_prep() == 1
    assert prompts == []  # budget used up: local ideas only
    assert env.todos.list(inbox=True)[0].text == "Gift for Sam (21.12.): Sailing book"
    env.todos.delete(env.todos.list(inbox=True)[0].id)
    env.auto.policy.budget = None
    env.svc.store.delete("gift:sam|2026-12-21")
    await env.svc.gift_prep()
    assert len(prompts) == 1 and "Sam" not in prompts[0]  # generic prompt, no name
    assert env.todos.list(inbox=True)[0].text == "Gift for Sam (21.12.): Sailing book; Board game; Scarf"


async def test_gift_prep_window_and_off(env):
    sam(env, on=date(2027, 1, 20))  # too far away
    assert await env.svc.gift_prep() == 0
    sam(env)
    env.auto.policy.levels[S.GIFT] = "off"
    assert await env.svc.gift_prep() == 0 and env.todos.list(inbox=True) == [] and rows(env) == []


async def test_tick_runs_all_and_survives_errors(env):
    dentist(env)
    sam(env)

    async def boom():
        raise RuntimeError("x")

    env.svc.commute_check = boom
    await env.svc.tick()
    assert {r["kind"] for r in rows(env)} == {S.BLOCK, S.GIFT}


def test_feature_close_is_a_coroutine():
    import inspect

    from personal_claude_assistant.travel_auto.feature import TravelAutoFeature

    assert inspect.iscoroutinefunction(TravelAutoFeature.close)
