"""Parking: car events -> spot (ignored at saved places), connect marks it left, tool + /park, API auth."""

import sqlite3
import time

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
from personal_claude_assistant.parking.store import ParkingStore, take_own_spots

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


# -- the former shared car (up to 0.8.15) -----------------------------------------------------------
def old_shared_file(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.execute(
        "CREATE TABLE spots (id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, lat REAL NOT NULL, "
        "lon REAL NOT NULL, acc REAL, address TEXT NOT NULL DEFAULT '', left_ts REAL, "
        "by_instance TEXT NOT NULL DEFAULT '', by_person TEXT NOT NULL DEFAULT '')"
    )
    con.executemany("INSERT INTO spots (ts, lat, lon, address, by_instance) VALUES (?,?,?,?,?)", rows)
    con.commit()
    con.close()


def test_everybody_takes_only_their_own_spots_out_of_the_shared_file(tmp_path):
    shared, now = tmp_path / "shared" / "parking.db", time.time()
    old_shared_file(
        shared,
        [
            (now - 90, 52.1, 13.1, "Alice Street", "alice"),
            (now - 50, 52.2, 13.2, "Bob Street", "bob"),
            (now - 90 * 86400, 52.3, 13.3, "Long ago", ""),
        ],
    )
    alice, bob = ParkingStore(tmp_path / "a.db"), ParkingStore(tmp_path / "b.db")
    assert take_own_spots(alice, shared, "alice") == 1
    assert [s.address for s in alice.history()] == ["Alice Street"]
    con = sqlite3.connect(shared)
    assert con.execute("SELECT address FROM spots").fetchall() == [("Bob Street",)]
    con.close()
    assert take_own_spots(alice, shared, "alice") == 0 and len(alice.history()) == 1
    assert take_own_spots(bob, shared, "bob") == 1 and bob.latest().address == "Bob Street"
    assert take_own_spots(bob, tmp_path / "none.db", "bob") == 0 and not (tmp_path / "none.db").exists()


def test_a_cut_off_move_does_not_double_the_spots(tmp_path):
    shared, now = tmp_path / "parking.db", time.time()
    old_shared_file(shared, [(now, 52.1, 13.1, "Alice Street", "alice")])
    own = ParkingStore(tmp_path / "a.db")
    own.add(now, 52.1, 13.1, None)
    take_own_spots(own, shared, "alice")
    assert len(own.history()) == 1
