"""The light mode "Colour glide" against the fake bridge, with a clock of its own. No real lamp or network."""

from __future__ import annotations

import asyncio
import time
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from test_kiosk import USER, pair
from test_party import PartyBridge, Tree, lamp_party, over, until
from test_smarthome import light

from personal_claude_assistant.app_api.api import app_api_router
from personal_claude_assistant.app_api.devices import ROLE_KIOSK, ROLE_OWNER, DeviceStore
from personal_claude_assistant.channels.app_ch import AppChannel
from personal_claude_assistant.channels.app_log import AppLog
from personal_claude_assistant.config import GlideConfig, PlugRuleConfig, SmarthomeConfig
from personal_claude_assistant.core.feature import FeatureContext
from personal_claude_assistant.party.phrases import Phrases
from personal_claude_assistant.plugs.rules import PlugRules
from personal_claude_assistant.smarthome import glide as glide_mod
from personal_claude_assistant.smarthome.feature import ColourGlideFeature
from personal_claude_assistant.smarthome.glide import ColourGlide
from personal_claude_assistant.smarthome.glide_talk import LINES, GlideTalk, run_tool, wish
from personal_claude_assistant.smarthome.palettes import GAMUT_C, PALETTES, SPEEDS, along, clamp
from personal_claude_assistant.smarthome.service import HomeService, parse_color

EVENING = datetime(2030, 1, 10, 20, 0, tzinfo=UTC).timestamp()


class Sim:
    """A bridge, one or more instances on it and a clock that only moves when somebody waits."""

    def __init__(self, folder, bridge: PartyBridge | None = None, **cfg: Any) -> None:
        self.now = EVENING
        self.bridge = bridge or PartyBridge()
        self.folder, self.cfg = folder, GlideConfig(**cfg)
        self.home = self.instance()

    def instance(self) -> HomeService:
        home = self.bridge.home()
        home.glide = ColourGlide(home, self.cfg, self.folder, UTC, clock=lambda: self.now, sleep=self.sleep)
        return home

    @property
    def glide(self) -> ColourGlide:
        return self.home.glide

    async def sleep(self, seconds: float) -> None:
        self.now += seconds
        await asyncio.sleep(0)

    async def run(self, seconds: float, glide: ColourGlide | None = None) -> list[tuple[float, str, dict]]:
        """The loop for so long; the commands with their time."""
        glide, end, sent = glide or self.glide, self.now + seconds, []
        glide._driving = True
        while self.now < end:
            at, n = self.now, len(self.bridge.puts)
            pause = await glide.step()
            sent += [(at, p, b) for p, b in self.bridge.puts[n:]]
            if pause is None:
                self.now = end
            else:
                self.now += max(0.01, min(pause, 1.0))
        return sent

    async def start(self, *ids: str, palette: str | None = None, speed: str | None = None) -> list[str]:
        return await self.glide.start(await self.home.home(force=True), ids, palette, speed)

    def goals(self, sent: list, lid: str) -> list[tuple[float, float]]:
        return [
            (b["color"]["xy"]["x"], b["color"]["xy"]["y"])
            for _, p, b in sent
            if p == f"light/{lid}" and "color" in b
        ]

    def shows(self, lid: str) -> dict[str, Any]:
        return self.bridge.lamp(lid)

    def gliding(self) -> list[str]:
        return sorted(self.glide.view())


@pytest.fixture
def sim(tmp_path) -> Sim:
    return Sim(tmp_path)


# --- colours ----------------------------------------------------------------------------------------


def test_palettes_are_distinct_and_warm_is_warm():
    assert list(PALETTES) == ["candle", "sunset", "ocean", "forest", "party"]
    assert [s.seconds for s in SPEEDS.values()] == [30.0, 8.0, 2.5]
    for p in PALETTES.values():
        c = [clamp(x) for x in p.xy]
        assert all(along(c[n - 1], c[n], c[n])[1] > 0.005 for n in range(len(c)))
    assert all(x > 0.5 for x, _ in PALETTES["candle"].xy)  # orange to red, nothing cold
    inside = (0.3, 0.3)
    assert clamp(inside) == inside
    edge = clamp((0.73, 0.27))
    assert along(edge, GAMUT_C[0], GAMUT_C[2])[1] < 0.001 or along(edge, *GAMUT_C[:2])[1] < 0.001


