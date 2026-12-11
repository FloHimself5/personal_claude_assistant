"""Light group aliases ("TV lights" = Lamp One + Floor Spot): EN/DE phrasings, one command for all members,
names/status/home JSON, room scenes, fast path, chat creation with Undo, overlay. Fake bridge only."""

import httpx
import pytest
from fakes import FakeChannel
from test_smarthome import CREDS, FakeBridge

from personal_claude_assistant.config import SmarthomeConfig
from personal_claude_assistant.core import actions as act
from personal_claude_assistant.fastpath.service import FastPath
from personal_claude_assistant.instances import overrides
from personal_claude_assistant.smarthome.groups import (
    KEY,
    UNDO_KIND,
    AliasManager,
    parse_group_arg,
)
from personal_claude_assistant.smarthome.hue import HueClient
from personal_claude_assistant.smarthome.model import build_home, home_json
from personal_claude_assistant.smarthome.service import HomeService, resolve, status_text

ALIASES = {"TV lights": ["Lamp One", "Floor Spot"]}


@pytest.fixture
def bridge() -> FakeBridge:
    return FakeBridge()


@pytest.fixture
def svc(bridge) -> HomeService:
    client = HueClient(CREDS, "bridge.test", transport=httpx.MockTransport(bridge.handler), discover=None)
    return HomeService(client, ALIASES)


def puts(bridge) -> dict[str, dict]:
    return dict(bridge.puts)


def test_config_default_and_example():
    assert SmarthomeConfig().aliases == {}
    assert SmarthomeConfig(aliases=ALIASES).aliases == ALIASES


@pytest.mark.parametrize(
    "q", ["TV lights", "tv lights", "TV-Licht", "the tv light", "TV Lichter", "TV", "tvlights", "Tv Lampen"]
)
def test_resolve_alias_phrasings(bridge, q):
    home = build_home(bridge.res)
    t = resolve(home, q, ALIASES)
    assert t is not None and t.kind == "alias" and t.name == "TV lights"
    assert [m.name for m in t.members] == ["Lamp One", "Floor Spot"]


def test_members_stay_individually_addressable(bridge):
    home = build_home(bridge.res)
    t = resolve(home, "Lamp One", ALIASES)
    assert t is not None and t.kind == "light" and t.name == "Lamp One"
    assert resolve(home, "Lamp One") is not None and resolve(home, "TV lights") is None


def test_alias_with_unknown_members_only_is_ignored(bridge):
    home = build_home(bridge.res)
    assert resolve(home, "Ghost", {"Ghost": ["Nowhere"]}) is None


async def test_one_command_same_state_for_all_members(svc, bridge):
    assert await svc.set("TV-Licht", on=False) == "TV lights: off."
    assert puts(bridge) == {"light/l1": {"on": {"on": False}}, "light/l3": {"on": {"on": False}}}
    bridge.puts.clear()
    await svc.set("dim the tv lights", brightness=30)
    assert puts(bridge) == {
        "light/l1": {"dimming": {"brightness": 30.0}, "on": {"on": True}},
        "light/l3": {"dimming": {"brightness": 30.0}, "on": {"on": True}},
    }
    bridge.puts.clear()
    await svc.set("TV lights", color="red")
    assert {k for k, _ in bridge.puts} == {"light/l1", "light/l3"}
    assert all(b["color"]["xy"] for _, b in bridge.puts)


async def test_toggle_uses_any_member_on(svc, bridge):
    await svc.set("TV lights")  # Lamp One is on -> the group goes off
    assert all(b == {"on": {"on": False}} for _, b in bridge.puts)


async def test_member_that_cannot_do_color_is_skipped_for_color(svc, bridge):
    svc.aliases = {"Pair": ["Lamp One", "Lamp Two"]}  # Lamp Two has no colour
    await svc.set("Pair", color="blue")
    body = puts(bridge)
    assert "color" in body["light/l1"] and "color" not in body["light/l2"] and body["light/l2"]["on"]


async def test_names_status_and_home_json(svc, bridge):
    await svc.home()
    assert ("TV lights", "TV lights (group)") in svc.names()
    text = status_text(build_home(bridge.res), ALIASES)
    assert text.splitlines()[0].startswith("TV lights (group): on")
    assert "Lamp One: on 80%" in text.splitlines()[0] and "Floor Spot" in text.splitlines()[0]
    js = home_json(build_home(bridge.res), ALIASES)
    entry = next(g for g in js["groups"] if g["kind"] == "alias")
    assert entry["name"] == "TV lights" and entry["grouped_light"] == "alias:tv-lights"
    assert [x["name"] for x in entry["lights"]] == ["Lamp One", "Floor Spot"] and entry["on"] is True
    assert {s["name"] for s in entry["scenes"]} == {"Relax", "Bright"}  # Lamp One's room scenes
    assert js["groups"][-1] is entry  # after the rooms and zones


async def test_set_by_id_for_the_app(svc, bridge):
    await svc.set_by_id("grouped_light", "alias:tv-lights", on=False)
    assert set(puts(bridge)) == {"light/l1", "light/l3"}
    with pytest.raises(LookupError):
        await svc.set_by_id("alias", "alias:nope", on=True)


async def test_scene_for_the_room_the_alias_lights_are_in(svc, bridge):
    assert await svc.scene("Relax", "TV lights") == "Scene Relax in Raum Über on."
    assert "No scene" in await svc.scene("Nothing", "TV lights")


async def test_light_state_and_restore_with_alias(svc, bridge):
    st = await svc.light_state(["TV lights"])
    assert set(st) == {"l1", "l3"}


