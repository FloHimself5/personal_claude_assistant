"""Feeds for the app's widgets: commute snapshot, latest message, parking spot, briefing top items."""

from datetime import UTC, datetime
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI

from personal_claude_assistant.app_api.api import app_api_router
from personal_claude_assistant.app_api.devices import DeviceStore
from personal_claude_assistant.channels.app_ch import AppChannel
from personal_claude_assistant.channels.app_log import AppLog
from personal_claude_assistant.commute.service import CommuteService
from personal_claude_assistant.config import CommuteConfig, ParkingConfig, RoutinesConfig
from personal_claude_assistant.messages.service import MessageService
from personal_claude_assistant.messages.store import MessageStore
from personal_claude_assistant.parking.feature import ParkingFeature
from personal_claude_assistant.parking.service import ParkingService
from personal_claude_assistant.parking.store import ParkingStore
from personal_claude_assistant.routines.compose import top_items
from personal_claude_assistant.routines.service import RoutineService

BRIEFING = """**Good morning**
**What matters today**
1. **Dentist 11:00**: leave by 10:12, U2 +4 min
2. Pay rent (overdue)
3. Answer Bob's message
4. Fourth is cut

Weather: sunny
"""


def test_top_items_parse_and_cap():
    assert top_items(BRIEFING) == [
        "Dentist 11:00: leave by 10:12, U2 +4 min",
        "Pay rent (overdue)",
        "Answer Bob's message",
    ]
    assert top_items("**Good morning**\nNothing numbered") == []
    assert top_items("1. a\n2. b") == []  # no "What matters" heading


def test_briefing_today_keeps_only_today():
    kv: dict[str, str] = {}
    now = [datetime(2026, 12, 10, 8, 0)]
    ns = SimpleNamespace(
        cfg=RoutinesConfig(),
        base_ctx=SimpleNamespace(kv=SimpleNamespace(get=kv.get, set=kv.__setitem__)),
        _now=lambda: now[0],
    )
    ns.briefing_time = lambda n: RoutineService.briefing_time(ns, n)
    ns._remember_top = lambda text, n: RoutineService._remember_top(ns, text, n)
    assert RoutineService.briefing_today(ns) == {"items": [], "at": None, "next_at": "08:00"}
    ns._remember_top(BRIEFING, now[0])
    got = RoutineService.briefing_today(ns)
    assert len(got["items"]) == 3 and got["at"].startswith("2026-12-10T08:00")
    now[0] = datetime(2026, 12, 12, 7, 0)  # a Saturday: yesterday's items are gone, weekend time
    assert RoutineService.briefing_today(ns) == {"items": [], "at": None, "next_at": "10:00"}


class Drive:
    async def drive_time(self, dest, origin, arrive):
        route = SimpleNamespace(travel_s=34 * 60, delay_s=6 * 60, length_m=41_400)
        return "", SimpleNamespace(route=route, leave_by="07:50")


class Transit:
    def __init__(self):
        ride = SimpleNamespace(line="S6", delay_min=2)
        j = SimpleNamespace(
            cancelled=False,
            departure=datetime(2026, 12, 10, 7, 42, tzinfo=UTC),
            arrival=datetime(2026, 12, 10, 8, 31, tzinfo=UTC),
            rides=[ride, ride],
            first_ride=ride,
        )
        gone = SimpleNamespace(cancelled=True, departure=None, arrival=None, rides=[], first_ride=None)
        self.client = SimpleNamespace(journeys=self._journeys)
        self.js = [j, gone]

    async def _journeys(self, *a, **k):
        return self.js

    async def origin(self):
        return (1, 1)

    async def resolve(self, text):
        return (2, 2)

    def _now(self):
        return datetime(2026, 12, 10, 7, 0, tzinfo=UTC)


def commute(**kw) -> CommuteService:
    cfg = CommuteConfig(enabled=True, destination="Office", **kw)
    return CommuteService(cfg, Drive(), Transit(), "UTC")


async def test_commute_snapshot_is_structured():
    svc = commute(arrive_by="09:00")
    svc._now = lambda: datetime(2026, 12, 10, 7, 0, tzinfo=UTC)  # a Thursday
    s = await svc.snapshot()
    assert s["active"] and s["until"] == "09:00" and s["label"] == "Work"
    assert s["car"] == {"minutes": 34, "traffic_min": 6, "km": 41, "leave_by": "07:50"}
    assert s["trains"] == [
        {"dep": "07:42", "arr": "08:31", "line": "S6", "changes": 1, "delay_min": 2, "minutes": 49}
    ]
    assert s["recommendation"].startswith("Recommendation:")


async def test_commute_snapshot_idle_outside_window():
    svc = commute()
    svc._now = lambda: datetime(2026, 12, 12, 7, 0, tzinfo=UTC)  # Saturday
    s = await svc.snapshot()
    assert not s["active"] and s["car"] is None and s["trains"] == [] and s["until"] == "10:00"
    svc._now = lambda: datetime(2026, 12, 10, 10, 30, tzinfo=UTC)  # after 10:00
    assert not (await svc.snapshot())["active"]


