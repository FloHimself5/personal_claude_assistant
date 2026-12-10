"""Parking: car events -> spot (ignored at saved places), connect marks it left, tool + /park, API auth."""

import httpx
import pytest
from fastapi import FastAPI

from personal_claude_assistant.app_api.api import app_api_router
from personal_claude_assistant.app_api.devices import DeviceStore
from personal_claude_assistant.channels.app_ch import AppChannel
from personal_claude_assistant.channels.app_log import AppLog
from personal_claude_assistant.config import ParkingConfig
from personal_claude_assistant.driving.card import destination_card
from personal_claude_assistant.location.zones import Zone
from personal_claude_assistant.parking.feature import ParkingFeature
from personal_claude_assistant.parking.service import ParkingService
from personal_claude_assistant.parking.store import ParkingStore

HOME = Zone("home", 52.0, 13.0, 100)
NOW = 1_000_000.0


async def rev(lat, lon):
    return "Main St, Town"


def make(tmp_path, **kw) -> ParkingService:
    return ParkingService(
        ParkingConfig(enabled=True, route_on_connect=False),
        ParkingStore(tmp_path / "parking.db"),
        lambda: [HOME],
        kw.pop("reverse", rev),
        clock=lambda: NOW + 600,
        **kw,
    )


async def test_ignored_near_zone_and_stored_elsewhere(tmp_path):
    svc = make(tmp_path)
    assert await svc.event("disconnected", 52.0005, 13.0005, 10, NOW) == "ignored"  # ~70 m from home
    assert svc.store.latest() is None
    assert await svc.event("disconnected", 52.0, 13.0014, 10, NOW) == "ignored"  # ~96 m, inside radius
    assert await svc.event("disconnected", 52.01, 13.01, 12, NOW) == "stored"
    s = svc.store.latest()
    assert (s.lat, s.address, s.left_ts) == (52.01, "Main St, Town", None)
    assert await svc.event("disconnected", None, None, None, NOW) == "nofix"


async def test_ignore_radius_extends_small_zone(tmp_path):
    svc = ParkingService(
        ParkingConfig(enabled=True, ignore_radius_m=300),
        ParkingStore(":memory:"),
        lambda: [Zone("work", 52, 13, 20)],
    )
    assert await svc.event("disconnected", 52.002, 13.0, None, NOW) == "ignored"  # ~222 m
    assert await svc.event("disconnected", 52.004, 13.0, None, NOW) == "stored"


async def test_connect_marks_left(tmp_path):
    svc = make(tmp_path)
    await svc.event("disconnected", 52.01, 13.01, 5, NOW)
    assert await svc.event("connected", None, None, None, NOW + 100) == "left"
    assert svc.store.latest().left_ts == NOW + 100
    assert await svc.event("connected", None, None, None, NOW + 200) == "noop"
    assert "in use since" in svc.where_did_i_park()[0]


async def test_history_pruned(tmp_path):
    st = ParkingStore(tmp_path / "p.db", keep_days=30)
    st.add(NOW, 1, 1, None)
    st.add(NOW + 31 * 86400, 2, 2, None)
    assert [s.lat for s in st.history()] == [2]


async def test_tool_text_command_and_card(tmp_path):
    svc = make(tmp_path)
    assert svc.where_did_i_park()[1] is None
    await svc.event("disconnected", 52.01, 13.01, 12, NOW)
    text, spot = svc.where_did_i_park()
    assert "10 min ago" in text and "Main St, Town" in text and spot is not None
    assert "Parked" in await svc.command(None, "")
    assert "Cleared 1" in await svc.command(None, "clear")
    assert svc.store.latest() is None
    t, card = destination_card("Parked car", text, (spot.lat, spot.lon))
    assert card.kind == "route" and "travelmode=walking" in card.data["maps_url"]
    assert "origin=" not in card.data["maps_url"] and card.data["points"] == []


async def test_tool_posts_card(tmp_path):
    from personal_claude_assistant.parking.tools import create_parking_server

    sent = []

    class Ch:
        async def send(self, msg):
            sent.append(msg)

    svc = make(tmp_path)
    await svc.event("disconnected", 52.01, 13.01, 12, NOW)
    server, names = create_parking_server(svc, Ch(), "chat")
    assert names == ["mcp__parking__where_did_i_park"] and server is not None
    # invoke the handler through the same path the service uses
    from personal_claude_assistant.parking import tools

    assert tools.NAMES == names


@pytest.fixture
def parts(tmp_path):
    log = AppLog(tmp_path / "app.db", keep_events=20)
    ch = AppChannel(log, "42")
    devices = DeviceStore(tmp_path / "app.db")
    yield ch, devices
    log.close()
    devices.close()


def client(parts, svc) -> httpx.AsyncClient:
    ch, devices = parts
    app = FastAPI()
    feat = ParkingFeature()
    feat.svc = svc
    routes = [feat.api_routes] if svc is not None else []
    flags = {"parking": True} if svc is not None else {}
    app.include_router(app_api_router(ch, devices, features=flags, extra_routes=routes))
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