async def test_auto_rooms_accept_alias(bridge, svc):
    from test_smarthome_automations import HOME, FakeLocation, FakePresence  # noqa: F401

    from personal_claude_assistant.config import SmarthomeAutoConfig
    from personal_claude_assistant.smarthome.automations import HomeLights

    cfg = SmarthomeAutoConfig(enabled=True, arrive_rooms=["TV lights"], leave_rooms=["TV lights"])
    hl = HomeLights(svc, cfg, FakeLocation(), lambda: FakePresence(), None)
    out = await hl._do_off({})
    assert set(puts(bridge)) == {"light/l1", "light/l3"}
    assert set(out["undo"]["state"]) == {"l1", "l3"}
    bridge.puts.clear()
    await hl._do_on({})
    assert all(b == {"on": {"on": True}} for _, b in bridge.puts) and len(bridge.puts) == 2


# ---- fast path ---------------------------------------------------------------------------------------------


async def test_fastpath_resolves_alias_without_model(svc, bridge, tmp_path):
    fp = FastPath({"lights"}, home=svc, now=None)
    for text, expect in [
        ("turn on TV lights", "TV lights on."),
        ("TV-Licht aus", "TV lights aus."),
        ("dim the TV lights to 30%", "TV lights at 30%."),
        ("Mach das TV Licht an", "TV lights an."),
    ]:
        bridge.puts.clear()
        from test_fastpath import msg

        out = await fp.handle(msg(text))
        assert out is not None and expect in out, text
        assert set(puts(bridge)) == {"light/l1", "light/l3"}, text


# ---- creating an alias from chat -------------------------------------------------------------------------


def test_parse_group_arg():
    assert parse_group_arg("TV lights = Lamp A, Lamp B") == ("TV lights", ["Lamp A", "Lamp B"])
    assert parse_group_arg("TV lights = Lamp A und Lamp B") == ("TV lights", ["Lamp A", "Lamp B"])
    assert parse_group_arg("remove TV lights") == ("remove TV lights", [])


async def test_create_alias_writes_overlay_with_undo(bridge, tmp_path):
    client = HueClient(CREDS, "bridge.test", transport=httpx.MockTransport(bridge.handler), discover=None)
    svc = HomeService(client)
    ch = FakeChannel()
    mgr = AliasManager(svc, tmp_path, "admin", {"fake": ch})
    mgr.register()

    out = await mgr.change("set", "TV lights", ["Lamp One", "Floor Spot"], ch, "c1", "en")
    assert "TV lights is now a group" in out
    assert svc.aliases == ALIASES
    assert overrides.load(tmp_path)[KEY] == ALIASES  # restart applies it from the overlay
    assert ch.actions and ch.actions[0][2].buttons[0].label == "Undo"
    await svc.set("TV lights", on=False)
    assert {k for k, _ in bridge.puts} == {"light/l1", "light/l3"}

    # a second alias keeps the first; unknown member is refused
    assert "No light or room matches: Ghost" in await mgr.change("set", "Rest", ["Ghost"], ch, "c1", "en")
    assert list(svc.aliases) == ["TV lights"]

    # Undo restores "no alias" and drops the overlay key
    await act._HANDLERS[UNDO_KIND].handler({"old": {}, "remove": True, "channel": "fake", "chat_id": "c1"})
    assert svc.aliases == {} and KEY not in overrides.load(tmp_path)
    assert ch.sent  # told the user


async def test_remove_alias_and_undo_restores(bridge, tmp_path):
    client = HueClient(CREDS, "bridge.test", transport=httpx.MockTransport(bridge.handler), discover=None)
    svc = HomeService(client, ALIASES)
    ch = FakeChannel()
    mgr = AliasManager(svc, tmp_path, "admin", {"fake": ch})
    mgr.register()
    assert "removed" in await mgr.change("remove", "tv LIGHTS", [], ch, "c1", "en")
    assert svc.aliases == {}
    await act._HANDLERS[UNDO_KIND].handler(
        {"old": ALIASES, "remove": False, "channel": "fake", "chat_id": "c1"}
    )
    assert svc.aliases == ALIASES and overrides.load(tmp_path)[KEY] == ALIASES
    assert "No light group" in await mgr.change("remove", "Nothing", [], ch, "c1", "en")


async def test_user_role_may_not_group_the_shared_home(bridge, tmp_path):
    client = HueClient(CREDS, "bridge.test", transport=httpx.MockTransport(bridge.handler), discover=None)
    svc = HomeService(client)
    mgr = AliasManager(svc, tmp_path, "user", {})
    out = await mgr.change("set", "TV lights", ["Lamp One"], None, "", "en")
    assert "Only the admin" in out and svc.aliases == {} and not overrides.path_of(tmp_path).exists()


def test_overlay_validates_aliases(tmp_path):
    with pytest.raises(ValueError):
        overrides.check(KEY, {"x": []})
    with pytest.raises(ValueError):
        overrides.check(KEY, ["a"])
    assert overrides.check(KEY, {" TV lights ": [" Lamp One "]}) == {"TV lights": ["Lamp One"]}


def test_alias_hides_the_room_it_duplicates(bridge):
    """An alias with exactly a room's lights replaces that room in lists; the room still resolves by name."""
    from personal_claude_assistant.smarthome.commands import status_card

    home = build_home(bridge.res)
    room = home.rooms()[0]
    same = {"Living": [home.lights[x].name for x in room.lights]}
    js = home_json(home, same)
    assert room.id not in {g["id"] for g in js["groups"]}
    assert any(g["kind"] == "alias" and g["name"] == "Living" for g in js["groups"])
    assert f"{room.name} (room)" not in status_text(home, same)
    assert all(not s.heading.startswith(room.name) for s in status_card(home, same).sections)
    assert resolve(home, room.name) is not None
    # a partial alias (ALIASES) keeps every room
    assert room.id in {g["id"] for g in home_json(home, ALIASES)["groups"]}
