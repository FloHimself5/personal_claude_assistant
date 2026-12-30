"""The party: phrases, the beat, putting everything back, two instances, the kiosk and app chat routes, and
the Hue lamps against the fake bridge. No real plug, bridge or network."""

from __future__ import annotations

import asyncio
import json
import time
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fakes import Clock, FakeAgent
from pydantic import ValidationError
from test_app_api import USER, make_router, running
from test_kiosk import make_app, pair
from test_plugs import FakeShelly
from test_smarthome import CREDS, FakeBridge, light

from personal_claude_assistant.app_api.api import PREFIX
from personal_claude_assistant.app_api.devices import ROLE_KIOSK, DeviceStore
from personal_claude_assistant.channels.app_ch import AppChannel
from personal_claude_assistant.channels.app_log import AppLog
from personal_claude_assistant.config import PartyConfig, PlugRuleConfig, PlugsConfig, Settings
from personal_claude_assistant.core.feature import FeatureContext
from personal_claude_assistant.party import service as party_service
from personal_claude_assistant.party.feature import PartyFeature
from personal_claude_assistant.party.phrases import Phrases
from personal_claude_assistant.party.service import PartyService
from personal_claude_assistant.party.texts import LINES
from personal_claude_assistant.plugs.push import PlugPush
from personal_claude_assistant.plugs.quiet import QuietPlugs
from personal_claude_assistant.plugs.readings import ReadingsStore
from personal_claude_assistant.plugs.rules import PlugRules
from personal_claude_assistant.plugs.sampler import sample_once
from personal_claude_assistant.plugs.service import PlugService
from personal_claude_assistant.smarthome.hue import HueClient
from personal_claude_assistant.smarthome.service import HomeService

SPEED = 50.0  # a beat of 20 ms
ALL_LINES = {k: {x for lang in LINES.values() for x in lang[k]} for k in LINES["en"]}


class Tree(FakeShelly):
    """A plug that notes when it was switched and how many requests it had at once."""

    def __init__(self, on: bool = False, delay: float = 0.0) -> None:
        super().__init__()
        self.on, self.delay = on, delay
        self.switched: list[tuple[float, bool]] = []
        self.open = self.most = 0

    async def answer(self, req: httpx.Request) -> httpx.Response:
        self.open += 1
        self.most = max(self.most, self.open)
        try:
            if req.url.path == "/rpc/Switch.Set":
                await asyncio.sleep(self.delay)
                self.switched.append((time.monotonic(), req.url.params["on"] == "true"))
            return self(req)
        finally:
            self.open -= 1


def plugs_for(tree: Tree, name: str = "Tree", **dev: Any) -> PlugService:
    cfg = PlugsConfig(enabled=True, devices=[{"name": name, "host": "tree.invalid", "gen": 3, **dev}])
    return PlugService(cfg, httpx.MockTransport(tree.answer))


def make_party(tmp_path, tree: Tree, home: Any = None, name: str = "Tree", **cfg: Any) -> PartyService:
    cfg.setdefault("seconds", 3)
    conf = PartyConfig(enabled=True, plugs=[name], **cfg)
    p = PartyService(conf, tmp_path, speed=SPEED)
    svc = plugs_for(tree, name)
    svc.quiet_hosts = QuietPlugs(tmp_path)
    p.bind(svc, home)
    if p.lamps:
        p.lamps.settle = 0.0
    return p


async def until(cond, seconds: float = 5.0) -> None:
    end = time.monotonic() + seconds
    while not cond():
        assert time.monotonic() < end, "waited too long"
        await asyncio.sleep(0.005)


async def over(p: PartyService) -> None:
    assert p._task is not None
    await asyncio.wait_for(p._task, 10)


# --- phrases ----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "party party", "Party, party!", "Party Party!", "Partei Partei", "parti parti", "PartyParty",
        "party-party", "Hey Jarvis, party party", "Hey Jarvis party party.", "Jarvis: Party! Party!",
        "party party party",
    ],
)  # fmt: skip
def test_phrases_that_start_it(text):
    got = Phrases(["party party"]).wish(text)
    assert got is not None and got[0] == "start"


