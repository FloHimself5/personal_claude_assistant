import base64
import json
from datetime import UTC, datetime

import httpx
import pytest
from fakes import Clock
from fastapi import FastAPI
from fastapi.testclient import TestClient

from personal_claude_assistant.board.store import KvStore
from personal_claude_assistant.config import LocationConfig, TransitConfig, WarningsConfig, ZoneConfig
from personal_claude_assistant.context.glance import format_glance
from personal_claude_assistant.location import api as loc_api
from personal_claude_assistant.location.api import check_basic, owntracks_router
from personal_claude_assistant.location.geocode import ReverseGeocoder
from personal_claude_assistant.location.owntracks import PayloadError, Point, Transition, Waypoint, parse
from personal_claude_assistant.location.service import LocationService
from personal_claude_assistant.location.setup import ensure_credentials, instructions
from personal_claude_assistant.location.store import LocationStore
from personal_claude_assistant.transit.client import Place
from personal_claude_assistant.transit.service import TransitService
from personal_claude_assistant.warnings.service import WarningsService

T0 = datetime(2026, 12, 10, 12, 0, tzinfo=UTC).timestamp()
HOME = (52.5200, 13.4050)
AWAY = (52.5000, 13.3000)  # ~7.5 km west
USER, PW = "phone", "s3cret-pass"


def loc(lat, lon, ts=T0, acc=10, **kw):
    return {"_type": "location", "lat": lat, "lon": lon, "tst": int(ts), "acc": acc, **kw}


@pytest.fixture
def clock():
    return Clock(T0)


@pytest.fixture
def svc(tmp_path, clock):
    cfg = LocationConfig(
        enabled=True, zones=[ZoneConfig(name="home", lat=HOME[0], lon=HOME[1], radius_m=150)]
    )
    s = LocationService(cfg, LocationStore(tmp_path / "s.db"), KvStore(tmp_path / "s.db"), now_fn=clock)
    yield s
    s.store.close()


def basic(user=USER, pw=PW) -> dict[str, str]:
    return {"Authorization": "Basic " + base64.b64encode(f"{user}:{pw}".encode()).decode()}


def client(svc, **kw) -> TestClient:
    app = FastAPI()
    app.include_router(owntracks_router(svc, USER, PW, **kw))
    return TestClient(app)


# --- auth + endpoint ---------------------------------------------------------------------------


def test_auth_good_bad_missing(svc):
    c = client(svc)
    r = c.post("/owntracks", json=loc(*AWAY), headers=basic())
    assert r.status_code == 200 and r.json() == []
    assert svc.store.count() == 1
    assert c.post("/owntracks", json=loc(*AWAY), headers=basic(pw="wrong")).status_code == 401
    assert c.post("/owntracks", json=loc(*AWAY), headers=basic(user="other")).status_code == 401
    r = c.post("/owntracks", json=loc(*AWAY))
    assert r.status_code == 401 and r.headers["www-authenticate"].startswith("Basic")
    assert c.post("/owntracks", json=loc(*AWAY), headers={"Authorization": "Basic !!!"}).status_code == 401
    assert c.post("/owntracks", json=loc(*AWAY), headers={"Authorization": "Bearer x"}).status_code == 401
    assert svc.store.count() == 1


def test_dashboard_cookie_not_needed_and_not_enough(svc):
    c = client(svc)
    c.cookies.set("dashboard_token", "anything")
    assert c.post("/owntracks", json=loc(*AWAY)).status_code == 401


def test_check_basic_compares_both_parts_in_constant_time(monkeypatch):
    calls = []
    real = loc_api.secrets.compare_digest

    def spy(a, b):
        calls.append((a, b))
        return real(a, b)

    monkeypatch.setattr(loc_api.secrets, "compare_digest", spy)
    header = basic(user="nope")["Authorization"]
    assert not check_basic(header, USER, PW)
    assert len(calls) == 2  # password still compared when the user is wrong
    assert not check_basic(basic()["Authorization"], USER, "")  # empty configured password never matches


