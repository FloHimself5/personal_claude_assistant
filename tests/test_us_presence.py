"""Coarse presence between two instances (C63): states, ETA, pause, staleness, bus event, privacy."""

import json
import re
import sqlite3
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from fakes import DtClock as Clock
from fastapi import FastAPI
from fastapi.testclient import TestClient

from personal_claude_assistant.board.store import KvStore
from personal_claude_assistant.config import LocationConfig, UsConfig, UsPresenceConfig, ZoneConfig
from personal_claude_assistant.core import events as core_events
from personal_claude_assistant.core.feature import ApiDeps
from personal_claude_assistant.location.owntracks import Point
from personal_claude_assistant.location.service import LocationService
from personal_claude_assistant.location.store import LocationStore
from personal_claude_assistant.us.feature import UsFeature
from personal_claude_assistant.us.presence import Presence, PresenceChanged, label, parse_duration, round_eta
from personal_claude_assistant.us.service import UsService
from personal_claude_assistant.us.store import PrivateStore, UsStore

NOW = datetime(2026, 12, 10, 17, 0, tzinfo=UTC)
HOME = (52.5200, 13.4050)
PARTNER = (52.5300, 13.4500)
OFFICE = (52.5000, 13.3000)  # ~7.5 km west of home
PLACE = "Grandma Office Tower"


class Pair:
    """Alex and Sam: one shared us.db, each with an own location service on a shared clock."""

    def __init__(self, tmp_path, share=(True, True), **cfg) -> None:
        self.clock = Clock(NOW)
        self.bus = core_events.EventBus()
        self.events: list[PresenceChanged] = []
        self.bus.subscribe(PresenceChanged, self.events.append)
        self.loc: dict[str, LocationService] = {}
        self.p: dict[str, Presence] = {}
        names = {"alex": "Alex", "sam": "Sam"}
        for me, on in zip(names, share, strict=True):
            lc = LocationConfig(
                enabled=True,
                zones=[
                    ZoneConfig(name="home", lat=HOME[0], lon=HOME[1], radius_m=150),
                    ZoneConfig(name=PLACE, lat=OFFICE[0], lon=OFFICE[1], radius_m=200),
                    ZoneConfig(name="sams", lat=PARTNER[0], lon=PARTNER[1], radius_m=150),
                ],
            )
            db = tmp_path / me / "state.db"
            self.loc[me] = LocationService(
                lc, LocationStore(db), KvStore(db), now_fn=lambda: self.clock.now.timestamp()
            )
            other = next(n for n in names if n != me)
            pc = UsPresenceConfig(share=on, **cfg)
            self.p[me] = Presence(
                UsStore(tmp_path / "shared" / "us.db", me), me, other, pc, self.loc[me], None,
                self.clock, self.bus, names,
            )  # fmt: skip

    async def at(self, who: str, lat: float, lon: float, minutes_ago: float = 0, vel: int | None = None):
        ts = (self.clock.now - timedelta(minutes=minutes_ago)).timestamp()
        await self.loc[who].ingest(Point(ts, lat, lon, acc=10, vel=vel))


@pytest.fixture
def pair(tmp_path):
    return Pair(tmp_path)


def _towards(frm, to, f):
    return frm[0] + (to[0] - frm[0]) * f, frm[1] + (to[1] - frm[1]) * f


def test_helpers():
    assert round_eta(18.2) == 20 and round_eta(1) == 5 and round_eta(22.4) == 20 and round_eta(23) == 25
    assert label("on_the_way", 20) == "on the way · ~20 min"
    assert label("home") == "home" and label("paused", None, "de") == "pausiert" and label("x") == "unknown"
    assert parse_duration("2h") == 2 and parse_duration("30m") == 0.5 and parse_duration("1d") == 24
    assert parse_duration("") is None and parse_duration("1,5") == 1.5
    with pytest.raises(ValueError):
        parse_duration("soon")
    assert "us.presence_changed" in core_events.TOPICS


