"""Nobody's location reaches another person: no route, tool, command or prompt of one instance returns where
the other person is, whether they are home, or when they arrive; what older versions stored is deleted."""

import re
import sqlite3
from types import SimpleNamespace

import pytest
import yaml
from fakes import DtClock
from fastapi import APIRouter, FastAPI
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient
from mcp.types import CallToolRequestParams
from test_app_boot import MORE_ROUTES, _no_real_claude, home, http_routes, running_app  # noqa: F401

from personal_claude_assistant.config import UsConfig
from personal_claude_assistant.core.feature import ApiDeps
from personal_claude_assistant.instances import registry
from personal_claude_assistant.plugs.feature import everyone_away
from personal_claude_assistant.us.feature import UsFeature
from personal_claude_assistant.us.store import UsStore

MARKS = ("BOBSTATE", "BOBSTREET", "9876543210123", "51.98765", "2031-02-03")
"""Planted for Bob: state word, address, ETA, coordinate, time. None may show up at Alice's."""


def plant_presence(db_path) -> None:
    """What a version up to 0.8.15 writes for Bob (it may still run next to a new one)."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db_path)
    con.execute(
        "CREATE TABLE IF NOT EXISTS presence (owner TEXT PRIMARY KEY, visible_to TEXT NOT NULL, "
        "state TEXT NOT NULL, eta_min INTEGER, updated_at TEXT NOT NULL, paused_until TEXT)"
    )
    con.execute(
        "INSERT OR REPLACE INTO presence VALUES "
        "('bob', 'both', 'BOBSTATE', 9876543210123, '2031-02-03T10:00:00+00:00', NULL)"
    )
    con.commit()
    con.close()


def plant_parking(db_path) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db_path)
    con.execute(
        "CREATE TABLE spots (id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, lat REAL NOT NULL, "
        "lon REAL NOT NULL, acc REAL, address TEXT NOT NULL DEFAULT '', left_ts REAL, "
        "by_instance TEXT NOT NULL DEFAULT '', by_person TEXT NOT NULL DEFAULT '')"
    )
    con.execute(
        "INSERT INTO spots (ts, lat, lon, address, by_instance, by_person) "
        "VALUES (4000000000, 51.98765, 6.5, 'BOBSTREET 1', 'bob', 'Bob')"
    )
    con.commit()
    con.close()


async def test_no_route_tool_or_command_tells_where_the_partner_is(home, monkeypatch):  # noqa: F811
    root = home.parents[1]
    both = ["alice", "bob"]
    registry.save(
        registry.load(root),
        root,
        shared={"us": both, "car": both, "messages": both, "kitchen": both, "mealplan": both},
    )
    cfg = yaml.safe_load((home / "config.yaml").read_text())
    for name in MORE_ROUTES:
        cfg[name] = {**(cfg.get(name) or {}), "enabled": True}
    cfg["us"] = {"presence": {"share": True, "partner_zone": "x"}}
    cfg["smarthome"]["auto"] = {"enabled": True}
    (home / "config.yaml").write_text(yaml.safe_dump(cfg))
    us_db = root / "shared" / "us" / "us.db"
    plant_presence(us_db)
    plant_parking(root / "shared" / "car" / "parking.db")

    def offline(*_a, **_k):
        raise OSError("offline test")

    monkeypatch.setattr("socket.getaddrinfo", offline)
    async with running_app(monkeypatch) as (app, _client, code):
        asgi = ASGITransport(app=app.dash_server.config.app, raise_app_exceptions=False)
        c = AsyncClient(transport=asgi, base_url="http://t")
        plant_presence(us_db)  # Bob's older instance writes again
        token = (await c.post("/api/v1/pair", json={"code": code, "device_name": "phone"})).json()["token"]
        auth = {"Authorization": f"Bearer {token}"}
        paths = sorted(p for m, p in http_routes(app.dash_server.config.app) if m == "GET")
        read = 0
        for path in paths:
            if path.endswith(("/events", "/stream", "/apk")):  # endless, or the app file
                continue
            r = await c.get(re.sub(r"\{[^}]+\}", "bob", path), headers=auth)
            read += r.status_code == 200
            assert not [m for m in MARKS if m in r.text], path
        assert read > 60

        assert not [t for t in app.agent._server_tools if "presence" in t]
        assert "presence" not in app.router.commands
        servers = {**app.agent._servers, **app.turn_servers("app:owner1")[0]}
        assert {"us", "parking", "location", "messages", "home"} <= set(servers)
        for name in ("us", "parking", "location", "messages"):  # "home" would look for a bridge
            inst = servers[name]["instance"]
            tools = (await inst.get_request_handler("tools/list").handler(None, None)).tools
            assert tools
            call = inst.get_request_handler("tools/call").handler
            for tool in tools:
                for args in ({}, {"action": "list"}):
                    out = await call(None, CallToolRequestParams(name=tool.name, arguments=args))
                    assert not [m for m in MARKS if m in repr(out)], tool.name
        # a shared display: anybody in the room may ask, so departures and journeys start at home
        app.transit.here = lambda: (51.5, 6.5)
        kiosk = app.agent._options(None, "p", None, session_key="app:kiosk:7").mcp_servers["transit"]
        own = app.agent._options(None, "p", None, session_key="app:owner1").mcp_servers["transit"]
        assert kiosk is app.agent.kiosk_servers["transit"] and own is not kiosk
        msg = SimpleNamespace(
            channel="app", chat_id="owner1", user_id="owner1", text="", session_key="app:owner1"
        )
        for cmd in ("us", "park", "location"):
            out = await app.router.commands[cmd](msg, "")
            assert not [m for m in MARKS if m in str(out)], cmd


def test_presence_rows_of_older_versions_are_deleted_at_the_start(tmp_path):
    path = tmp_path / "us.db"
    plant_presence(path)
    st = UsStore(path, "alice")
    con = sqlite3.connect(path)
    assert con.execute("SELECT count(*) FROM presence").fetchone() == (0,)  # everybody's, the table stays
    con.close()
    st.close()
    fresh = UsStore(tmp_path / "new.db", "alice")
    assert not fresh._db.execute("SELECT 1 FROM sqlite_master WHERE name='presence'").fetchall()
    fresh.close()


def test_old_apps_get_a_harmless_answer(tmp_path):
    f = UsFeature()
    f.svc = SimpleNamespace(now=DtClock(None))
    r = APIRouter()
    f.api_routes(r, ApiDeps(auth=lambda: None))
    app = FastAPI()
    app.include_router(r)
    c = TestClient(app)
    answers = [
        c.get("/us/presence"),
        c.post("/us/presence/share", json={"on": True}),
        c.post("/us/presence/pause", json={"hours": 2}),
        c.post("/us/presence/resume"),
    ]
    for a in answers:
        assert a.status_code == 200
        assert a.json()["share"] is False and a.json()["partner"] is None and a.json()["me"]["state"] == "off"
        assert "location" not in a.json()  # with it, 0.8.13 and newer offer a switch that does nothing


def test_old_config_with_presence_settings_still_loads():
    cfg = UsConfig.model_validate(
        {"remind_hour": 9, "presence": {"share": True, "stale_hours": 3, "partner_zone": "x"}}
    )
    assert cfg.remind_hour == 9 and not hasattr(cfg, "presence")


@pytest.mark.parametrize(("partner", "expected"), [(None, True), ("bob", False)])
def test_plugs_never_guess_that_a_partner_is_out(partner, expected):
    away = SimpleNamespace(fresh=lambda: object(), at_home=lambda p: False)
    assert everyone_away(away, SimpleNamespace(partner=partner)) is expected
    assert everyone_away(away, None) is True
