# ruff: noqa: E501
"""Lights follow you (A29 arrive after dark -> on, A30 everyone left -> off): sunset window, presence combos,
levels, single actor, undo. Fake Hue bridge and fake presence; no network."""

import json
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import pytest
from fakes import Clock, FakeNotify
from test_smarthome import CREDS, FakeBridge

from personal_claude_assistant.config import SmarthomeAutoConfig
from personal_claude_assistant.core import actions as act
from personal_claude_assistant.core.autonomy import Policy, unregister_kind
from personal_claude_assistant.core.autonomy_service import Autonomy, set_autonomy
from personal_claude_assistant.core.donelog import DoneLog
from personal_claude_assistant.location.store import ZoneEvent
from personal_claude_assistant.smarthome.automations import OFF_KIND, ON_KIND, HomeLights, claim
from personal_claude_assistant.smarthome.hue import HueClient
from personal_claude_assistant.smarthome.service import HomeService
from personal_claude_assistant.smarthome.sun import is_dark_window, sunset

TZ = ZoneInfo("Europe/Berlin")
HOME = (51.2, 6.8)


def at(h: int, m: int = 0, day: int = 21, month: int = 12) -> datetime:
    return datetime(2026, month, day, h, m, tzinfo=TZ)


class FakePresence:
    def __init__(self, state: str | None = "away") -> None:
        self.partner = "sam" if state is not None else None
        self.state = state

    def view(self) -> dict:
        return {"state": self.state or "unknown"}


class FakeLocation:
    def __init__(self, pos=HOME) -> None:
        self.pos = pos

    def home_position(self):
        return self.pos


# ---- sunset ------------------------------------------------------------------------------------


def test_sunset_winter_and_summer():
    w = sunset(date(2026, 12, 21), *HOME, TZ)
    s = sunset(date(2026, 6, 21), *HOME, TZ)
    assert (16, 15) <= (w.hour, w.minute) <= (16, 40)
    assert (21, 40) <= (s.hour, s.minute) <= (22, 5)


def test_dark_window_edges():
    assert not is_dark_window(at(12), *HOME)
    assert not is_dark_window(at(16, 0), *HOME)
    assert is_dark_window(at(17), *HOME)
    assert is_dark_window(at(0, 30), *HOME)
    assert not is_dark_window(at(1, 30), *HOME)
    assert not is_dark_window(at(20, 0, month=6), *HOME)  # summer evening is still light
    assert is_dark_window(at(23, 0, month=6), *HOME)


# ---- fixtures ----------------------------------------------------------------------------------


@pytest.fixture
def bridge() -> FakeBridge:
    b = FakeBridge()
    for lt in b.res["light"]:
        lt["on"] = {"on": False}
    return b


@pytest.fixture
def home(bridge) -> HomeService:
    return HomeService(
        HueClient(CREDS, "bridge.test", transport=httpx.MockTransport(bridge.handler), discover=None)
    )


def make_auto(levels: dict | None = None) -> Autonomy:
    act.set_registry(act.ActionRegistry(clock=Clock()))
    a = Autonomy(Policy(levels=levels or {}), DoneLog(clock=Clock()), FakeNotify())
    set_autonomy(a)
    return a


@pytest.fixture
def auto():
    a = make_auto()
    yield a
    set_autonomy(None)
    act.set_registry(None)
    unregister_kind(ON_KIND)
    unregister_kind(OFF_KIND)


def lights(home, now=None, partner="away", pos=HOME, claim_path=None, is_admin=True, **cfg):
    cfg.setdefault("arrive_rooms", ["Raum Über"])
    c = SmarthomeAutoConfig(enabled=True, **cfg)
    hl = HomeLights(
        home,
        c,
        FakeLocation(pos),
        lambda: FakePresence(partner),
        TZ,
        claim_path,
        is_admin,
        lambda: now or at(18),
    )
    hl.register()
    return hl


def set_on(bridge, *ids: str) -> None:
    for lt in bridge.res["light"]:
        lt["on"] = {"on": lt["id"] in ids}


def puts(bridge, prefix: str):
    return [p for p in bridge.puts if p[0].startswith(prefix)]


# ---- A29 arrive --------------------------------------------------------------------------------


async def test_arrive_after_dark_switches_on_and_undo_restores(auto, home, bridge):
    hl = lights(home)
    assert await hl.arrived() == "done"
    assert ("grouped_light/g1", {"on": {"on": True}}) in bridge.puts
    row = auto.log.recent(1)[0]
    assert row["kind"] == ON_KIND and row["level"] == "tell"
    bridge.puts.clear()
    assert await auto.undo(row["id"]) == "undone"
    restored = dict(puts(bridge, "light/"))
    assert restored == {} or all(b["on"] == {"on": False} for b in restored.values())
    assert {p[0] for p in puts(bridge, "light/")} == {"light/l1", "light/l2"}


