"""Hue smart home: client (fake bridge via MockTransport), model, fuzzy targets, colors, /light, tools,
/api/v1/home. No network."""

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from fakes import Clock, FakeChannel
from fastapi import FastAPI

from personal_claude_assistant.app_api.api import app_api_router
from personal_claude_assistant.app_api.devices import DeviceStore
from personal_claude_assistant.channels.app_ch import AppChannel
from personal_claude_assistant.channels.app_log import AppLog
from personal_claude_assistant.core.interfaces import IncomingMessage
from personal_claude_assistant.smarthome.commands import light_command, run_light, status_card
from personal_claude_assistant.smarthome.hue import (
    HueClient,
    HueCredentials,
    HueError,
    discover_nupnp,
    load_credentials,
    redact,
)
from personal_claude_assistant.smarthome.model import build_home, home_json
from personal_claude_assistant.smarthome.service import (
    HomeService,
    action_body,
    norm,
    parse_color,
    parse_ct,
    resolve,
    rgb_to_xy,
)
from personal_claude_assistant.smarthome.tools import HOME_PROMPT, create_home_server, home_tools

KEY = "secret-app-key-123"
CREDS = HueCredentials(KEY, "client-key-456")


def light(lid: str, name: str, on: bool, bri: float, color: bool = True) -> dict[str, Any]:
    d: dict[str, Any] = {
        "id": lid,
        "type": "light",
        "metadata": {"name": name},
        "on": {"on": on},
        "dimming": {"brightness": bri},
        "color_temperature": {
            "mirek": None,
            "mirek_valid": False,
            "mirek_schema": {"mirek_minimum": 153, "mirek_maximum": 454},
        },
        "owner": {"rid": "dev-" + lid, "rtype": "device"},
    }
    if color:
        d["color"] = {"xy": {"x": 0.3, "y": 0.3}}
    return d


def resources() -> dict[str, list[dict[str, Any]]]:
    return {
        "light": [
            light("l1", "Lamp One", True, 80.0),
            light("l2", "Lamp Two", False, 0.0, color=False),
            light("l3", "Floor Spot", False, 50.0),
        ],
        "device": [
            {"id": "dev-l1", "services": [{"rid": "l1", "rtype": "light"}]},
            {"id": "dev-l2", "services": [{"rid": "l2", "rtype": "light"}]},
            {"id": "dev-l3", "services": [{"rid": "l3", "rtype": "light"}]},
        ],
        "room": [
            {
                "id": "r1",
                "metadata": {"name": "Raum Über"},
                "children": [{"rid": "dev-l1", "rtype": "device"}, {"rid": "dev-l2", "rtype": "device"}],
                "services": [{"rid": "g1", "rtype": "grouped_light"}],
            }
        ],
        "zone": [
            {
                "id": "z1",
                "metadata": {"name": "Corner Zone"},
                "children": [{"rid": "l1", "rtype": "light"}],
                "services": [{"rid": "g2", "rtype": "grouped_light"}],
            }
        ],
        "grouped_light": [
            {
                "id": "g1",
                "owner": {"rid": "r1", "rtype": "room"},
                "on": {"on": True},
                "dimming": {"brightness": 40.0},
            },
            {
                "id": "g2",
                "owner": {"rid": "z1", "rtype": "zone"},
                "on": {"on": True},
                "dimming": {"brightness": 80.0},
            },
            {"id": "g0", "owner": {"rid": "home", "rtype": "bridge_home"}, "on": {"on": True}},
        ],
        "scene": [
            {
                "id": "s1",
                "metadata": {"name": "Relax"},
                "group": {"rid": "r1", "rtype": "room"},
                "status": {"active": "static"},
            },
            {
                "id": "s2",
                "metadata": {"name": "Bright"},
                "group": {"rid": "r1", "rtype": "room"},
                "status": {"active": "inactive"},
            },
            {
                "id": "s3",
                "metadata": {"name": "Bright"},
                "group": {"rid": "z1", "rtype": "zone"},
                "status": {"active": "inactive"},
            },
        ],
    }