@pytest.mark.parametrize(
    "text",
    [
        "party stop",
        "Stop the party!",
        "Party aus",
        "stopp die Party",
        "Hey Jarvis, party stop",
        "party party stop",
    ],
)
def test_phrases_that_stop_it(text):
    got = Phrases(["party party"]).wish(text)
    assert got is not None and got[0] == "stop"


@pytest.mark.parametrize(
    "text",
    [
        "I am planning a party", "party party decorations for the shopping list", "party", "Hey Jarvis",
        "die Partei", "stop", "don't stop the party at ten", "when is the party party", "", "🎉",
        "Party Party auf die Einkaufsliste", "party " * 40,
    ],
)  # fmt: skip
def test_phrases_about_something_else(text):
    assert Phrases(["party party"]).wish(text) is None


def test_own_phrases_and_language():
    p = Phrases(["Let's boogie"])
    assert p.wish("hey jarvis let's boogie!") == ("start", None)
    assert p.wish("party party") is None
    assert Phrases(["party party"]).wish("Partei Partei") == ("start", "de")
    assert Phrases(["party party"]).wish("Party aus") == ("stop", "de")


def test_config_presets_nothing_and_has_limits():
    cfg = Settings().party
    assert (cfg.enabled, cfg.plugs, cfg.hue.lights) == (False, [], [])
    for bad in ({"seconds": 31}, {"phrases": ["!!"]}, {"hue": {"step_seconds": 1}}):
        with pytest.raises(ValidationError):
            PartyConfig(**bad)
    assert party_service.BEAT >= 1 and party_service.MIN_GAP >= 0.5 and party_service.MAX_SECONDS == 60


# --- the beat, and everything back ------------------------------------------------------------------


@pytest.mark.parametrize("before", [True, False])
async def test_blinks_and_returns_to_the_state_from_before(tmp_path, before):
    tree = Tree(on=before)
    p = make_party(tmp_path, tree)
    assert await p.start() == "start"
    await until(lambda: len(tree.switched) >= 5)
    assert [on for _, on in tree.switched[:4]] == [not before, before, not before, before]
    assert p.stop() == "stop"
    asked = time.monotonic()
    await over(p)
    assert time.monotonic() - asked < 1
    assert tree.on is before and p.svc.known["Tree"][1] is before
    assert p.journal.read()["before"] == {} and p.stop() == "idle"
    n = len(tree.switched)
    await asyncio.sleep(0.1)
    assert len(tree.switched) == n


async def test_ends_by_itself_after_the_set_time(tmp_path):
    tree = Tree(on=True)
    p = make_party(tmp_path, tree)
    p.cfg.seconds = 0.2
    await p.start()
    await over(p)
    assert tree.on is True and len(tree.switched) > 3


async def test_a_slow_plug_skips_beats_and_never_has_two_requests(tmp_path):
    tree = Tree(delay=0.06)  # three beats long
    p = make_party(tmp_path, tree)
    await p.start()
    await until(lambda: len(tree.switched) >= 6)
    p.stop()
    await over(p)
    gaps = [b - a for (a, _), (b, _) in zip(tree.switched, tree.switched[1:], strict=False)]
    assert tree.most == 1 and min(gaps) >= p.gap
    assert tree.on is False


async def test_two_switches_are_never_closer_than_the_gap(tmp_path):
    tree = Tree()
    p = make_party(tmp_path, tree)
    await p.start()
    await until(lambda: len(tree.switched) >= 6)
    p.stop()
    await over(p)
    gaps = [b - a for (a, _), (b, _) in zip(tree.switched, tree.switched[1:], strict=False)]
    assert min(gaps) >= p.gap * 0.95  # the fake notes a moment before the answer


async def test_an_error_in_the_loop_still_puts_it_back(tmp_path, monkeypatch):
    tree = Tree(on=True)
    p = make_party(tmp_path, tree)

    async def broken(seen):
        await until(lambda: tree.switched)
        raise RuntimeError("boom")

    monkeypatch.setattr(p, "_until_over", broken)
    await p.start()
    with pytest.raises(RuntimeError):
        await over(p)
    assert tree.on is True and p.stop() == "idle"


async def test_a_restart_in_the_middle_is_made_good(tmp_path):
    tree = Tree(on=False)  # was on before; the process died while it was dark
    p = make_party(tmp_path, tree)
    j = {"phase": "on", "saved": time.time(), "starts": [], "before": {"tree.invalid": True}, "hue": None}
    p.journal.write(j)
    stop = asyncio.Event()
    task = asyncio.create_task(p.background(stop))
    await until(lambda: not p.journal.read()["before"])
    stop.set()
    await task
    assert tree.on is True