async def test_neighbours_take_each_others_colours_softly(sim):
    before = sim.bridge.state()
    assert await sim.start("l1", "l3", "l2", palette="ocean", speed="lively") == [
        "l1",
        "l3",
    ]  # l2: white only
    sent = await sim.run(20)
    one, two = sim.goals(sent, "l1"), sim.goals(sent, "l3")
    assert len(one) >= 7 and all(a != b for a, b in zip(one, one[1:], strict=False))
    assert one[1:6] == two[:5]
    moves = [b for _, _, b in sent]
    assert all("dimming" not in b and "on" not in b for b in moves)
    assert moves[0]["dynamics"]["duration"] == 2000 and moves[-1]["dynamics"]["duration"] == 2300
    assert sorted(await sim.glide.finish()) == ["l1", "l3"]
    await sim.run(5)
    assert sim.bridge.state() == before and sim.glide.state.read()["lamps"] == {}


async def test_slow_is_the_default_and_warm(sim):
    await sim.start("l1")
    assert sim.glide.view() == {"l1": {"palette": "candle", "speed": "slow"}}
    sent = await sim.run(95)
    assert len(sent) == 4 and sent[1][2]["dynamics"]["duration"] == 27600
    with pytest.raises(ValueError):
        await sim.start("l1", palette="nope")


async def test_never_more_than_four_requests_a_second(tmp_path):
    bridge = PartyBridge()
    bridge.res["light"] = [light(f"x{n}", f"Lamp {n}", True, 50) for n in range(30)]
    sim = Sim(tmp_path, bridge)
    at: list[float] = []
    real = sim.home.client.request

    async def request(*a: Any) -> Any:
        at.append(sim.now)
        return await real(*a)

    ids = await sim.start(*(f"x{n}" for n in range(30)), speed="lively")
    sim.home.client.request = request
    sent = await sim.run(60)
    assert max(sum(t <= u < t + 1 - 1e-6 for u in at) for t in at) <= 4
    assert {p for _, p, _ in sent} == {f"light/{i}" for i in ids}  # every lamp has its turn
    counts = [sum(p == f"light/{i}" for _, p, _ in sent) for i in ids]
    assert max(counts) - min(counts) <= 1


# --- it behaves like a light setting ----------------------------------------------------------------


async def test_brightness_stays_and_can_change_meanwhile(sim):
    await sim.start("l1", palette="sunset", speed="medium")
    await sim.run(10)
    await sim.home.set("Lamp One", brightness=20)
    sent = await sim.run(20)
    assert sim.gliding() == ["l1"] and len(sim.goals(sent, "l1")) >= 2
    assert sim.shows("l1")["dimming"]["brightness"] == 20


@pytest.mark.parametrize(
    "how", [{"on": False}, {"color": "blue"}, {"ct": "warm"}, {"brightness": 0}]
)  # fmt: skip
async def test_another_choice_in_jarvis_ends_it_for_that_lamp(sim, how):
    await sim.start("l1", "l3", speed="lively")
    await sim.run(6)
    await sim.home.set("Lamp One", **how)
    then = sim.bridge.state()[0]
    sent = await sim.run(10)
    assert sim.goals(sent, "l1") == [] and sim.shows("l1") == then
    assert sim.gliding() == ["l3"] and len(sim.goals(sent, "l3")) >= 3


async def test_a_scene_and_all_off_end_it(sim):
    sim.bridge.res["scene"] = [
        {"id": "s1", "metadata": {"name": "Relax"}, "group": {"rid": "r1"}, "status": {"active": "inactive"}}
    ]
    await sim.start("l1", "l3", speed="lively")
    await sim.run(4)
    assert "on" in await sim.home.scene("Relax")
    assert sim.gliding() == ["l3"]
    await sim.home.set("all", on=False)
    assert sim.gliding() == [] and await sim.run(5) == []