def test_latest_message_and_read_flag(tmp_path):
    db = tmp_path / "m.db"
    members = {"alice": "Alice", "bob": "Robert"}
    a = MessageService(MessageStore(db), "alice", members)
    b = MessageService(MessageStore(db), "bob", members)
    assert b.latest() == {"message": None}
    m = a.store.add("alice", "bob", "Dinner at 7? " + "x" * 200)
    assert b.latest() == {"message": None}  # not delivered yet
    b.store.mark_delivered(m.id)
    got = b.latest()["message"]
    assert got["person"] == "Alice" and got["unread"] and len(got["text"]) <= 121
    assert a.latest() == {"message": None}  # own sent messages don't count
    b.store.mark_read(m.id)
    assert not b.latest()["message"]["unread"]


NOW = 1_000_000.0


def parking(tmp_path) -> ParkingService:
    return ParkingService(
        ParkingConfig(enabled=True), ParkingStore(tmp_path / "p.db"), clock=lambda: NOW + 7200
    )


async def test_parking_current_walk_minutes(tmp_path):
    svc = parking(tmp_path)
    assert svc.current() is None
    await svc.event("disconnected", 52.0, 13.0, 5, NOW)
    s = svc.current()
    assert s["walk_min"] is None and not s["left"] and "travelmode=walking" in s["maps_url"]
    s = svc.current((52.0, 13.0054))  # ~370 m straight -> ~6 min
    assert s["walk_min"] == 6 and s["ts"] == NOW


@pytest.fixture
def parts(tmp_path):
    log = AppLog(tmp_path / "app.db", keep_events=20)
    ch = AppChannel(log, "42")
    devices = DeviceStore(tmp_path / "app.db")
    code, _ = devices.new_code("42")
    token, _ = devices.redeem(code, "Pixel")
    yield ch, devices, {"Authorization": f"Bearer {token}"}
    log.close()
    devices.close()


def client(parts, **kw) -> httpx.AsyncClient:
    ch, devices, _ = parts
    app = FastAPI()
    if (park := kw.pop("parking", None)) is not None:  # the parking feature contributes its routes
        feat = ParkingFeature()
        feat.svc, feat.location = park, kw.get("location")
        kw["extra_routes"] = [feat.api_routes]
    app.include_router(app_api_router(ch, devices, **kw))
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


async def test_endpoints_are_404_when_off(parts):
    auth = parts[2]
    async with client(parts) as c:
        for path in ("/commute", "/messages/latest", "/briefing/today"):
            assert (await c.get("/api/v1" + path)).status_code == 401
            assert (await c.get("/api/v1" + path, headers=auth)).status_code == 404
        feats = (await c.get("/api/v1/status", headers=auth)).json()["features"]
        assert not (feats["commute"] or feats["messages"] or feats["briefing"])


async def test_commute_endpoint_caches_five_minutes(parts):
    calls = []
    clock = [1000.0]

    class Svc:
        async def snapshot(self):
            calls.append(1)
            return {"active": True, "n": len(calls)}

    auth = parts[2]
    async with client(parts, commute=Svc(), wall=lambda: clock[0]) as c:
        assert (await c.get("/api/v1/commute", headers=auth)).json()["n"] == 1
        clock[0] += 200
        assert (await c.get("/api/v1/commute", headers=auth)).json()["n"] == 1
        clock[0] += 200
        assert (await c.get("/api/v1/commute", headers=auth)).json()["n"] == 2
        assert (await c.get("/api/v1/commute?refresh=1", headers=auth)).json()["n"] == 3


async def test_messages_briefing_and_parking_endpoints(parts, tmp_path):
    auth = parts[2]
    db = tmp_path / "m.db"
    me = MessageService(MessageStore(db), "bob", {"alice": "Alice", "bob": "Bob"})
    m = me.store.add("alice", "bob", "Hi")
    me.store.mark_delivered(m.id)
    park = parking(tmp_path)
    await park.event("disconnected", 52.0, 13.0, 5, NOW)
    loc = SimpleNamespace(fresh_position=lambda: (52.0, 13.0054))
    brief = lambda: {"items": ["a"], "at": None, "next_at": "08:00"}  # noqa: E731
    async with client(parts, messages=me, briefing=brief, parking=park, location=loc) as c:
        got = (await c.get("/api/v1/messages/latest", headers=auth)).json()["message"]
        assert got["person"] == "Alice" and got["unread"]
        assert (await c.get("/api/v1/briefing/today", headers=auth)).json()["items"] == ["a"]
        assert (await c.get("/api/v1/car/parking", headers=auth)).json()["spot"]["walk_min"] == 6
        assert (await c.get("/api/v1/messages", headers=auth)).status_code == 200  # history route intact
    async with client(parts, parking=ParkingService(ParkingConfig(), ParkingStore(":memory:"))) as c:
        assert (await c.get("/api/v1/car/parking", headers=auth)).json() == {"spot": None}