async def test_an_unreachable_plug_is_restored_once_it_answers(tmp_path):
    tree = Tree(on=True)
    p = make_party(tmp_path, tree)
    await p.start()
    await until(lambda: tree.switched and not tree.on)
    tree.down = True
    p.stop()
    await over(p)
    assert p.journal.read()["before"] == {"tree.invalid": True}
    tree.down = False
    assert await p.recover() is False
    assert tree.on is True and p.journal.read()["before"] == {}


async def test_a_new_party_keeps_the_state_that_still_waits(tmp_path):
    tree = Tree(on=False)
    p = make_party(tmp_path, tree)
    p.journal.write({"saved": time.time(), "before": {"tree.invalid": True}})
    await p.start()
    p.stop()
    await over(p)
    assert tree.on is True


async def test_an_old_state_is_forgotten(tmp_path):
    tree = Tree(on=False)
    p = make_party(tmp_path, tree)
    p.journal.write({"saved": time.time() - 7 * 3600, "before": {"tree.invalid": True}})
    await p.recover()
    assert tree.switched == [] and p.journal.read()["before"] == {}


async def test_shutdown_puts_it_back(tmp_path):
    tree = Tree(on=True)
    p = make_party(tmp_path, tree)
    await p.start()
    await until(lambda: len(tree.switched) >= 1)
    await p.close()
    assert tree.on is True and p._task.done()


async def test_a_plug_that_does_not_answer_means_no_party(tmp_path):
    tree = Tree()
    tree.down = True
    p = make_party(tmp_path, tree)
    assert await p.start() == "silent"
    assert p.journal.read()["starts"] == [] and p.stop() == "idle"


async def test_no_party_when_the_state_cannot_be_saved(tmp_path, monkeypatch):
    tree = Tree()
    p = make_party(tmp_path, tree)

    def full(data):
        raise OSError("disk full")

    monkeypatch.setattr(p.journal, "write", full)
    with pytest.raises(OSError):
        await p.start()
    assert tree.switched == [] and p.stop() == "idle"


# --- one party at a time ----------------------------------------------------------------------------


async def test_again_while_it_runs_only_extends_also_from_the_other_instance(tmp_path):
    tree = Tree(on=True)
    a = make_party(tmp_path, tree)
    b = make_party(tmp_path, tree, name="Baum")  # the other Jarvis calls the same plug something else
    a.cfg.seconds = 0.3
    assert await a.start() == "start"
    began, first = time.monotonic(), a._task
    await asyncio.sleep(0.15)
    assert await a.start() == "more" and await b.start() == "more"
    assert a._task is first and b._task is None and len(a.journal.read()["starts"]) == 1
    await over(a)
    assert 0.4 < time.monotonic() - began < 2
    assert tree.most == 1 and tree.on is True


async def test_both_at_the_same_moment_make_one_loop(tmp_path):
    tree = Tree()
    a, b = make_party(tmp_path, tree), make_party(tmp_path, tree)
    assert sorted(await asyncio.gather(a.start(), b.start())) == ["more", "start"]
    assert b.stop() == "stop"
    await over(a if a._task else b)
    assert (a._task is None) != (b._task is None) and tree.on is False


async def test_extending_ends_at_the_longest_time(tmp_path, monkeypatch):
    monkeypatch.setattr(party_service, "MAX_SECONDS", 0.3)
    p = make_party(tmp_path, Tree())
    await p.start()
    began = time.monotonic()
    while not p._task.done():
        p.journal.wish("more")
        await asyncio.sleep(0.02)
    assert time.monotonic() - began < 1


async def test_parties_per_hour_are_limited_across_restarts(tmp_path):
    now = time.time()
    tree = Tree()
    p = make_party(tmp_path, tree)
    p.journal.write({"saved": now, "starts": [now - 4000, *(now - i for i in range(1, 7))]})
    assert await p.start() == "limit"
    assert tree.switched == [] and p.stop() == "idle"
    p.journal.write({"saved": now, "starts": [now - 4000, *(now - i for i in range(1, 6))]})
    assert await p.start() == "start"
    await p.close()