class FakeBridge:
    def __init__(self) -> None:
        self.res = resources()
        self.puts: list[tuple[str, dict[str, Any]]] = []
        self.gets = 0
        self.fail = False
        self.status = 200
        self.keys: set[str] = set()

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.keys.add(request.headers.get("hue-application-key", ""))
        if self.fail:
            raise httpx.ConnectError("boom " + KEY)
        if self.status != 200:
            return httpx.Response(
                self.status, json={"errors": [{"description": f"bad key {KEY}"}], "data": []}
            )
        parts = request.url.path.split("/")  # /clip/v2/resource/<kind>[/<id>]
        kind = parts[4]
        if request.method == "GET":
            self.gets += 1
            return httpx.Response(200, json={"errors": [], "data": self.res.get(kind, [])})
        body = json.loads(request.content)
        self.puts.append((f"{kind}/{parts[5]}", body))
        for d in self.res.get(kind, []):
            if d["id"] == parts[5] and "on" in body:
                d["on"] = body["on"]
        return httpx.Response(200, json={"errors": [], "data": [{"rid": parts[5], "rtype": kind}]})


@pytest.fixture
def bridge() -> FakeBridge:
    return FakeBridge()


@pytest.fixture
def svc(bridge) -> HomeService:
    return HomeService(
        HueClient(CREDS, "bridge.test", transport=httpx.MockTransport(bridge.handler), discover=None)
    )


# --- client ---------------------------------------------------------------------------------------


def test_load_credentials(tmp_path: Path):
    p = tmp_path / "c.json"
    assert load_credentials(p) is None
    p.write_text('{"username": "u", "clientkey": "k"}')
    assert load_credentials(p) == HueCredentials("u", "k")
    p.write_text("[]")
    assert load_credentials(p) is None
    assert redact("x u y", ["u", ""]) == "x *** y"


async def test_cache_ttl_and_invalidate_on_put(bridge):
    clock = Clock(100.0)
    c = HueClient(
        CREDS, "bridge.test", transport=httpx.MockTransport(bridge.handler), clock=clock, discover=None
    )
    await c.resources()
    n = bridge.gets
    await c.resources()
    assert bridge.gets == n  # cached
    clock.t += 31
    await c.resources()
    assert bridge.gets == 2 * n
    await c.put("light", "l1", {"on": {"on": False}})
    await c.resources()
    assert bridge.gets == 3 * n
    assert bridge.keys == {KEY}
    with pytest.raises(HueError):
        await c.put("light", "../x", {})


async def test_errors_are_redacted(bridge, caplog):
    c = HueClient(CREDS, "bridge.test", transport=httpx.MockTransport(bridge.handler), discover=None)
    bridge.fail = True
    with pytest.raises(HueError) as e:
        await c.resources(force=True)
    assert KEY not in str(e.value)
    bridge.fail, bridge.status = False, 400
    with pytest.raises(HueError) as e:
        await c.put("light", "l1", {})
    assert KEY not in str(e.value) and "***" in str(e.value)
    bridge.status = 403
    with pytest.raises(HueError, match="not authorized"):
        await c.put("light", "l1", {})
    assert KEY not in caplog.text


async def test_discovery_used_when_no_host_and_retried_after_failure(bridge):
    calls = []

    async def discover():
        calls.append(1)
        return "found.test" if len(calls) > 1 else None

    c = HueClient(CREDS, None, transport=httpx.MockTransport(bridge.handler), discover=discover)
    with pytest.raises(HueError, match="not found"):
        await c.resources()
    await c.resources()
    assert await c.host() == "found.test" and len(calls) == 2