@pytest.mark.parametrize(
    "change",
    [
        {"on": {"on": False}},
        {"color": {"xy": {"x": 0.17, "y": 0.1}}},
        {"effects": {"status": "fire"}},
        {"dynamics": {"status": "dynamic_palette"}},
    ],
)
async def test_a_change_in_the_hue_app_ends_it_and_stays(sim, change):
    await sim.start("l1", "l3", palette="forest", speed="medium")
    await sim.run(10)
    sim.shows("l1").update(change)
    then = sim.bridge.state()[0]
    sent = await sim.run(30)
    assert sim.goals(sent, "l1") == [] and sim.shows("l1") == then and sim.gliding() == ["l3"]


async def test_the_bridge_may_report_the_way_and_the_shown_colour(sim):
    """Some lamps report where they are in the glide, not only its goal."""
    await sim.start("l1", palette="ocean", speed="slow")
    await sim.run(40)
    t = sim.glide.tracks["l1"]
    part = (sim.now - t.at) / t.seconds
    x, y = (a + part * (b - a) for a, b in zip(t.frm, t.to, strict=True))
    sim.shows("l1")["color"] = {"xy": {"x": x, "y": y}}
    await sim.run(6)
    assert sim.gliding() == ["l1"]


async def test_a_lamp_without_power_is_skipped_then_counts_as_off(sim):
    await sim.start("l1", "l3", speed="medium")
    await sim.run(5)
    down = {"id": "z", "owner": {"rid": "dev-l1"}, "status": "connectivity_issue"}
    sim.bridge.res["zigbee_connectivity"] = [down]
    await sim.run(35)
    assert sim.goals(await sim.run(60), "l1") == [] and sim.gliding() == ["l1", "l3"]
    down["status"] = "connected"
    await sim.run(40)
    assert sim.goals(await sim.run(20), "l1")  # it answers again
    down["status"] = "connectivity_issue"
    await sim.run(400)
    assert sim.gliding() == ["l3"]


async def test_lamps_that_were_off_go_on_and_off_again(sim):
    sim.shows("l3")["on"] = {"on": False}
    assert await sim.start("l1", "l3") == ["l1"]  # of a room only what is on
    await sim.glide.finish()
    before = sim.bridge.state()
    assert await sim.start("l3") == ["l3"]
    sent = await sim.run(3)
    assert sent[0][2]["on"] == {"on": True} and sim.shows("l3")["on"]["on"]
    await sim.run(60)
    await sim.glide.finish()
    await sim.run(3)
    assert sim.bridge.state() == before


async def test_an_effect_and_a_scene_come_back(sim):
    sim.shows("l3")["effects"] = {"status": "candle"}
    await sim.start("l3")
    await sim.run(3)
    assert sim.shows("l3")["effects"] == {"status": "no_effect"}
    await sim.glide.finish()
    await sim.run(3)
    assert sim.shows("l3")["effects"] == {"status": "candle"}
    scene = {"id": "s3", "metadata": {"name": "Tide"}, "group": {"rid": "z1"}}
    sim.bridge.res["scene"] = [scene | {"status": {"active": "dynamic_palette"}}]
    await sim.start("l1")  # the only lamp of the zone
    await sim.run(3)
    await sim.glide.finish()
    await sim.run(3)
    assert ("scene/s3", {"recall": {"action": "dynamic_palette"}}) in sim.bridge.puts and sim.gliding() == []


async def test_changing_palette_keeps_the_look_from_before(sim):
    before = sim.bridge.state()
    await sim.start("l1", palette="ocean", speed="lively")
    await sim.run(7)
    await sim.start("l1", palette="sunset")
    assert sim.glide.view()["l1"] == {"palette": "sunset", "speed": "lively"}
    sent = await sim.run(7)
    assert sent[0][2]["dynamics"]["duration"] <= 2300
    assert set(sim.goals(sent, "l1")) <= {clamp(c) for c in PALETTES["sunset"].xy}
    await sim.glide.finish(["l1"])
    await sim.run(3)
    assert sim.bridge.state() == before


# --- others that switch lights ----------------------------------------------------------------------