# --- the rest of the house stays calm ---------------------------------------------------------------


async def test_switching_by_hand_ends_the_party_and_wins(tmp_path):
    tree = Tree(on=True)
    p = make_party(tmp_path, tree)
    await p.start()
    await until(lambda: len(tree.switched) >= 2)
    await p.svc.set("Tree", False)
    await over(p)
    await p.recover()
    await asyncio.sleep(0.05)
    assert tree.on is False


async def test_no_history_rules_or_push_from_a_party_also_in_the_other_instance(tmp_path):
    tree = Tree(on=True)
    p = make_party(tmp_path, tree)
    other = plugs_for(tree, "Baum")  # an instance without the party feature
    other.quiet_hosts = QuietPlugs(tmp_path)
    store = ReadingsStore(":memory:")
    seen: list[Any] = []

    class Home:
        async def set(self, target, on=None):
            seen.append((target, on))

    rules = PlugRules([PlugRuleConfig(plug="Baum", lights="Lamp", off_delay_seconds=0)], Home())
    push = PlugPush(other, rules, ["Baum"])
    await sample_once(other, store, rules)
    assert len(store.query()) == 1 and rules._st[0].device_on is True
    await p.start()
    assert await sample_once(other, store, rules) == 0
    await push._frame("Baum", {"params": {"switch:0": {"output": False, "apower": 0}}})
    p.stop()
    await over(p)
    assert await sample_once(other, store, rules) == 0  # and a few seconds after it
    assert len(store.query()) == 1 and seen == []
    QuietPlugs(tmp_path).mute(["tree.invalid"], -1)
    assert await sample_once(other, store, rules) == 1


def test_quiet_does_not_last_when_the_clock_jumps(tmp_path):
    clock = Clock()
    q = QuietPlugs(tmp_path, clock)
    q.mute(["a"], 50)
    assert "a" in q and "b" not in q
    clock.advance(-3600)
    assert "a" not in q


async def test_only_named_suitable_plugs(tmp_path):
    cfg = PlugsConfig(
        enabled=True,
        devices=[
            {"name": "Tree", "host": "a.invalid", "aliases": ["Baum"]},
            {"name": "Tree house fridge", "host": "b.invalid", "critical": True},
            {"name": "Fan", "host": "c.invalid", "provider": "http_ir"},
        ],
    )
    p = PartyService(PartyConfig(plugs=["baum", "Tree house fridge", "Fan", "Tre"]), tmp_path)
    p.bind(PlugService(cfg))
    assert p.names == ["Tree"]


# --- chat routes ------------------------------------------------------------------------------------


@pytest.fixture
def parts(tmp_path):
    clock = Clock()
    alog = AppLog(tmp_path / "app.db", keep_events=20, clock=clock)
    devices = DeviceStore(tmp_path / "app.db", clock=clock)
    yield AppChannel(alog, USER, clock=clock), devices, clock
    alog.close()
    devices.close()


@pytest.mark.parametrize("role", ["owner", ROLE_KIOSK])
async def test_through_the_chat_route_without_a_model_call(parts, tmp_path, role):
    ch, devices, clock = parts
    auth, _, _ = pair(devices, "Device", role)
    agent, tree = FakeAgent(), Tree(on=True)
    router = make_router(ch, agent)
    p = make_party(tmp_path, tree)
    router.intercepts.append(p.handle)
    _, client = make_app(ch, devices, clock, tmp_path)

    async def say(text: str) -> str:
        r = await client.post(f"{PREFIX}/chat", headers=auth, json={"text": text, "lang": "de"})
        assert r.status_code == 200
        await ch.drain()
        msgs = (await client.get(f"{PREFIX}/messages", headers=auth)).json()["messages"]
        return msgs[-1]["text"]

    async with client, running(ch, router.handle):
        t0 = time.monotonic()
        answer = await say("Hey Jarvis, party party!")
        await until(lambda: tree.switched)
        assert time.monotonic() - t0 < 1
        assert answer in ALL_LINES["start"]
        if role == ROLE_KIOSK:
            assert answer in LINES["de"]["start"]  # the language of the page
        assert await say("Party Party") in ALL_LINES["more"]
        assert await say("Party aus") in LINES["de"]["stop"]
        await over(p)
        assert tree.on is True and agent.prompts == []
        await say("I am planning a party")
        assert [t for _, t in agent.prompts] == ["I am planning a party"]