async def test_home_away_on_the_way_with_eta(pair):
    await pair.at("alex", *HOME)
    assert await pair.p["alex"].update() == "home"
    assert pair.p["sam"].view()["state"] == "home"
    await pair.at("alex", *OFFICE)
    assert await pair.p["alex"].update() == "away"
    assert pair.p["sam"].view()["state"] == "away"
    # driving home: 10 min ago at the office, now 40 % of the way
    pair.clock.now += timedelta(minutes=30)
    await pair.at("alex", *OFFICE, minutes_ago=10)
    await pair.at("alex", *_towards(OFFICE, HOME, 0.4), vel=35)
    assert await pair.p["alex"].update() == "on_the_way"
    v = pair.p["sam"].view()
    assert v["state"] == "on_the_way" and v["eta_min"] % 5 == 0 and 10 <= v["eta_min"] <= 25
    assert pair.p["sam"].partner_line() == f"Alex: on the way · ~{v['eta_min']} min"
    kinds = [(e.person, e.state, e.mine) for e in pair.events]
    assert kinds == [("alex", "home", True), ("alex", "away", True), ("alex", "on_the_way", True)]


async def test_moving_but_not_towards_home_has_no_eta(pair):
    away = (52.40, 13.20)
    await pair.at("alex", *_towards(OFFICE, away, 0.0), minutes_ago=10)
    await pair.at("alex", *_towards(OFFICE, away, 0.3), vel=40)
    assert await pair.p["alex"].update() == "on_the_way"
    assert pair.p["sam"].view()["eta_min"] is None


async def test_eta_to_partner_zone_and_driving_route(tmp_path):
    pair = Pair(tmp_path, partner_zone="sams")
    calls = []

    class Client:
        async def route(self, start, end):
            calls.append((start, end))
            return SimpleNamespace(travel_s=17 * 60)

    pair.p["alex"].driving = SimpleNamespace(client=Client())
    await pair.at("alex", *OFFICE, minutes_ago=10)
    await pair.at("alex", *_towards(OFFICE, PARTNER, 0.4), vel=35)
    await pair.p["alex"].update()
    v = pair.p["sam"].view()
    assert (v["state"], v["eta_min"]) == ("on_the_way", 15)
    await pair.p["alex"].update(force=True)
    assert len(calls) == 1  # throttled


async def test_stale_shows_unknown_and_heartbeat_keeps_it_fresh(pair):
    await pair.at("alex", *HOME)
    await pair.p["alex"].update()
    pair.clock.now += timedelta(minutes=30)
    await pair.p["alex"].update()  # still home (zone): heartbeat rewrite
    pair.clock.now += timedelta(hours=1, minutes=45)
    assert pair.p["sam"].view()["state"] == "home"
    pair.clock.now += timedelta(minutes=30)
    assert pair.p["sam"].view()["state"] == "unknown"


async def test_pause_shows_paused_then_resumes(pair):
    await pair.at("alex", *OFFICE)
    await pair.p["alex"].update()
    text = await pair.p["alex"].command(None, "pause 2h")
    assert "paused" in text and "Sam" in text
    assert pair.p["sam"].view()["state"] == "paused"
    pair.clock.now += timedelta(hours=3)  # pause ran out, nothing new yet
    assert pair.p["sam"].view()["state"] == "unknown"
    await pair.at("alex", *HOME)
    await pair.p["alex"].update()
    assert pair.p["sam"].view()["state"] == "home"
    await pair.p["alex"].command(None, "pause")
    pair.clock.now += timedelta(days=3)
    assert pair.p["sam"].view()["state"] == "paused"  # until resumed: not stale
    await pair.p["alex"].command(None, "resume")
    assert pair.p["sam"].view()["state"] == "home"
    assert "Sam: " in await pair.p["alex"].command(None, "status")