async def test_a_plug_rule_wins(sim):
    rules = PlugRules(
        [PlugRuleConfig(plug="TV", lights="Lamp One", on_above_w=20, off_below_w=5)], sim.home.automatic
    )
    before = sim.bridge.state()
    await sim.start("l1", "l3", speed="lively")
    await sim.run(5)
    for watts in (1.0, 90.0):
        await rules.observe({"name": "TV", "reachable": True, "on": True, "power_w": watts})
    assert sim.gliding() == ["l3"]
    await sim.run(5)
    assert sim.shows("l1") == before[0]  # on, as before the mode


async def test_undo_of_an_automation_wins(sim):
    await sim.start("l1")
    await sim.run(3)
    await sim.home.restore_lights({"l1": {"on": True, "brightness": 40}})
    assert sim.gliding() == [] and await sim.run(5) == []


async def test_the_party_pauses_it_and_it_goes_on(sim, tmp_path):
    before = sim.bridge.state()
    await sim.start("l1", palette="ocean", speed="medium")
    await sim.run(10)
    p = lamp_party(tmp_path / "party", sim.bridge, Tree())
    p.lamps.home = sim.home  # the same Jarvis
    await p.start()
    await until(lambda: len(sim.bridge.colours("l3")) >= 2)
    assert sim.glide.state.read()["paused"].keys() == {"l1", "l3"}
    n = len(sim.bridge.puts)
    assert await sim.glide.step() == 0.5 and len(sim.bridge.puts) >= n
    p.stop()
    await over(p)
    assert sim.glide.state.read()["paused"] == {}
    sent = await sim.run(20)
    assert set(sim.goals(sent, "l1")) <= {clamp(c) for c in PALETTES["ocean"].xy} and len(sent) >= 2
    await sim.glide.finish()
    await sim.run(3)
    assert sim.bridge.state() == before


# --- robust -----------------------------------------------------------------------------------------


async def test_a_silent_bridge_is_asked_gently_and_then_it_goes_on(sim, monkeypatch):
    await sim.start("l1", speed="lively")
    await sim.run(5)
    asked = []
    real = sim.home.client.request

    async def request(*a: Any) -> Any:
        asked.append(sim.now)
        return await real(*a)

    monkeypatch.setattr(sim.home.client, "request", request)
    sim.bridge.fail = True
    await sim.run(300)
    assert len(asked) < 15 and sim.gliding() == ["l1"]
    sim.bridge.fail = False
    assert len(sim.goals(await sim.run(90), "l1")) > 5


async def test_one_lamp_that_refuses_does_not_stop_the_other(sim, monkeypatch):
    real, tries = sim.home.client.request, []

    async def request(method: str, path: str, body: Any = None) -> Any:
        if path.endswith("/l1") and method == "PUT":
            tries.append(sim.now)
            raise glide_mod.HueError("no")
        return await real(method, path, body)

    monkeypatch.setattr(sim.home.client, "request", request)
    await sim.start("l1", "l3", speed="lively")
    assert len(sim.goals(await sim.run(60), "l3")) >= 20 and len(tries) <= 6


async def test_goes_on_after_a_restart_and_still_knows_the_look(sim):
    before = sim.bridge.state()
    await sim.start("l1", "l3", palette="party", speed="medium")
    await sim.run(12)
    sim.now += 100  # the server is away
    sim.home = sim.instance()
    sent = await sim.run(20)
    assert len(sim.goals(sent, "l1")) >= 2 and len(sim.goals(sent, "l3")) >= 2
    await sim.glide.finish()
    await sim.run(3)
    assert sim.bridge.state() == before


async def test_a_choice_during_the_restart_stays(sim):
    await sim.start("l1", palette="ocean")
    await sim.run(12)
    sim.shows("l1")["color"] = {"xy": {"x": 0.6, "y": 0.35}}
    sim.home = sim.instance()
    assert await sim.run(10) == [] and sim.gliding() == []