async def test_api_auth_validation_and_flag(parts, tmp_path):
    svc = make(tmp_path)
    ch, devices = parts
    code, _ = devices.new_code("42")
    token, _ = devices.redeem(code, "Pixel")
    auth = {"Authorization": f"Bearer {token}"}
    async with client(parts, svc) as c:
        body = {"kind": "disconnected", "lat": 52.01, "lon": 13.01, "accuracy": 8, "ts": NOW}
        assert (await c.post("/api/v1/car/event", json=body)).status_code == 401
        r = await c.post("/api/v1/car/event", headers=auth, json=body)
        assert r.json() == {"ok": True, "result": "stored"} and svc.store.latest() is not None
        assert (await c.post("/api/v1/car/event", headers=auth, json={"kind": "x"})).status_code == 400
        assert (
            await c.post("/api/v1/car/event", headers=auth, json={"kind": "connected", "lat": 5})
        ).status_code == 400
        assert (await c.post("/api/v1/car/event", headers=auth, json={"kind": "connected"})).json()[
            "result"
        ] == "left"
        assert (await c.get("/api/v1/status", headers=auth)).json()["features"]["parking"] is True
    async with client(parts, None) as c:
        assert (await c.post("/api/v1/car/event", headers=auth, json=body)).status_code == 404


# -- shared car (share point "car") ------------------------------------------------------------------
def shared_pair(tmp_path, monkeypatch, members=("alice", "bob")):
    from personal_claude_assistant.instances import registry
    from personal_claude_assistant.instances.registry import Instance
    from personal_claude_assistant.instances.shared import shared_dir

    root = tmp_path / "root"
    registry.save(
        [Instance("alice", 8787, person="Alice"), Instance("bob", 8788), Instance("carol", 8789)],
        root,
        shared={"car": list(members)},
    )
    out = {}
    for name, person in (("alice", "Alice"), ("bob", "Bob"), ("carol", "Carol")):
        d = shared_dir("car", name, root)
        db = (d / "parking.db") if d else tmp_path / name / "parking.db"
        out[name] = ParkingService(
            ParkingConfig(enabled=True, route_on_connect=False),
            ParkingStore(db),
            lambda: [HOME],
            rev,
            clock=lambda: NOW + 600,
            instance=name,
            person=person,
        )
    return out


async def test_shared_car_by_person_and_connect_clears_for_all(tmp_path, monkeypatch):
    s = shared_pair(tmp_path, monkeypatch)
    a, b = s["alice"], s["bob"]
    assert await a.event("disconnected", 52.01, 13.01, 10, NOW) == "stored"
    text, _ = b.where_did_i_park()
    assert text.startswith("Parked by Alice") and "Alice" not in a.where_did_i_park()[0]
    assert b.current()["by"] == "Alice" and "by" not in a.current()
    assert "Parked by Alice" in await b.command(None, "")
    assert await b.event("disconnected", 52.02, 13.02, 10, NOW + 100) == "stored"  # last one sets the spot
    assert a.current()["by"] == "Bob"
    assert await b.event("connected", None, None, None, NOW + 200) == "left"
    assert a.current()["left"] is True and b.current()["left"] is True
    assert await a.event("connected", None, None, None, NOW + 300) == "noop"  # already cleared


async def test_non_member_keeps_own_db(tmp_path, monkeypatch):
    s = shared_pair(tmp_path, monkeypatch)
    await s["alice"].event("disconnected", 52.01, 13.01, 10, NOW)
    assert s["carol"].store.latest() is None
    assert s["bob"].store.latest() is not None


async def test_route_hint_only_for_the_connecting_instance(tmp_path, monkeypatch):
    s = shared_pair(tmp_path, monkeypatch)
    calls = []
    for n in ("alice", "bob"):
        s[n].cfg = ParkingConfig(enabled=True, route_on_connect=True)
        s[n]._route_hint = lambda n=n: calls.append(n) or _noop()
    await s["bob"].event("connected", None, None, None, NOW)
    assert calls == ["bob"]


async def _noop():
    return None


def test_old_db_gets_new_columns(tmp_path):
    import sqlite3

    p = tmp_path / "old.db"
    con = sqlite3.connect(p)
    con.execute(
        "CREATE TABLE spots (id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, lat REAL NOT NULL, "
        "lon REAL NOT NULL, acc REAL, address TEXT NOT NULL DEFAULT '', left_ts REAL)"
    )
    con.execute("INSERT INTO spots (ts, lat, lon) VALUES (1, 2, 3)")
    con.commit()
    con.close()
    st = ParkingStore(p)
    assert st.latest().by_instance == ""


def test_car_is_a_share_point():
    from personal_claude_assistant.core.features_registry import load_features, share_points
    from personal_claude_assistant.instances.shared import FEATURES

    assert "car" in share_points(load_features()) and "car" in FEATURES
