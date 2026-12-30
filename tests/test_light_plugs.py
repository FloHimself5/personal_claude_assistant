"""Plugs flagged `light: true` count as lights: "all lights", leave automation, GET /home, GET /plugs.
Fake Hue bridge + fake Shelly transport; no network."""

import httpx
import pytest
from test_plugs import FakeShelly
from test_smarthome import CREDS, FakeBridge
from test_smarthome_automations import lights, make_auto, set_on

from personal_claude_assistant.config import PlugsConfig
from personal_claude_assistant.core import actions as act
from personal_claude_assistant.core.autonomy import unregister_kind
from personal_claude_assistant.core.autonomy_service import set_autonomy
from personal_claude_assistant.core.interfaces import IncomingMessage
from personal_claude_assistant.fastpath.service import FastPath
from personal_claude_assistant.plugs.lights import LightPlugs
from personal_claude_assistant.plugs.service import PlugService
from personal_claude_assistant.plugs.shelly import PlugError
from personal_claude_assistant.smarthome.automations import OFF_KIND, ON_KIND
from personal_claude_assistant.smarthome.commands import run_light
from personal_claude_assistant.smarthome.hue import HueClient
from personal_claude_assistant.smarthome.service import HomeService, plugs_phrase


class Rig:
    def __init__(self, devices=None, enable=True) -> None:
        self.bridge = FakeBridge()
        self.tree, self.fridge, self.lamp = FakeShelly(), FakeShelly(), FakeShelly()
        self.fridge.on = True
        self.tree.on = True
        routes = {"tree.invalid": self.tree, "fridge.invalid": self.fridge, "lamp.invalid": self.lamp}
        transport = httpx.MockTransport(lambda req: routes[req.url.host](req))
        devs = devices or [
            {"name": "Christmas tree", "host": "tree.invalid", "aliases": ["xmas"], "light": True},
            {"name": "Fridge", "host": "fridge.invalid", "critical": True, "light": True},
            {"name": "Desk lamp", "host": "lamp.invalid"},  # not flagged
        ]
        self.plugs = PlugService(PlugsConfig(enabled=True, devices=devs), transport)
        self.home = HomeService(
            HueClient(CREDS, "bridge.test", transport=httpx.MockTransport(self.bridge.handler), discover=None)
        )
        if enable:
            self.home.light_plugs = LightPlugs(self.plugs)


@pytest.fixture
def rig() -> Rig:
    return Rig()


async def test_all_off_switches_flagged_plugs_only(rig):
    rig.lamp.on = True
    msg = await rig.home.set("all", on=False)
    assert msg == "all lights: off, including Christmas tree."
    assert rig.tree.on is False and rig.lamp.on is True  # unflagged plug untouched
    assert rig.fridge.on is True  # critical never switched by "all lights"
    assert ("grouped_light/g0", {"on": {"on": False}}) in rig.bridge.puts
    assert (await rig.home.set("alle", on=True)).endswith("including Christmas tree.")
    assert rig.tree.on is True and rig.fridge.on is True


async def test_slash_light_command_and_non_on_off_commands(rig):
    assert "including Christmas tree" in await run_light(rig.home, "off")
    assert rig.tree.on is False
    rig.tree.on = True
    rig.tree.calls.clear()
    await run_light(rig.home, "off Lamp One")  # a single light: no plug
    await rig.home.set("all", brightness=30)
    await rig.home.set("all", color="red")
    assert rig.tree.on is True and rig.tree.calls == []


async def test_plug_offline_does_not_fail_hue(rig):
    rig.tree.down = True
    msg = await rig.home.set("all", on=False)
    assert "Christmas tree could not be switched." in msg
    assert ("grouped_light/g0", {"on": {"on": False}}) in rig.bridge.puts


async def test_plugs_not_enabled_behaves_as_before():
    r = Rig(enable=False)
    assert await r.home.set("all", on=False) == "all lights: off."
    assert r.tree.on is True and r.tree.calls == []
    assert "extra_lights" not in await r.home.status_json()


async def test_no_light_flag_means_no_plug_part():
    r = Rig(devices=[{"name": "Desk lamp", "host": "lamp.invalid"}])
    r.home.light_plugs = LightPlugs(r.plugs)
    assert await r.home.set("all", on=False) == "all lights: off."
    assert "extra_lights" not in await r.home.status_json()