async def test_opt_in_off_writes_nothing(tmp_path):
    pair = Pair(tmp_path, share=(False, True))
    await pair.at("alex", *HOME)
    assert await pair.p["alex"].update() is None
    assert pair.p["sam"].view()["state"] == "unknown"
    assert pair.p["alex"].api()["me"]["state"] == "off"
    await pair.at("sam", *HOME)
    await pair.p["sam"].update()
    assert pair.p["alex"].view()["state"] == "home"  # still sees the partner


def _own(pair, tmp_path, me: str, config: bool) -> Presence:
    """`me`'s presence as after a (re)start, with the choice in the own private db."""
    old = pair.p[me]
    private = PrivateStore(tmp_path / me / "us_private.db")
    cfg = UsPresenceConfig(share=config)
    pair.p[me] = Presence(
        old.store, me, old.partner, cfg, pair.loc[me], None, pair.clock, pair.bus, old.names, private
    )
    return pair.p[me]


async def test_the_person_switches_sharing_on_and_off(tmp_path):
    pair = Pair(tmp_path, share=(False, False))
    p = _own(pair, tmp_path, "alex", False)
    await pair.at("alex", *HOME)
    await p.update()
    assert pair.p["sam"].view()["state"] == "unknown" and not p.share  # off by default
    assert "home" in await p.command(None, "on")
    assert pair.p["sam"].view()["state"] == "home"
    await p.pause(2)
    await p.set_share(False)
    db = sqlite3.connect(tmp_path / "shared" / "us.db")
    assert db.execute("SELECT COUNT(*) FROM presence").fetchone()[0] == 0  # removed, not only hidden
    assert _own(pair, tmp_path, "alex", False).share is False
    await p.set_share(True)
    assert p.mine()["paused"] is False  # an old pause does not come back
    assert _own(pair, tmp_path, "alex", False).share is True  # survives a restart


async def test_off_removes_the_state_also_when_the_choice_cannot_be_saved(tmp_path, monkeypatch):
    pair = Pair(tmp_path)
    p = _own(pair, tmp_path, "alex", True)
    await pair.at("alex", *HOME)
    assert await p.update() == "home"

    def full(*_a) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(p.private, "set_setting", full)
    with pytest.raises(OSError):
        await p.set_share(False)
    assert pair.p["sam"].view()["state"] == "unknown" and not p.share


async def test_a_stop_before_the_removal_is_made_good_by_the_next_start(tmp_path, monkeypatch):
    pair = Pair(tmp_path)
    p = _own(pair, tmp_path, "alex", True)
    await pair.at("alex", *HOME)
    await p.update()
    p.private.set_setting("presence_share", "0")  # killed right after the choice was written
    again = _own(pair, tmp_path, "alex", True)
    await again.tick()
    assert pair.p["sam"].view()["state"] == "unknown" and not again.share


async def test_config_opt_in_is_taken_over_once_and_never_switches_on_again(tmp_path):
    pair = Pair(tmp_path)
    p = _own(pair, tmp_path, "alex", True)
    assert p.share  # an existing opt-in keeps working
    await p.set_share(False)
    assert not _own(pair, tmp_path, "alex", True).share  # her "off" wins over the config
    assert not _own(pair, tmp_path, "sam", False).share
    assert not _own(pair, tmp_path, "sam", True).share  # somebody edits the config later: nothing happens


async def test_switching_off_during_a_route_lookup_writes_nothing(pair):
    p = pair.p["alex"]

    class Client:
        async def route(self, start, end):
            await p.set_share(False)
            return SimpleNamespace(travel_s=17 * 60)

    p.driving = SimpleNamespace(client=Client())
    await pair.at("alex", *OFFICE, minutes_ago=10)
    await pair.at("alex", *_towards(OFFICE, HOME, 0.4), vel=35)
    assert await p.update() is None
    assert pair.p["sam"].store.presence("alex") is None