def test_body_cap_invalid_json_and_rate_limit(svc, clock):
    c = client(svc, max_body=200, rate_per_minute=5, clock=clock)
    big = loc(*AWAY, junk="x" * 500)
    assert c.post("/owntracks", json=big, headers=basic()).status_code == 413
    bad = c.post("/owntracks", content=b"{not json", headers={**basic(), "Content-Type": "application/json"})
    assert bad.status_code == 400
    out_of_range = {"_type": "location", "lat": 999, "lon": 1, "tst": 1}
    assert c.post("/owntracks", json=out_of_range, headers=basic()).status_code == 400
    assert c.post("/owntracks", json={"_type": "lwt"}, headers=basic()).json() == []
    assert c.post("/owntracks", json=loc(*AWAY), headers=basic()).status_code == 200
    assert c.post("/owntracks", json=loc(*AWAY), headers=basic()).status_code == 429
    clock.t += 61
    assert c.post("/owntracks", json=loc(*AWAY), headers=basic()).status_code == 200


# --- parsing -----------------------------------------------------------------------------------


def test_parse_location_transition_waypoints():
    p = parse(loc(1.5, 2.5, acc=12, alt=40, vel=5, batt=80, conn="w", t="u", inregions=["Office"]))
    assert p == Point(T0 // 1, 1.5, 2.5, 12, 40, 5, 80, "wifi", "manual", ["Office"])
    t = parse({"_type": "transition", "event": "leave", "desc": " Gym ", "tst": 5, "lat": 1, "lon": 2})
    assert t == Transition(5, "leave", "Gym", 1.0, 2.0, None)
    assert parse({"_type": "waypoint", "desc": "Gym", "lat": 1, "lon": 2, "rad": 80, "tst": 1}) == [
        Waypoint("Gym", 1, 2, 80)
    ]
    wps = parse({"_type": "waypoints", "waypoints": [{"desc": "A", "lat": 1, "lon": 2, "rad": 50}]})
    assert wps == [Waypoint("A", 1, 2, 50)]
    assert parse({"_type": "card", "name": "x"}) is None
    for bad in (
        [],
        {"_type": "location", "lat": 1, "tst": 1},
        {"_type": "location", "lat": "1", "lon": 2, "tst": 1},
        {"_type": "location", "lat": True, "lon": 2, "tst": 1},
        {"_type": "location", "lat": 1, "lon": 2, "tst": 1, "inregions": "x"},
        {"_type": "transition", "event": "jump", "desc": "x", "tst": 1},
        {"_type": "transition", "event": "enter", "desc": "", "tst": 1},
    ):
        with pytest.raises(PayloadError):
            parse(bad)


# --- pause, pruning, zones ---------------------------------------------------------------------


async def test_pause_drops_points_until_resumed_or_expired(svc, clock):
    assert "until you resume" in svc.pause()
    assert await svc.ingest(parse(loc(*AWAY))) == "paused"
    assert svc.store.count() == 0
    svc.resume()
    assert await svc.ingest(parse(loc(*AWAY))) == "stored"
    svc.pause(2)
    assert await svc.ingest(parse(loc(*AWAY))) == "paused"
    clock.t += 2 * 3600 + 1
    assert await svc.ingest(parse(loc(*AWAY))) == "stored"
    assert svc.store.count() == 2


async def test_command(svc):
    assert "paused until" in await svc.command(None, "pause 1.5")
    assert "paused until" in await svc.command(None, "status")
    assert "resumed" in await svc.command(None, "resume")
    assert "Usage" in await svc.command(None, "pause soon")
    assert "Usage" in await svc.command(None, "bogus")


async def test_prune_keeps_history_days(svc, clock):
    await svc.ingest(parse(loc(*AWAY, ts=T0 - 8 * 86400)))
    await svc.ingest(parse(loc(*HOME, ts=T0 - 86400)))
    await svc.ingest(parse(loc(*AWAY, ts=T0)))
    assert svc.prune() >= 1
    assert svc.store.count() == 2
    assert svc.store.events_between(0, T0 - 7 * 86400) == []


async def test_zone_enter_leave_events_and_bus(svc, clock):
    seen = []
    svc.bus.subscribe(lambda e: seen.append((e.kind, e.zone)))
    await svc.ingest(parse(loc(*AWAY)))
    await svc.ingest(parse(loc(*HOME, ts=T0 + 60)))
    await svc.ingest(parse(loc(*HOME, ts=T0 + 120)))  # no duplicate
    await svc.ingest(parse(loc(*AWAY, ts=T0 + 180, acc=2000)))  # too inaccurate: no change
    await svc.ingest(parse(loc(*AWAY, ts=T0 + 240)))
    assert seen == [("arrived", "home"), ("left", "home")]
    # transitions from phone-defined regions
    await svc.ingest(parse({"_type": "transition", "event": "enter", "desc": "Gym", "tst": int(T0 + 300)}))
    await svc.ingest(parse({"_type": "transition", "event": "enter", "desc": "Gym", "tst": int(T0 + 310)}))
    assert seen[-1] == ("arrived", "Gym") and len(seen) == 3
    await svc.ingest(parse({"_type": "transition", "event": "leave", "desc": "Gym", "tst": int(T0 + 400)}))
    assert seen[-1] == ("left", "Gym")
    assert [e.kind for e in svc.store.events_between(0, T0 + 1000)] == ["arrived", "left", "arrived", "left"]


async def test_waypoints_become_zones_and_notify(tmp_path, clock):
    sent = []

    async def send(text):
        sent.append(text)

    cfg = LocationConfig(enabled=True, notify_zones=True)
    s = LocationService(
        cfg, LocationStore(tmp_path / "d.db"), KvStore(tmp_path / "d.db"), send=send, now_fn=clock
    )
    await s.ingest(parse({"_type": "waypoint", "desc": "Office", "lat": AWAY[0], "lon": AWAY[1], "rad": 100}))
    await s.ingest(parse(loc(*AWAY)))
    assert s.zone_label() == "Office"
    assert sent and "Arrived at Office" in sent[0]
    clock.t += 7 * 3600
    assert s.zone_label() is None  # stale
    s.store.close()


async def test_fresh_and_away_position(svc, clock):
    assert svc.away_position() is None
    await svc.ingest(parse(loc(*AWAY, acc=50)))
    assert svc.away_position() == AWAY
    clock.t += 16 * 60
    assert svc.away_position() is None and svc.fresh_position() is None
    await svc.ingest(parse(loc(*AWAY, ts=clock.t, acc=500)))
    assert svc.fresh_position() is None  # inaccurate
    await svc.ingest(parse(loc(*HOME, ts=clock.t, acc=20)))
    assert svc.fresh_position() == HOME and svc.away_position() is None  # at home


async def test_where_am_i_and_history(svc, clock):
    assert "No location" in await svc.where_am_i()

    class Geo:
        async def reverse(self, lat, lon):
            return "Main St, Mitte, Berlin"

    svc.geocoder = Geo()
    await svc.ingest(parse(loc(*AWAY, batt=55)))
    text = await svc.where_am_i()
    assert "near Main St" in text and "km from home" in text and "battery 55%" in text
    await svc.ingest(parse(loc(*HOME, ts=T0 + 60)))
    assert (await svc.where_am_i()).startswith("You are at home")
    day = datetime.fromtimestamp(T0, svc.tz).strftime("%Y-%m-%d")  # T0's local date, any time zone
    hist = svc.history(day)
    assert "2 point(s)" in hist and "arrived home" in hist
    assert "Error" in svc.history("someday")


# --- reverse geocoding -------------------------------------------------------------------------


async def test_nominatim_cache_rate_limit_and_user_agent():
    reqs: list[httpx.Request] = []

    def handler(req):
        reqs.append(req)
        return httpx.Response(200, json={"address": {"road": "Main St", "suburb": "Mitte", "city": "Berlin"}})

    clock = Clock(100.0)
    slept: list[float] = []

    async def sleep(s):
        slept.append(s)
        clock.t += s

    g = ReverseGeocoder(transport=httpx.MockTransport(handler), clock=clock, sleep=sleep)
    assert await g.reverse(52.52001, 13.40502) == "Main St, Mitte, Berlin"
    assert await g.reverse(52.52004, 13.40498) == "Main St, Mitte, Berlin"  # same ~100 m cell: cached
    assert len(reqs) == 1 and reqs[0].headers["user-agent"] == "personal-claude-assistant"
    clock.t += 0.3
    await g.reverse(48.1, 11.5)
    assert len(reqs) == 2 and slept and abs(slept[0] - 0.7) < 1e-9


async def test_nominatim_failure_returns_none_uncached():
    n = []

    def handler(req):
        n.append(1)
        return httpx.Response(503)

    async def sleep(s):
        pass

    g = ReverseGeocoder(transport=httpx.MockTransport(handler), sleep=sleep)
    assert await g.reverse(1, 2) is None
    assert await g.reverse(1, 2) is None
    assert len(n) == 2


# --- uses: transit, warnings, glance -----------------------------------------------------------


class FakeTransit:
    def __init__(self):
        self.origins: list[Place] = []
        self.nearby_calls: list[tuple[float, float]] = []

    async def locations(self, q, results=1):
        if q == "Home Street 1":
            return [Place("Home Street 1", None, *HOME, kind="location")]
        return [Place(q, "stop-" + q, 52.6, 13.5)]

    async def nearby(self, lat, lon, results=1):
        self.nearby_calls.append((lat, lon))
        return [Place(f"Stop near {lat:.2f}", f"n-{lat:.2f}", lat, lon)]

    async def journeys(self, origin, dest, **kw):
        self.origins.append(origin)
        return []

    async def departures(self, stop_id, limit=8):
        return []


async def test_transit_plans_from_current_position_when_fresh_and_away(svc, clock, tmp_path):
    api = FakeTransit()
    cfg = TransitConfig(enabled=True, home="Home Street 1")
    tr = TransitService(cfg, api, KvStore(tmp_path / "t.db"), here=svc.away_position)
    await tr.journey_text("Center")
    assert api.origins[-1].name == "Home Street 1"  # no location yet
    await svc.ingest(parse(loc(*AWAY, acc=30)))
    out = await tr.journey_text("Center")
    o = api.origins[-1]
    assert (o.lat, o.lon, o.kind) == (*AWAY, "location")
    assert o.as_param("from")["from.latitude"] == str(AWAY[0])
    assert "Current location" in out or "No connection" in out
    text = await tr.departures_text()
    assert api.nearby_calls[-1] == AWAY and "Stop near 52.50" in text
    clock.t += 20 * 60  # stale -> home again
    await tr.journey_text("Center")
    assert api.origins[-1].name == "Home Street 1"


async def test_warnings_prefer_fresh_position(tmp_path):
    async def locate():
        return (1.0, 2.0)

    pos = {"v": None}
    w = WarningsService(
        WarningsConfig(enabled=True), KvStore(tmp_path / "w.db"), locate, here=lambda: pos["v"]
    )
    assert await w.where() == (1.0, 2.0)
    pos["v"] = AWAY
    assert await w.where() == AWAY


def test_glance_place_token():
    now = datetime(2026, 12, 10, 12, 0)
    assert format_glance(now, [], [], "home") == "[glance: at home]"
    assert format_glance(now, [], []) is None


# --- setup CLI ---------------------------------------------------------------------------------


def test_setup_creates_credentials_once(tmp_path):
    env = tmp_path / ".env"
    env.write_text("DISCORD_TOKEN=x")
    user, pw, created = ensure_credentials(env)
    assert created and len(pw) >= 30 and (env.stat().st_mode & 0o777) == 0o600
    assert ensure_credentials(env) == (user, pw, False)
    assert env.read_text().startswith("DISCORD_TOKEN=x\n")
    text = instructions("https://host.example.ts.net", user, pw, True)
    assert "https://host.example.ts.net/owntracks" in text and "Always" in text and "Significant" in text
    assert "WARNING" in instructions("http://x", user, pw, True)
    assert json.dumps(text)  # plain text, printable


async def test_a_shared_display_never_starts_at_the_persons_position(svc, tmp_path):
    from mcp.types import CallToolRequestParams

    from personal_claude_assistant.transit.tools import create_kiosk_transit_server

    api = FakeTransit()
    cfg = TransitConfig(enabled=True, home="Home Street 1")
    tr = TransitService(cfg, api, KvStore(tmp_path / "t.db"), here=svc.away_position)
    await svc.ingest(parse(loc(*AWAY, acc=30)))
    call = create_kiosk_transit_server(tr)["instance"].get_request_handler("tools/call").handler
    await call(None, CallToolRequestParams(name="journey", arguments={"to": "Center"}))
    assert api.origins[-1].name == "Home Street 1"
    await call(None, CallToolRequestParams(name="departures", arguments={}))
    assert AWAY not in api.nearby_calls
    await tr.journey_text("Center")  # one's own directions still start where one is
    assert (api.origins[-1].lat, api.origins[-1].lon) == AWAY
