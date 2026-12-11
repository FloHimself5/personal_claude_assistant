"""Saved places (location_zones): set/confirm/remove, DB over config, placeholders, transit + warnings."""

import httpx
import pytest
from fakes import Clock
from test_location import AWAY, HOME, T0, FakeTransit, loc

from personal_claude_assistant.board.store import KvStore
from personal_claude_assistant.config import LocationConfig, TransitConfig, WarningsConfig, ZoneConfig
from personal_claude_assistant.location.geocode import ReverseGeocoder
from personal_claude_assistant.location.owntracks import Waypoint, parse
from personal_claude_assistant.location.service import LocationService
from personal_claude_assistant.location.store import LocationStore
from personal_claude_assistant.location.tools import NAMES, create_location_server
from personal_claude_assistant.transit.service import TransitService
from personal_claude_assistant.warnings.service import WarningsService

PLACEHOLDER = (51.0, 7.0)


class Choice:
    """Fake button prompt: records cards, answers with a fixed label."""

    def __init__(self, answer: str | None = "Save") -> None:
        self.answer = answer
        self.cards: list[tuple[str, list[str]]] = []

    async def __call__(self, text: str, options: list[str]) -> str | None:
        self.cards.append((text, options))
        return self.answer


class Geo:
    def __init__(self) -> None:
        self.searched: list[str] = []

    async def reverse(self, lat, lon):
        return "Main St, Mitte, Berlin"

    async def search(self, q):
        self.searched.append(q)
        return (*HOME, "Main St 1, Berlin") if q.startswith("Main") else None


def make(tmp_path, clock, zones=None) -> LocationService:
    zones = zones if zones is not None else [ZoneConfig(name="home", lat=51.0, lon=7.0, placeholder=True)]
    cfg = LocationConfig(enabled=True, zones=zones)
    db = tmp_path / "s.db"
    return LocationService(cfg, LocationStore(db), KvStore(db), Geo(), now_fn=clock)


@pytest.fixture
def clock():
    return Clock(T0)


@pytest.fixture
def svc(tmp_path, clock):
    s = make(tmp_path, clock)
    yield s
    s.store.close()


async def test_placeholder_counts_as_unset(svc):
    assert svc.home() is None and svc.zones() == []
    await svc.ingest(parse(loc(*PLACEHOLDER)))
    assert svc.current_zones() == set()  # no "arrived home" at the placeholder
    text = await svc.where_am_i()
    assert "No home saved yet" in text and "set my current location as home" in text
    z = svc.zones_text()
    assert "not set (config placeholder only)" in z and "Stored points" in z and "1," in z


async def test_set_home_from_fresh_position_confirms_and_saves(svc):
    await svc.ingest(parse(loc(*HOME, acc=20)))
    choose = Choice("Save")
    out = await svc.set_zone("home", choose, 120)
    assert "Saved place 'home'" in out
    card, options = choose.cards[0]
    assert options == ["Save", "Cancel"]
    assert "**home**" in card and "near Main St" in card and "120 m" in card and "placeholder" in card
    h = svc.home()
    assert (h.lat, h.lon, h.radius_m, h.source) == (*HOME, 120, "user")
    assert svc.current_zones() == {"home"}  # zone state refreshed right away
    assert (await svc.where_am_i()).startswith("You are at home")


async def test_set_refuses_stale_or_inaccurate_position(svc, clock):
    choose = Choice()
    assert "No position" in await svc.set_zone("home", choose)
    await svc.ingest(parse(loc(*HOME, acc=20)))
    clock.t += 16 * 60
    out = await svc.set_zone("home", choose)
    assert "too old" in out and "Publish" in out
    await svc.ingest(parse(loc(*HOME, ts=clock.t, acc=150)))
    out = await svc.set_zone("home", choose)
    assert "inaccurate" in out and "Publish" in out
    assert choose.cards == [] and svc.store.zones() == []


async def test_cancel_or_no_chat_does_not_save(svc):
    await svc.ingest(parse(loc(*HOME, acc=20)))
    assert "cancelled" in await svc.set_zone("home", Choice("Cancel"))
    assert "no answer" in await svc.set_zone("home", Choice(None))
    assert "Can't ask" in await svc.set_zone("home", None)
    assert svc.store.zones() == []


async def test_set_by_address_and_coordinates(svc):
    choose = Choice()
    assert "Saved" in await svc.set_zone("work", choose, address="Main St 1, Berlin")
    assert svc.geocoder.searched == ["Main St 1, Berlin"]
    assert "address 'Main St 1, Berlin'" in choose.cards[0][0]
    assert (svc.zone("work").lat, svc.zone("work").lon) == HOME
    assert "Could not find" in await svc.set_zone("gym", choose, address="Nowhere 9")
    assert "Saved" in await svc.set_zone("gym", choose, lat=AWAY[0], lon=AWAY[1])
    assert "Error" in await svc.set_zone("x", choose, lat=1.0)
    assert "Error" in await svc.set_zone("x", choose, radius_m=1)


async def test_replace_shows_distance_and_db_overrides_config(tmp_path, clock):
    s = make(tmp_path, clock, [ZoneConfig(name="home", lat=AWAY[0], lon=AWAY[1])])
    assert s.home().source == "config" and s.saved_home() is None
    choose = Choice()
    await s.set_zone("Home", choose, lat=HOME[0], lon=HOME[1])
    assert "Replaces the current home (config, moved 7.4 km)" in choose.cards[0][0]
    assert s.home().source == "user" and (s.home().lat, s.home().lon) == HOME
    assert [z.name for z in s.zones()] == ["Home"]  # config one hidden
    s.store.close()