async def test_requests_side_by_side_share_one_bridge_search(bridge, caplog):
    """Loading all resources sends six requests at once; each used to start its own search."""
    import asyncio

    calls = []
    answer: list[str | None] = [None, "found.test", "found.test"]

    async def discover():
        calls.append(1)
        await asyncio.sleep(0.01)  # a real search takes a moment, so the requests overlap
        return answer[len(calls) - 1]

    c = HueClient(CREDS, None, transport=httpx.MockTransport(bridge.handler), discover=discover)
    with pytest.raises(HueError, match="not found"):
        await c.resources()
    await asyncio.sleep(0.02)
    assert len(calls) == 1  # nothing found: asked once, not once per request
    with caplog.at_level("INFO"):
        assert set(await c.resources()) and len(calls) == 2
    assert caplog.text.count("discovered bridge") == 1
    # a caller that gives up does not end the search for the one still waiting
    c._host = None
    first, second = asyncio.ensure_future(c.host()), asyncio.ensure_future(c.host())
    await asyncio.sleep(0)
    first.cancel()
    assert await second == "found.test" and len(calls) == 3
    # closing ends a search that is still running
    c._host = None
    waiting = asyncio.ensure_future(c.host())
    await asyncio.sleep(0)
    await c.aclose()
    with pytest.raises(asyncio.CancelledError):
        await waiting
    assert c._search is None


async def test_nupnp_parses_first_bridge():
    t = httpx.MockTransport(
        lambda r: httpx.Response(200, json=[{"id": "x", "internalipaddress": "10.0.0.9"}])
    )
    assert await discover_nupnp(transport=t) == "10.0.0.9"
    bad = httpx.MockTransport(lambda r: httpx.Response(500))
    assert await discover_nupnp(transport=bad) is None


AVAHI_OUT = (
    "+;eth0;IPv6;Hue Bridge - A1B2C3;_hue._tcp;local\n"
    "+;eth0;IPv4;Hue Bridge - A1B2C3;_hue._tcp;local\n"
    '=;eth0;IPv6;Hue Bridge - A1B2C3;_hue._tcp;local;bridge.local;fe80::1;443;"modelid=BSB002"\n'
    '=;eth0;IPv4;Hue Bridge - A1B2C3;_hue._tcp;local;bridge.local;10.0.0.9;443;"modelid=BSB002"\n'
)


async def test_avahi_discovery_on_linux():
    from personal_claude_assistant.smarthome.hue import AVAHI_BROWSE, discover_avahi, parse_avahi

    assert parse_avahi(AVAHI_OUT) == "10.0.0.9"  # the IPv4 row, not the link-local IPv6 one
    assert parse_avahi("") is None and parse_avahi("+;eth0;IPv4;x;_hue._tcp;local\n") is None
    ran = []

    async def run(cmd, timeout):
        ran.append(cmd)
        return AVAHI_OUT

    assert await discover_avahi(which=lambda t: "/usr/bin/" + t, run=run) == "10.0.0.9"
    assert ran == [AVAHI_BROWSE] and "--terminate" in AVAHI_BROWSE
    assert await discover_avahi(which=lambda t: None, run=run) is None and len(ran) == 1  # tool missing


async def test_mdns_discovery_picks_the_tool_per_os(monkeypatch):
    from personal_claude_assistant.smarthome import hue

    async def avahi(timeout=3.0):
        return "10.0.0.9"

    monkeypatch.setattr(hue, "discover_avahi", avahi)
    monkeypatch.setattr(hue.shutil, "which", lambda t: None)
    assert await hue.discover_mdns(platform="linux") == "10.0.0.9"
    assert await hue.discover_mdns(platform="darwin") is None  # no dns-sd
    assert await hue.discover_mdns(platform="win32") is None


# --- model / helpers ------------------------------------------------------------------------------