async def test_two_instances_make_one_loop_and_hear_each_other(sim, monkeypatch):
    monkeypatch.setattr(glide_mod, "GAP", 0.0)
    a, b = sim.home, sim.instance()
    for h in (a, b):
        h.glide.clock, h.glide._sleep = time.time, asyncio.sleep
    stop = asyncio.Event()
    tasks = [asyncio.create_task(h.glide.background(stop)) for h in (a, b)]
    await b.glide.start(await b.home(force=True), ["l1"], "ocean", "lively")
    await until(lambda: len(sim.bridge.puts) >= 1, 5)
    await asyncio.sleep(0.05)
    assert [a.glide._driving, b.glide._driving].count(True) == 1 and len(sim.bridge.puts) == 1
    other = a if b.glide._driving else b
    await other.set("Lamp One", on=False)
    assert sim.gliding() == [] and sim.shows("l1")["on"] == {"on": False}
    stop.set()
    for h in (a, b):
        h.glide._wake.set()
    await asyncio.wait_for(asyncio.gather(*tasks), 5)


async def test_ends_by_itself(tmp_path):
    sim = Sim(tmp_path, hours=2, night="")
    before = sim.bridge.state()
    await sim.start("l1")
    await sim.run(7000)
    assert sim.gliding() == ["l1"]
    await sim.run(300)
    assert sim.gliding() == [] and sim.bridge.state() == before


async def test_ends_in_the_night_when_nobody_uses_it(sim):
    sim.now = EVENING + 4.5 * 3600  # 00:30
    await sim.start("l1")
    await sim.run(1900)
    assert sim.gliding() == ["l1"]
    sim.shows("l1")["dimming"] = {"brightness": 30}  # used at one o'clock, in the Hue app
    await sim.run(3500)
    assert sim.gliding() == ["l1"]
    await sim.run(200)
    assert sim.gliding() == []


# --- words, tool, app -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("colour glide", (True, None, None, "", False)),
        ("Hey Jarvis, color glide.", (True, None, None, "", False)),
        ("colour glide ocean slow", (True, "ocean", "slow", "", False)),
        ("Farbverlauf an", (True, None, None, "", True)),
        ("Farbverlauf aus!", (False, None, None, "", True)),
        ("Farb Verlauf Sonnenuntergang langsam", (True, "sunset", "slow", "", True)),
        ("Mach den Farbverlauf im Wohnzimmer an", (True, None, None, "wohnzimmer", True)),
        ("Farbverlauf Kerzenwarm mittel im Büro", (True, "candle", "medium", "buero", True)),
        ("stop the colour glide", (False, None, None, "", False)),
        ("what is a colour glide", (True, None, None, "what is", False)),  # no such lamp: goes to Jarvis
    ],
)
def test_phrases(text, want):
    assert wish(text) == want


@pytest.mark.parametrize("text", ["party party", "ocean", "Farbe", "", "Farbverlauf " * 10, "Licht aus"])
def test_not_phrases(text):
    assert wish(text) is None


def msg(text: str, **kw: Any) -> Any:
    return SimpleNamespace(**{"text": text, "written": None, "session_key": "app:1", **kw})


async def test_the_phrase_starts_changes_and_ends(sim):
    talk = GlideTalk(sim.home, sim.cfg)
    assert talk.handle.kiosk_safe is True and Phrases(["party party"]).wish("Farbverlauf Party") is None
    assert await talk.handle(msg("colour glide ocean slow")) == "Colour glide: Ocean, slow."
    assert sim.gliding() == ["l1", "l3"]
    assert await talk.handle(msg("Farbverlauf lebhaft")) == "Farbverlauf: Ozean, lebhaft."
    assert await talk.handle(msg("Farbverlauf in Lamp One aus")) == LINES["de"]["off"]
    assert sim.gliding() == ["l3"]
    assert await talk.handle(msg("Farbverlauf aus")) == LINES["de"]["off"]
    assert await talk.handle(msg("Farbverlauf aus")) == LINES["de"]["idle"]
    assert "Lamp Two" in await talk.handle(msg("colour glide lamp two"))
    assert await talk.handle(msg("what is a colour glide")) is None
    assert await talk.handle(msg("colour glide", written=object())) is None
    await sim.home.set("all", on=False)
    for d in sim.bridge.res["light"]:
        d["on"] = {"on": False}
    assert await talk.handle(msg("colour glide")) == LINES["en"]["none"]  # nobody is woken in another room
    sim.bridge.fail = True
    assert await talk.handle(msg("colour glide")) == LINES["en"]["failed"]