async def test_the_feature_binds_to_the_plugs_and_is_off_by_default(tmp_path):
    f, tree = PartyFeature(), Tree()
    assert not f.enabled(PartyConfig())
    ctx = FeatureContext(Settings(), {}, tmp_path)
    f.build(ctx, PartyConfig(enabled=True, plugs=["Tree"]))
    msg = SimpleNamespace(text="party party", written=None, session_key="app:1")
    f.started(ctx)  # no plugs feature: the phrase stays an ordinary message
    assert await f.intercepts()[0](msg) is None
    ctx.services["plugs"] = plugs_for(tree)
    f.started(ctx)
    msg.written = object()  # typed offline hours ago
    assert await f.intercepts()[0](msg) is None
    msg.written = None
    assert await f.intercepts()[0](msg) in ALL_LINES["start"]
    await f.close()
    assert tree.on is False


# --- Hue lamps --------------------------------------------------------------------------------------


class PartyBridge(FakeBridge):
    """Two colour lamps (one warm white, one coloured) that remember what they are told."""

    def __init__(self) -> None:
        super().__init__()
        one, two = light("l1", "Lamp One", True, 80.0), light("l3", "Floor Spot", True, 50.0)
        one["color_temperature"] |= {"mirek": 366, "mirek_valid": True}
        self.res["light"] = [one, two, light("l2", "Lamp Two", True, 30.0, color=False)]
        self.res["scene"] = []
        self.at: list[float] = []
        self.delay = 0.0
        self.open = self.most = 0

    def lamp(self, lid: str) -> dict[str, Any]:
        return next(d for d in self.res["light"] if d["id"] == lid)

    async def answer(self, req: httpx.Request) -> httpx.Response:
        if req.method == "PUT":
            self.at.append(time.monotonic())
            self.open += 1
            self.most = max(self.most, self.open)
            try:
                await asyncio.sleep(self.delay)
            finally:
                self.open -= 1
        r = self.handler(req)
        if req.method == "PUT" and r.status_code == 200 and "/light/" in req.url.path:
            d, body = self.lamp(req.url.path.split("/")[-1]), json.loads(req.content)
            if "dimming" in body:
                d["dimming"] = body["dimming"]
            if "color" in body:
                d["color"] = body["color"]
                d["color_temperature"] |= {"mirek": None, "mirek_valid": False}
            if "color_temperature" in body:
                d["color_temperature"] |= {**body["color_temperature"], "mirek_valid": True}
                d["color"] = {"xy": {"x": 0.3, "y": 0.3}}  # the bridge reports white as a colour, too
            if "effects" in body:
                d["effects"] = {"status": body["effects"]["effect"]}
        return r

    def home(self) -> HomeService:
        return HomeService(
            HueClient(
                CREDS, "bridge.test", transport=httpx.MockTransport(self.answer), discover=None, settle=0
            )
        )

    def colours(self, lid: str) -> list[tuple[float, float]]:
        return [
            (b["color"]["xy"]["x"], b["color"]["xy"]["y"])
            for path, b in self.puts
            if path == f"light/{lid}" and b.get("dynamics", {}).get("duration", 0) > 400
        ]

    def state(self) -> dict[str, Any]:
        return json.loads(json.dumps(self.res["light"]))


LAMPS = {"lights": ["Lamp One", "Floor Spot"]}


def lamp_party(tmp_path, bridge: PartyBridge, tree: Tree | None = None, **hue: Any) -> PartyService:
    p = make_party(tmp_path, tree or Tree(), bridge.home(), hue={**LAMPS, **hue})
    p.lamps.step = 0.05
    return p