def test_build_home():
    home = build_home(resources())
    assert [g.name for g in home.groups] == ["Raum Über", "Corner Zone"]  # rooms first
    room = home.groups[0]
    assert room.lights == ["l1", "l2"] and room.on and room.brightness == 40
    assert home.lights["l1"].room == "r1" and home.lights["l3"].room == ""
    assert home.all is not None and home.all.grouped_light == "g0"
    assert [s.name for s in home.scenes_of("r1") if s.active] == ["Relax"]
    j = home_json(home)
    assert j["groups"][0]["lights"][1] == {
        "id": "l2", "name": "Lamp Two", "on": False, "brightness": 0, "dimmable": True,
        "color": False, "color_temperature": True,
    }  # fmt: skip
    assert [lt["id"] for lt in j["other_lights"]] == ["l3"] and j["any_on"]


def test_resolve_fuzzy():
    home = build_home(resources())
    assert norm("Raum Über") == "raum ueber"
    t = resolve(home, "raum über")
    assert t and t.rtype == "grouped_light" and t.rid == "g1"
    assert resolve(home, "raum ueber").rid == "g1"
    assert resolve(home, "Raum").rid == "g1"  # prefix
    assert resolve(home, "lamp one").rid == "l1"
    assert resolve(home, "lamp tow").rid == "l2"  # typo
    assert resolve(home, "alle").rid == "g0"
    assert resolve(home, "nothing like it") is None


def test_colors_and_ct():
    x, y = rgb_to_xy(255, 0, 0)
    assert x > 0.6 and y < 0.35
    assert parse_color("Rot") == parse_color("red") == parse_color("#ff0000")
    assert parse_color("warm") == (None, 454)
    assert parse_color("kaltweiß")[1] == 175
    with pytest.raises(ValueError):
        parse_color("plaid")
    assert (
        parse_ct(2700) == 370
        and parse_ct("6500K") == 154
        and parse_ct(300) == 300
        and parse_ct("warm") == 454
    )
    with pytest.raises(ValueError):
        parse_ct("red")


def test_action_body():
    assert action_body(on=True) == {"on": {"on": True}}
    assert action_body(brightness=0) == {"on": {"on": False}}
    assert action_body(brightness=150) == {"dimming": {"brightness": 100.0}, "on": {"on": True}}
    b = action_body(mirek=600, mirek_range=(153, 454))
    assert b == {"color_temperature": {"mirek": 454}, "on": {"on": True}}
    assert action_body() == {}


# --- service --------------------------------------------------------------------------------------


async def test_set_and_scene(svc, bridge):
    assert await svc.set("raum über", on=False) == "Raum Über: off."
    assert bridge.puts[-1] == ("grouped_light/g1", {"on": {"on": False}})
    assert await svc.set("lamp one", brightness=30, color="blau") == "Lamp One: on 30% blau."
    path, body = bridge.puts[-1]
    assert path == "light/l1" and body["dimming"] == {"brightness": 30.0} and "xy" in body["color"]
    assert await svc.set("lamp two", color="red") == "Lamp Two can't show colors."
    assert await svc.set("lamp two", ct=2700) == "Lamp Two: on 2700 K."
    assert await svc.set("zzz qqq", on=True) == "No light, room or zone matches 'zzz qqq'."
    assert "Unknown color" in await svc.set("lamp one", color="plaid")
    assert await svc.set("floor spot") == "Floor Spot: on."  # toggle
    assert await svc.scene("relax") == "Scene Relax in Raum Über on."
    assert bridge.puts[-1] == ("scene/s1", {"recall": {"action": "active"}})
    assert "several rooms" in await svc.scene("bright")
    assert await svc.scene("bright", "corner") == "Scene Bright in Corner Zone on."
    assert await svc.scene("nope") == "No scene 'nope'."


async def test_hue_down_gives_sentence(svc, bridge):
    bridge.fail = True
    assert await svc.set("all", on=False) == "Hue bridge unreachable"
    assert await svc.status_text() == "Hue bridge unreachable"


async def test_names_from_cache(svc):
    assert svc.names() == []
    await svc.home()
    assert ("Relax", "Relax (scene)") in svc.names()