async def test_partner_change_is_published(pair):
    await pair.at("sam", *HOME)
    await pair.p["sam"].update()
    assert await pair.p["alex"].watch_partner() is False  # first look: baseline
    await pair.at("sam", *OFFICE)
    await pair.p["sam"].update()
    assert await pair.p["alex"].watch_partner() is True
    assert pair.events[-1] == PresenceChanged("sam", "away", None, False)
    assert pair.events[-1].topic == "us.presence_changed"


def test_store_rejects_anything_but_the_enum(tmp_path):
    s = UsStore(tmp_path / "us.db", "alex")
    for bad in ("at " + PLACE, "52.5,13.4", "office"):
        with pytest.raises(ValueError):
            s.put_presence(bad, None, NOW)
    with pytest.raises(ValueError):
        s.put_presence("home", 10, NOW)
    with pytest.raises(ValueError):
        s.put_presence("paused", None, NOW, PLACE)


async def test_privacy_no_coordinates_or_places_cross(pair, tmp_path):
    for lat, lon, ago, vel in ((*OFFICE, 10, None), (*_towards(OFFICE, HOME, 0.4), 0, 35)):
        await pair.at("alex", lat, lon, ago, vel)
    await pair.p["alex"].update()
    await pair.at("sam", *PARTNER)
    await pair.p["sam"].update()
    db = sqlite3.connect(tmp_path / "shared" / "us.db")
    rows = db.execute("SELECT * FROM presence").fetchall()
    dump = json.dumps(rows) + json.dumps(pair.p["sam"].api()) + json.dumps(pair.p["alex"].api())
    dump += pair.p["sam"].status() + pair.p["alex"].status()
    assert rows and not re.search(r"\d+\.\d{3,}", dump), dump  # no coordinates
    for word in (PLACE, "Grandma", "sams", "lat", "lon"):
        assert word not in dump
    assert {c[1] for c in db.execute("PRAGMA table_info(presence)")} == {
        "owner",
        "visible_to",
        "state",
        "eta_min",
        "updated_at",
        "paused_until",
    }


async def test_api_routes_and_command(tmp_path):
    pair = Pair(tmp_path)
    cfg = UsConfig(presence=UsPresenceConfig(share=True))
    svc = UsService(
        pair.p["alex"].store, PrivateStore(tmp_path / "alex" / "p.db"), "alex",
        {"alex": "Alex", "sam": "Sam"},
        None, cfg, None, None, None, pair.clock,
    )  # fmt: skip
    svc.presence = pair.p["alex"]
    f = UsFeature()
    f.svc = svc
    assert set(f.commands()) == {"us", "presence"}
    app = FastAPI()
    from fastapi import APIRouter

    r = APIRouter()
    f.api_routes(r, ApiDeps(auth=lambda: None))
    app.include_router(r)
    c = TestClient(app)
    await pair.at("sam", *HOME)
    await pair.p["sam"].update()
    body = c.get("/us/presence").json()
    assert body["partner"]["name"] == "Sam" and body["partner"]["state"] == "home" and body["share"] is True
    body = c.post("/us/presence/pause", json={"hours": 1}).json()
    assert body["me"]["paused"] is True and body["me"]["paused_until"]
    assert pair.p["sam"].view()["state"] == "paused"
    body = c.post("/us/presence/resume").json()
    assert body["me"]["paused"] is False
    assert c.post("/us/presence/pause", json={"hours": "x"}).status_code == 400
    assert c.post("/us/presence/share", json={"on": "yes"}).status_code == 400
    body = c.post("/us/presence/share", json={"on": False}).json()
    assert body["share"] is False and body["me"]["state"] == "off" and body["location"] is True
    assert pair.p["sam"].view()["state"] == "unknown"
    assert c.post("/us/presence/share", json={"on": True}).json()["share"] is True
    await pair.at("alex", *HOME)
    await svc.tick()
    assert pair.p["sam"].view()["state"] == "home"
    assert "Presence: Sam: home" in svc.status()