async def test_the_lamps_it_means_can_be_set(tmp_path):
    sim = Sim(tmp_path, lights=["Floor Spot", "Unknown"])
    await GlideTalk(sim.home, sim.cfg).handle(msg("Farbverlauf"))
    assert sim.gliding() == ["l3"]


async def test_the_tool(sim):
    talk = GlideTalk(sim.home, sim.cfg)
    assert "ocean, medium" in await run_tool(
        talk, {"action": "start", "target": "Lamp One", "palette": "Ozean", "speed": "medium"}
    )
    assert "Lamp One (ocean, medium)" in await sim.home.status_text()
    assert "choose from" in await run_tool(talk, {"action": "start", "palette": "neon"})
    assert "No light" in await run_tool(talk, {"action": "start", "target": "zzz"})
    assert await run_tool(talk, {"action": "stop"}) == LINES["en"]["off"]


@pytest.mark.parametrize("role", [ROLE_OWNER, ROLE_KIOSK])
async def test_the_app_and_the_kiosk_page_can_set_it(sim, tmp_path, role):
    devices = DeviceStore(tmp_path / "devices.db")
    head, _, _ = pair(devices, "Phone", role=role)
    app = FastAPI()
    app.include_router(app_api_router(AppChannel(AppLog(tmp_path / "a.db"), USER), devices, home=sim.home))
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test", headers=head) as c:
        got = (await c.get("/api/v1/home")).json()
        assert [p["id"] for p in got["glide"]["palettes"]] == list(PALETTES)
        assert got["groups"][0]["glide"] is None
        body = {"action": "glide", "type": "grouped_light", "id": "g1", "palette": "forest", "speed": "slow"}
        r = await c.post("/api/v1/home", json=body)
        assert r.status_code == 200
        g = r.json()["home"]["groups"][0]
        assert g["glide"] == {"palette": "forest", "speed": "slow"} == g["lights"][0]["glide"]
        assert (await c.post("/api/v1/home", json=body | {"palette": "x"})).status_code == 400
        r = await c.post("/api/v1/home", json=body | {"with": [{"type": "light", "id": "l3"}]})
        assert r.json()["home"]["other_lights"][0]["glide"]["palette"] == "forest"
        assert {e["n"] for e in sim.glide.state.read()["lamps"].values()} == {0, 1}
        assert (await c.post("/api/v1/home", json=body | {"with": "l3"})).status_code == 400
        assert (await c.post("/api/v1/home", json=body | {"palette": 1})).status_code == 400
        assert (await c.post("/api/v1/home", json=body | {"type": "light", "id": "l2"})).status_code == 400
        r = await c.post(
            "/api/v1/home", json={"action": "glide", "type": "grouped_light", "id": "g1", "on": False}
        )
        assert r.json()["home"]["groups"][0]["glide"] is None


def test_the_feature_wires_it(tmp_path):
    from personal_claude_assistant.config import Settings

    f, home = ColourGlideFeature(), PartyBridge().home()
    cfg = SmarthomeConfig(enabled=True)
    assert f.enabled(cfg) and not f.enabled(SmarthomeConfig())
    ctx = FeatureContext(Settings(), {}, tmp_path)
    assert f.build(ctx, cfg) is None
    ctx.services["smarthome"] = home
    assert f.build(ctx, cfg) is home.glide
    assert home.glide.state.folder == tmp_path / "hue"
    assert f.mcp_servers()["homeglide"][1] == ["mcp__homeglide__light_glide"]
    assert len(f.intercepts()) == len(f.background()) == 1


def test_white_is_not_mistaken_for_a_warm_glide():
    """Choosing white in the Hue app is seen as another choice, also by a loop that just took over."""
    c = [clamp(x) for x in PALETTES["candle"].xy]
    white = (0.5019, 0.4152)  # what a lamp reports for its warmest white, 454 mirek
    assert parse_color("warm") == (None, 454)
    assert min(along(white, c[n - 1], c[n])[1] for n in range(len(c))) > glide_mod.NEAR