# --- /light ---------------------------------------------------------------------------------------


async def test_run_light_parsing(svc, bridge):
    assert await run_light(svc, "off") == "all lights: off."
    assert bridge.puts[-1] == ("grouped_light/g0", {"on": {"on": False}})
    assert await run_light(svc, "an lamp one") == "Lamp One: on."
    assert await run_light(svc, "lamp one aus") == "Lamp One: off."
    assert await run_light(svc, "50% raum") == "Raum Über: on 50%."
    assert await run_light(svc, "raum 20") == "Raum Über: on 20%."
    assert await run_light(svc, "warm corner") == "Corner Zone: on warm."
    assert await run_light(svc, "relax") == "Scene Relax in Raum Über on."
    assert await run_light(svc, "bright corner zone") == "Scene Bright in Corner Zone on."
    assert (await run_light(svc, "frobnicate")).startswith("No scene, color or command")


async def test_light_command_status_card(svc):
    ch = FakeChannel()
    handle = light_command(svc, {"fake": ch})
    msg = IncomingMessage("fake", "c1", "u", "/light", message_id="m1")
    assert await handle(msg, "") == ""
    out = ch.sent[0]
    assert out.card is not None and out.card.title == "Lights" and "Lamp One: on 80%" in out.text
    keys = [b.key for b in out.card.buttons]
    assert "say:/light off Raum Über" in keys and keys[-1] == "say:/light off"
    assert await handle(msg, "help") and await handle(msg, "off") == "all lights: off."


def test_status_card_all_off():
    res = resources()
    for lt in res["light"]:
        lt["on"] = {"on": False}
    card = status_card(build_home(res))
    assert card.buttons[-1].key == "say:/light on" and card.subtitle == "0 of 3 on"


# --- tools ----------------------------------------------------------------------------------------


async def test_tools(svc, bridge):
    _, names = create_home_server(svc)
    assert names == ["mcp__home__home_status", "mcp__home__light_set", "mcp__home__scene_activate"]
    t = {x.name: x.handler for x in home_tools(svc)}

    async def text(name: str, args: dict) -> str:
        return (await t[name](args))["content"][0]["text"]

    status = await text("home_status", {})
    assert "Raum Über (room): on 40%" in status and "Scenes — Raum Über: Bright, Relax" in status
    assert await text("light_set", {"target": "lamp one", "on": "aus"}) == "Lamp One: off."
    assert await text("light_set", {"target": "corner", "brightness": "60%", "ct": "neutral"}) == (
        "Corner Zone: on 60% 4000 K."
    )
    assert await text("scene_activate", {"name": "bright", "room": "raum"}) == "Scene Bright in Raum Über on."
    assert HOME_PROMPT.startswith("## Smart home")


# --- app API --------------------------------------------------------------------------------------


@pytest.fixture
def api(tmp_path, svc):
    clock = Clock(100.0)
    log = AppLog(tmp_path / "app.db", keep_events=20, clock=clock)
    ch = AppChannel(log, "42", clock=clock)
    devices = DeviceStore(tmp_path / "app.db", clock=clock)
    code, _ = devices.new_code("42")
    token, _ = devices.redeem(code, "Phone")

    def client(home=svc) -> httpx.AsyncClient:
        app = FastAPI()
        app.include_router(app_api_router(ch, devices, clock=clock, wall=clock, home=home))
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")

    yield client, {"Authorization": f"Bearer {token}"}
    log.close()
    devices.close()