async def test_home_json_has_extra_lights_additive(rig):
    out = await rig.home.status_json()
    assert out["extra_lights"] == [
        {"name": "Christmas tree", "on": True, "kind": "plug"},
        {"name": "Fridge", "on": True, "kind": "plug"},
    ]
    assert "rooms" in out or "groups" in out or "lights" in out  # the Hue part is still there
    await rig.home.set("all", on=False)
    assert (await rig.home.status_json())["extra_lights"][0]["on"] is False


async def test_plug_dict_has_light_field_and_alias_still_works(rig):
    rows = await rig.plugs.list()
    assert {r["name"]: r["light"] for r in rows} == {
        "Christmas tree": True,
        "Fridge": True,
        "Desk lamp": False,
    }
    r = await rig.plugs.set("xmas", False)
    assert r["name"] == "Christmas tree" and r["on"] is False


async def test_fast_path_all_lights_en_de(rig):
    fp = FastPath({"lights"}, home=rig.home)

    def m(t):
        return IncomingMessage("fake", "c1", "u", t, message_id="m1")

    assert await fp.handle(m("turn off all lights")) == "⚡ All lights off, including Christmas tree."
    assert rig.tree.on is False
    assert await fp.handle(m("Mach alle Lichter an")) == "⚡ Alle Lichter an, auch Christmas tree."
    assert rig.tree.on is True and rig.fridge.on is True
    rig.tree.down = True
    assert "Christmas tree konnte nicht geschaltet werden." in await fp.handle(m("Mach alle Lichter aus"))


def test_plugs_phrase():
    assert plugs_phrase(["A", "B"], [], "en") == (", including A and B", "")
    assert plugs_phrase([], ["A"], "de") == ("", " A konnte nicht geschaltet werden.")


async def test_leave_automation_turns_flagged_plugs_off_rooms_untouched(rig):
    make_auto()
    try:
        set_on(rig.bridge, "l1")
        assert await lights(rig.home, unknown_is_away=True).left() == "done"
        assert rig.tree.on is False and rig.fridge.on is True
        rig.tree.on = True  # with leave_rooms the plugs stay untouched
        set_on(rig.bridge, "l1")
        await lights(rig.home, leave_rooms=["Raum Über"])._do_off({})
        assert rig.tree.on is True
    finally:
        set_autonomy(None)
        act.set_registry(None)
        unregister_kind(ON_KIND)
        unregister_kind(OFF_KIND)


def test_feature_build_registers_hook_only_with_a_light_plug(tmp_path):
    from types import SimpleNamespace

    from personal_claude_assistant.plugs.feature import PlugsFeature

    class Ctx:
        data_dir = tmp_path
        tz = None
        notify = None

        def __init__(self, home) -> None:
            self.home = home

        def get(self, name):
            return self.home if name == "smarthome" else None

    for flag, expected in ((True, True), (False, False)):
        home = SimpleNamespace(light_plugs=None)
        cfg = PlugsConfig(enabled=True, devices=[{"name": "Tree", "host": "t.invalid", "light": flag}])
        PlugsFeature().build(Ctx(home), cfg)
        assert (home.light_plugs is not None) is expected


async def test_write_through_any_path_is_visible_at_once(rig):
    first = await rig.home.status_json()
    assert first["extra_lights"][0]["on"] is True
    await rig.plugs.set("Christmas tree", False)  # plug_set tool / POST /plugs/{name}
    assert (await rig.home.status_json())["extra_lights"][0]["on"] is False
    await rig.plugs.set_all(True)
    assert (await rig.home.status_json())["extra_lights"][0]["on"] is True
    rig.tree.on = False  # external change: seen after the normal TTL only
    assert (await rig.home.status_json())["extra_lights"][0]["on"] is True
    t, on, p = rig.plugs.known["Christmas tree"]
    rig.plugs.known["Christmas tree"] = (t - 20, on, p)
    assert (await rig.home.status_json())["extra_lights"][0]["on"] is False
    rig.tree.on = True
    await rig.plugs.status("Christmas tree")  # a status read refreshes the shared cache too
    assert (await rig.home.status_json())["extra_lights"][0]["on"] is True


async def test_failed_switch_does_not_mark_state_known(rig):
    await rig.home.status_json()
    rig.tree.down = True
    with pytest.raises(PlugError):
        await rig.plugs.set("Christmas tree", False)
    assert "Christmas tree" not in rig.plugs.known


async def test_hue_write_then_home_read_reflects_new_state(rig):
    await rig.home.status_json()
    gets = rig.bridge.gets
    await rig.home.set("all", on=False)
    await rig.home.status_json()
    assert rig.bridge.gets > gets  # re-read from the bridge right after the write