async def test_lamps_glide_on_different_colours_and_return(tmp_path):
    bridge, tree = PartyBridge(), Tree(on=True)
    before = bridge.state()
    p = lamp_party(tmp_path, bridge, tree, step_seconds=3, transition_seconds=9)
    await p.start()
    await until(lambda: len(bridge.colours("l1")) >= 3 and len(bridge.colours("l3")) >= 3)
    p.stop()
    await over(p)
    one, two = bridge.colours("l1"), bridge.colours("l3")
    assert all(a != b for a, b in zip(one, two, strict=False))
    assert one[1] == two[0] and one[2] == two[1]  # they move on together: one takes the other's colour
    party = [b for _, b in bridge.puts if b.get("dynamics", {}).get("duration", 0) > 400]
    assert all(b["dynamics"] == {"duration": 3000} for b in party)  # never longer than a step
    assert all("dimming" not in b and "on" not in b for b in party)  # steady brightness, no flashing
    assert bridge.state() == before and tree.on is True
    assert p.journal.read()["hue"] is None


async def test_a_slow_bridge_skips_steps_and_never_queues(tmp_path):
    bridge = PartyBridge()
    bridge.delay = 0.04
    p = lamp_party(tmp_path, bridge)
    await p.start()
    await until(lambda: len(bridge.colours("l1")) >= 4)
    starts = bridge.at[::2][:4]
    p.stop()
    await over(p)
    assert bridge.most <= 2  # one per lamp
    assert min(b - a for a, b in zip(starts, starts[1:], strict=False)) > 0.06  # not a step right behind


async def test_a_silent_bridge_leaves_the_tree_alone_at_the_party(tmp_path):
    bridge, tree = PartyBridge(), Tree()
    bridge.fail = True
    p = lamp_party(tmp_path, bridge, tree)
    assert await p.start() == "start"
    await until(lambda: len(tree.switched) >= 3)
    p.stop()
    await over(p)
    assert bridge.puts == [] and tree.on is False and p.journal.read()["hue"] is None


async def test_a_bridge_lost_in_the_middle_is_put_back_later(tmp_path):
    bridge, tree = PartyBridge(), Tree()
    before = bridge.state()
    p = lamp_party(tmp_path, bridge, tree)
    await p.start()
    await until(lambda: bridge.colours("l1"))
    bridge.fail = True
    n = len(tree.switched)
    await until(lambda: len(tree.switched) >= n + 3)
    p.stop()
    await over(p)
    assert tree.on is False and p.journal.read()["hue"] is not None
    bridge.fail = False
    again = lamp_party(tmp_path, bridge, tree)  # after a restart
    assert await again.recover() is False
    assert bridge.state() == before


async def test_an_off_lamp_is_off_again_with_its_old_colour(tmp_path):
    bridge = PartyBridge()
    bridge.lamp("l3")["on"] = {"on": False}
    before = bridge.state()
    p = lamp_party(tmp_path, bridge)
    await p.start()
    await until(lambda: len(bridge.colours("l3")) >= 2)
    p.stop()
    await over(p)
    assert bridge.state() == before


async def test_an_effect_and_an_active_scene_come_back(tmp_path):
    bridge = PartyBridge()
    bridge.lamp("l3")["effects"] = {"status": "candle"}
    scene = {"id": "s1", "metadata": {"name": "Relax"}, "group": {"rid": "r1", "rtype": "room"}}
    bridge.res["scene"] = [{**scene, "status": {"active": "static"}}]
    p = lamp_party(tmp_path, bridge)
    await p.start()
    await until(lambda: bridge.colours("l3"))
    assert bridge.lamp("l3")["effects"] == {"status": "no_effect"}
    p.stop()
    await over(p)
    assert bridge.lamp("l3")["effects"] == {"status": "candle"}
    assert ("scene/s1", {"recall": {"action": "active"}}) in bridge.puts


async def test_a_late_repair_does_not_recall_the_scene(tmp_path):
    bridge = PartyBridge()
    p = lamp_party(tmp_path, bridge)
    saved = await p.lamps.capture()
    saved["scenes"] = [{"id": "s1", "action": "active", "lights": ["l1"]}]
    bridge.lamp("l1")["dimming"] = {"brightness": 5.0}
    p.journal.write({"saved": time.time() - 900, "hue": saved})
    assert await p.recover() is False
    assert not any(path.startswith("scene") for path, _ in bridge.puts)
    assert bridge.lamp("l1")["dimming"] == {"brightness": 80.0}


async def test_only_exactly_named_colour_lamps_join(tmp_path):
    bridge = PartyBridge()
    p = lamp_party(tmp_path, bridge, lights=["Lamp", "Lamp Two", "floor spot"])
    assert list((await p.lamps.capture())["lights"]) == ["l3"]