async def test_api_home(api, bridge):
    client, auth = api
    async with client() as c:
        assert (await c.get("/api/v1/home")).status_code == 401
        st = (await c.get("/api/v1/status", headers=auth)).json()
        assert st["features"]["home"] is True
        r = await c.get("/api/v1/home?refresh=1", headers=auth)
        assert r.status_code == 200 and r.json()["groups"][0]["grouped_light"] == "g1"
        r = await c.post(
            "/api/v1/home",
            headers=auth,
            json={"action": "light", "type": "grouped_light", "id": "g1", "on": False},
        )
        assert r.status_code == 200 and r.json()["text"] == "Raum Über: off." and "groups" in r.json()["home"]
        r = await c.post(
            "/api/v1/home",
            headers=auth,
            json={"action": "light", "id": "l1", "brightness": 10, "color": "warm"},
        )
        assert r.json()["text"] == "Lamp One: on 10% warm."
        r = await c.post("/api/v1/home", headers=auth, json={"action": "scene", "id": "s1"})
        assert r.json()["text"] == "Scene Relax in Raum Über on."
        assert bridge.puts[-1] == ("scene/s1", {"recall": {"action": "active"}})
        bad = [
            ({"action": "light", "id": "nope"}, 404),
            ({"action": "scene", "id": "nope"}, 404),
            ({"action": "dance", "id": "l1"}, 400),
            ({"action": "light"}, 400),
            ({"action": "light", "id": "l1", "on": "yes"}, 400),
            ({"action": "light", "id": "l1", "color": "plaid"}, 400),
            ({"action": "light", "type": "room", "id": "r1"}, 400),
        ]
        for body, code in bad:
            assert (await c.post("/api/v1/home", headers=auth, json=body)).status_code == code, body
        bridge.fail = True
        assert (await c.get("/api/v1/home?refresh=1", headers=auth)).status_code == 502
    async with client(home=None) as c:
        assert (await c.get("/api/v1/status", headers=auth)).json()["features"]["home"] is False
        assert (await c.get("/api/v1/home", headers=auth)).status_code == 404


def _set_floor_spot(bridge: FakeBridge, on: bool) -> None:
    for d in bridge.res["light"]:
        if d["metadata"]["name"] == "Floor Spot":
            d["on"] = {"on": on}


async def test_status_is_fresh_and_toggle_sees_outside_changes(svc, bridge):
    """Regression: a light switched on outside Jarvis within the cache TTL must not read as off."""
    _set_floor_spot(bridge, False)
    await svc.home()  # fills the 30 s cache
    _set_floor_spot(bridge, True)  # switched on in the Hue app, bypassing our PUTs
    assert "Floor Spot: on" in await svc.status_text()
    _set_floor_spot(bridge, False)
    await svc.home()
    _set_floor_spot(bridge, True)
    assert await svc.set("floor spot") == "Floor Spot: off."  # toggle used a fresh read
    n = len(bridge.puts)
    assert await svc.set("floor spot", on=False) == "Floor Spot: off."
    assert len(bridge.puts) == n + 1  # explicit off is always sent


async def test_hue_mdns_without_tools_returns_none(monkeypatch):
    from personal_claude_assistant.smarthome import hue

    monkeypatch.setattr(hue.shutil, "which", lambda n: None)
    assert await hue.discover_mdns(platform="darwin") is None  # no dns-sd
    assert await hue.discover_mdns(platform="linux") is None  # no avahi-browse
    assert await hue.discover_mdns(platform="win32") is None


async def test_write_invalidates_even_with_zero_clock_and_settles_before_reread(bridge):
    clock, slept = Clock(0.0), []

    async def sleep(s: float) -> None:
        slept.append(s)
        clock.t += s

    c = HueClient(
        CREDS,
        "bridge.test",
        transport=httpx.MockTransport(bridge.handler),
        clock=clock,
        sleep=sleep,
        discover=None,
    )
    await c.resources()
    n = bridge.gets
    await c.resources()
    assert bridge.gets == n and slept == []  # plain reads keep the TTL, no delay
    await c.put("light", "l1", {"on": {"on": False}})
    await c.resources()  # not forced, still re-reads
    assert bridge.gets == 2 * n
    assert slept and 0 < slept[0] <= 0.3
    await c.resources()
    assert bridge.gets == 2 * n  # cached again
