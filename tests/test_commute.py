from datetime import datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from personal_claude_assistant.commute.service import CommuteService, day_matches
from personal_claude_assistant.commute.tools import NAMES, create_commute_server
from personal_claude_assistant.config import CommuteConfig
from personal_claude_assistant.routines.compose import render_template
from personal_claude_assistant.transit.client import Journey, Leg, Place

TZ = ZoneInfo("Europe/Berlin")
THU = datetime(2026, 12, 10, 7, 30, tzinfo=TZ)
SAT = datetime(2026, 12, 12, 7, 30, tzinfo=TZ)


def dt(h, m):
    return datetime(2026, 12, 10, h, m, tzinfo=TZ)


class FakeDriving:
    def __init__(self, boom=False, travel=34, delay=6):
        self.boom, self.travel, self.delay = boom, travel, delay
        self.calls = []

    async def drive_time(self, dest, origin="", arrive_by=""):
        self.calls.append((dest, arrive_by))
        if self.boom:
            raise RuntimeError("down")
        route = SimpleNamespace(travel_s=self.travel * 60, delay_s=self.delay * 60, length_m=21000)
        leave = ""
        if arrive_by:  # same math as DrivingService: arrive - travel
            h, m = map(int, arrive_by.split(":"))
            leave = f"{(dt(h, m) - timedelta(minutes=self.travel)):%H:%M}"
        return "text", SimpleNamespace(route=route, leave_by=leave)


class FakeClient:
    def __init__(self, journeys, boom=False):
        self.journeys_, self.boom, self.kwargs = journeys, boom, None

    async def journeys(self, origin, dest, **kw):
        self.kwargs = kw
        if self.boom:
            raise RuntimeError("down")
        return self.journeys_


class FakeTransit:
    def __init__(self, journeys, boom=False):
        self.client = FakeClient(journeys, boom)

    def _now(self):
        return THU

    async def origin(self):
        return Place("Home", "1")

    async def resolve(self, q):
        return Place(q, None, 51.0, 6.0, "location")


def leg(a, b, line, delay=None):
    return Leg("A", "B", dt(*a), dt(*a), dt(*b), dt(*b), line, delay_min=delay)


def trip(a, b, line="S6", changes=1, delay=None):
    legs = [leg(a, b, line, delay)] + [leg(a, b, "RE1") for _ in range(changes)]
    return Journey(legs)


def svc(driving=None, transit=None, **kw):
    cfg = CommuteConfig(enabled=True, destination="Example Str. 1", **kw)
    return CommuteService(cfg, driving, transit, "Europe/Berlin")


def test_day_filter():
    assert day_matches("weekdays", THU) and not day_matches("weekdays", SAT)
    assert day_matches("daily", SAT)
    assert day_matches("mon, sat", SAT) and not day_matches("mon,sat", THU)


async def test_weekend_skipped_and_both_modes():
    s = svc(FakeDriving(), FakeTransit([trip((7, 42), (8, 31)), trip((8, 2), (8, 50))]))
    assert await s.briefing(SAT) is None
    out = await s.briefing(THU)
    assert out[0] == "Work:"
    assert out[1] == "🚗 Car: 34 min (+6 traffic), 21 km"
    assert out[2] == "🚆 Train: 07:42 → 08:31 (S6, 1 change)"
    assert len(out) == 5 and out[-1].startswith("Recommendation: drive")


async def test_arrive_by_leave_math_and_transit_arrival():
    d, t = FakeDriving(), FakeTransit([trip((7, 42), (8, 31))])
    out = await svc(d, t, arrive_by="08:30").briefing(THU)
    assert "→ leave 07:56" in out[1]
    assert d.calls[0][1] == "08:30"
    assert t.client.kwargs["arrival"].strftime("%H:%M") == "08:30"
    assert t.client.kwargs["departure"] is None


async def test_one_mode_failing_still_renders_other():
    out = await svc(FakeDriving(boom=True), FakeTransit([trip((7, 42), (8, 31), delay=4)])).briefing(THU)
    assert out == ["Work:", "🚆 Train: 07:42 → 08:31 (S6, 1 change, +4 min delay)"]
    out = await svc(FakeDriving(), FakeTransit([], boom=True)).briefing(THU)
    assert out == ["Work:", "🚗 Car: 34 min (+6 traffic), 21 km"]
    assert await svc(FakeDriving(boom=True), FakeTransit([], boom=True)).briefing(THU) is None


async def test_recommendation_and_modes():
    fast = FakeTransit([trip((7, 42), (8, 10), changes=0)])
    assert "take the train" in (await svc(FakeDriving(), fast).briefing(THU))[-1]
    slow = FakeTransit([trip((7, 42), (9, 10))])
    assert "drive" in (await svc(FakeDriving(), slow).briefing(THU))[-1]
    out = await svc(FakeDriving(), slow, modes=["car"]).briefing(THU)
    assert out == ["Work:", "🚗 Car: 34 min (+6 traffic), 21 km"]


async def test_tool_and_template():
    s = svc(FakeDriving(), FakeTransit([trip((7, 42), (8, 31))]))
    server, names = create_commute_server(s)
    assert names == NAMES
    assert "Car: 34 min" in await s.now_text()
    text = render_template("briefing", {"commute": await s.briefing(THU)}, datetime(2026, 12, 10, 8, 0))
    assert "🚗 Car: 34 min" in text and "🚆 Train: 07:42" in text