async def test_arrive_scene_recalled_in_room(auto, home, bridge):
    bridge.res["scene"] = [
        {"id": "s1", "metadata": {"name": "Evening"}, "group": {"rid": "r1"}, "status": {}}
    ]
    hl = lights(home, arrive_scene="Evening")
    assert await hl.arrived() == "done"
    assert ("scene/s1", {"recall": {"action": "active"}}) in bridge.puts


async def test_arrive_skips_in_daylight_lit_or_partner_home(auto, home, bridge):
    assert await lights(home, now=at(12)).arrived() == ""  # not dark yet
    assert await lights(home, now=at(2)).arrived() == ""  # past 01:00
    assert await lights(home, partner="home").arrived() == ""  # someone is home
    set_on(bridge, "l1")
    assert await lights(home).arrived() == ""  # lights already on
    assert await lights(home, pos=None).arrived() == ""  # no saved home: no sunset
    assert not bridge.puts


async def test_arrive_unknown_partner_still_acts_and_nothing_configured_does_nothing(auto, home, bridge):
    assert await lights(home, partner=None).arrived() == "done"
    assert await lights(home, arrive_rooms=[]).arrived() == ""


async def test_arrive_midnight_window(auto, home, bridge):
    assert await lights(home, now=at(0, 30)).arrived() == "done"


# ---- A30 leave ---------------------------------------------------------------------------------


async def test_leave_turns_off_when_partner_away_and_undo_restores(auto, home, bridge):
    set_on(bridge, "l1")
    hl = lights(home, partner="away")
    assert await hl.left() == "done"
    assert any(b == {"on": {"on": False}} for _, b in puts(bridge, "grouped_light/"))
    row = auto.log.recent(1)[0]
    assert row["kind"] == OFF_KIND
    bridge.puts.clear()
    assert await auto.undo(row["id"]) == "undone"
    body = dict(bridge.puts)["light/l1"]
    assert body["on"] == {"on": True} and body["dimming"]["brightness"] == 80.0


@pytest.mark.parametrize(
    "partner,expected",
    [("home", ""), ("away", "done"), ("on_the_way", "done"), ("unknown", ""), ("paused", ""), (None, "")],
)
async def test_leave_presence_combos(auto, home, bridge, partner, expected):
    set_on(bridge, "l1")
    assert await lights(home, partner=partner).left() == expected


async def test_leave_unknown_counts_as_away_when_configured(auto, home, bridge):
    set_on(bridge, "l1")
    assert await lights(home, partner=None, unknown_is_away=True).left() == "done"


async def test_leave_with_rooms_and_nothing_on(auto, home, bridge):
    assert await lights(home, leave_rooms=["Raum Über"]).left() == ""  # all dark already
    set_on(bridge, "l1")
    assert await lights(home, leave_rooms=["Raum Über"]).left() == "done"
    assert ("grouped_light/g1", {"on": {"on": False}}) in bridge.puts


# ---- levels, events, single actor --------------------------------------------------------------


async def test_level_off_blocks_and_ask_queues(home, bridge):
    a = make_auto({ON_KIND: "off", OFF_KIND: "ask"})
    try:
        set_on(bridge, "l1")
        hl = lights(home)
        assert await hl.left() == "pending"
        assert not bridge.puts
        set_on(bridge)
        assert await hl.arrived() == ""
        assert not bridge.puts and a.log.pending()
    finally:
        set_autonomy(None)
        act.set_registry(None)
        unregister_kind(ON_KIND)
        unregister_kind(OFF_KIND)


async def test_on_zone_only_reacts_to_home(auto, home, bridge):
    hl = lights(home)
    await hl.on_zone(ZoneEvent(1.0, "arrived", "work"))
    assert not bridge.puts
    await hl.on_zone(ZoneEvent(1.0, "arrived", "Home"))
    assert bridge.puts


async def test_disabled_flags(auto, home, bridge):
    set_on(bridge, "l1")
    assert await lights(home, leave_off=False).left() == ""
    set_on(bridge)
    assert await lights(home, arrive_on=False).arrived() == ""


async def test_only_admin(auto, home, bridge):
    assert await lights(home, is_admin=False, only_admin=True).arrived() == ""
    assert await lights(home, is_admin=False, only_admin=False).arrived() == "done"


async def test_claim_file_makes_one_instance_act(auto, home, bridge, tmp_path: Path):
    path = tmp_path / "home" / "auto-claims.json"
    set_on(bridge, "l1")
    a = lights(home, partner="away", claim_path=path)
    b = lights(home, partner="away", claim_path=path)  # the other instance, same shared home
    assert await a.left() == "done"
    set_on(bridge, "l1")
    assert await b.left() == ""
    assert OFF_KIND in json.loads(path.read_text())


def test_claim_expires(tmp_path: Path):
    p = tmp_path / "c.json"
    assert claim(p, "k", 60, now=1000.0)
    assert not claim(p, "k", 60, now=1030.0)
    assert claim(p, "k", 60, now=1100.0)
    assert claim(p, "other", 60, now=1030.0)