async def test_remove_only_saved_zones(tmp_path, clock):
    s = make(tmp_path, clock, [ZoneConfig(name="home", lat=AWAY[0], lon=AWAY[1])])
    await s.ingest([Waypoint("gym", 52.0, 13.0, 100)])
    await s.set_zone("home", Choice(), lat=HOME[0], lon=HOME[1])
    assert "No saved place" in await s.remove_zone("work", Choice("Remove"))
    assert "OwnTracks" in await s.remove_zone("gym", Choice("Remove"))
    assert "Not removed" in await s.remove_zone("home", Choice("Cancel"))
    out = await s.remove_zone("home", Choice("Remove"))
    assert "Removed saved place 'home'" in out and "config 'home' applies again" in out
    assert s.home().source == "config"
    assert "config.yaml" in await s.remove_zone("home", Choice("Remove"))
    s.store.close()


async def test_zones_persist_across_restart(tmp_path, clock):
    s = make(tmp_path, clock)
    await s.set_zone("home", Choice(), lat=HOME[0], lon=HOME[1])
    s.store.close()
    s2 = make(tmp_path, clock)
    assert s2.saved_home() is not None and s2.home_position() == HOME
    s2.store.close()


async def test_command_zones_and_sethome(svc):
    assert "Saved places (zones)" in await svc.command(None, "zones")
    await svc.ingest(parse(loc(*HOME, acc=20)))
    assert "Can't ask" in await svc.command(None, "sethome")
    choose = Choice()
    svc.chooser = lambda channel, chat: choose

    class Msg:
        channel, chat_id = "discord", "1"

    assert "Saved place 'home' (radius 200 m)" in await svc.command(Msg(), "sethome 200")
    assert "Usage" in await svc.command(Msg(), "sethome big")
    assert "stored point(s)" in svc.status() and "saved places (zones): home" in svc.status()


def tool_handlers(svc, choose, monkeypatch):
    import personal_claude_assistant.location.tools as t

    captured = {}

    def fake_server(name, tools):
        captured.update({x.name: x.handler for x in tools})
        return {}

    monkeypatch.setattr(t, "create_sdk_mcp_server", fake_server)
    _, names = create_location_server(svc, choose)
    assert names == NAMES
    return captured


def text(result) -> str:
    return result["content"][0]["text"]


async def test_tools_set_list_remove(svc, monkeypatch):
    choose = Choice("Save")
    h = tool_handlers(svc, choose, monkeypatch)
    assert "mcp__location__location_remove_zone" in NAMES
    await svc.ingest(parse(loc(*HOME, acc=20)))
    out = text(await h["location_set_zone"]({"name": "home", "radius_m": 80}))
    assert "Saved place 'home' (radius 80 m)" in out
    assert "home — radius 80 m, saved by you" in text(await h["location_zones"]({}))
    choose.answer = "Remove"
    assert "Removed" in text(await h["location_remove_zone"]({"name": "home"}))
    assert svc.store.zones() == []
    no_ui = tool_handlers(svc, None, monkeypatch)
    assert "Can't ask" in text(await no_ui["location_set_zone"]({"name": "home"}))


async def test_transit_uses_saved_home_and_zone_check(svc, clock, tmp_path):
    api = FakeTransit()
    tr = TransitService(
        TransitConfig(enabled=True, home="Home Street 1"),
        api,
        KvStore(tmp_path / "t.db"),
        here=svc.away_position,
        home_pos=svc.home_position,
    )
    await tr.journey_text("Center")
    assert api.origins[-1].name == "Home Street 1"  # nothing saved: transit.home text
    await svc.set_zone("home", Choice(), lat=AWAY[0], lon=AWAY[1])
    await svc.ingest(parse(loc(*AWAY, acc=20)))  # at the saved home -> not "away"
    assert svc.away_position() is None
    await tr.journey_text("Center")
    o = api.origins[-1]
    assert (o.name, o.lat, o.lon, o.kind) == ("Home", *AWAY, "location")


async def test_warnings_fall_back_to_saved_home(svc, clock, tmp_path):
    async def locate():
        return (1.0, 2.0)

    kv = KvStore(tmp_path / "w.db")
    w = WarningsService(WarningsConfig(enabled=True), kv, locate, here=svc.warn_position)
    assert await w.where() == (1.0, 2.0)
    await svc.set_zone("home", Choice(), lat=HOME[0], lon=HOME[1])
    assert await w.where() == HOME
    await svc.ingest(parse(loc(*AWAY, ts=clock.t, acc=20)))
    assert await w.where() == AWAY  # fresh position wins
    clock.t += 3600
    assert await w.where() == HOME


async def test_nominatim_search():
    def handler(req):
        assert req.url.path == "/search" and req.url.params["q"] == "Main St 1"
        hit = {"lat": "52.52", "lon": "13.405", "display_name": "Main St 1, Berlin"}
        return httpx.Response(200, json=[hit])

    async def sleep(s):
        pass

    g = ReverseGeocoder(transport=httpx.MockTransport(handler), sleep=sleep)
    assert await g.search("Main St 1") == (52.52, 13.405, "Main St 1, Berlin")
    none = httpx.MockTransport(lambda r: httpx.Response(200, json=[]))
    empty = ReverseGeocoder(transport=none, sleep=sleep)
    assert await empty.search("nothing") is None
    assert await empty.search("  ") is None
