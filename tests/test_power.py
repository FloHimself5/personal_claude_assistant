"""Battery warning and "I was offline" notice: a fake power_supply folder, fake clocks, fake posts."""

from __future__ import annotations

import asyncio
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from fakes import Clock, DtClock

from personal_claude_assistant.config import PowerConfig
from personal_claude_assistant.core.feature import FeatureContext
from personal_claude_assistant.core.notice import make_notice
from personal_claude_assistant.core.noticegate import NoticeGate
from personal_claude_assistant.power.feature import PowerFeature
from personal_claude_assistant.power.service import OutageWatch, PowerWatch
from personal_claude_assistant.power.supply import read_power

BERLIN = ZoneInfo("Europe/Berlin")


def supply(root: Path, name: str, **values) -> None:
    d = root / name
    d.mkdir(parents=True, exist_ok=True)
    for k, v in values.items():
        (d / k).write_text(f"{v}\n")


def battery(root: Path, status: str, percent: int, plugged: bool) -> None:
    supply(root, "ACAD", type="Mains", online=int(plugged))
    supply(root, "BAT1", type="Battery", status=status, capacity=percent, present=1)


class Posts:
    def __init__(self) -> None:
        self.got: list[tuple[str, bool]] = []
        self.fail = False

    async def __call__(self, text: str, urgent: bool) -> None:
        if self.fail:
            raise RuntimeError("no channel")
        self.got.append((text, urgent))


# ---- reading ----


def test_no_battery_means_nothing(tmp_path):
    assert read_power(tmp_path / "missing") is None  # macOS, Windows, many containers
    assert read_power(tmp_path) is None  # Raspberry Pi: an empty folder
    supply(tmp_path, "AC", type="Mains", online=1)
    supply(tmp_path, "pad", type="Battery", scope="Device", status="Discharging", capacity=5)
    supply(tmp_path, "BAT9", type="Battery", present=0, status="Unknown")
    assert read_power(tmp_path) is None  # desktop with a game controller and an empty battery bay


def test_reads_battery_and_charger(tmp_path):
    battery(tmp_path, "Discharging", 87, plugged=False)
    p = read_power(tmp_path)
    assert p.on_battery and p.percent == 87
    battery(tmp_path, "Discharging", 87, plugged=True)
    assert not read_power(tmp_path).on_battery
    battery(tmp_path, "Unknown", 87, plugged=False)
    assert not read_power(tmp_path).known


def test_percent_from_energy_and_usb_port_is_no_charger(tmp_path):
    supply(tmp_path, "BAT0", type="Battery", status="Discharging", energy_now=30, energy_full=40)
    supply(tmp_path, "usbc", type="USB", online=1)
    p = read_power(tmp_path)
    assert p.on_battery and p.percent == 75


# ---- battery notices ----


@pytest.fixture
def env(tmp_path):
    root, clock, posts = tmp_path / "ps", Clock(), Posts()
    battery(root, "Full", 100, plugged=True)

    def make() -> PowerWatch:
        return PowerWatch(
            PowerConfig(), tmp_path / "power.json", posts, "en", read=lambda: read_power(root), clock=clock
        )

    return root, clock, posts, make


async def test_a_power_cut_from_plug_to_plug(env):
    root, clock, posts, make = env
    w = make()
    assert await w.tick() == ""
    battery(root, "Discharging", 88, plugged=False)
    for _ in range(5):
        assert await w.tick() == ""
        clock.mins(1)
    battery(root, "Discharging", 87, plugged=False)
    assert await w.tick() == "battery"
    assert posts.got == [("The server is running on battery (87%). Is it plugged in?", False)]
    clock.mins(120)
    assert await w.tick() == ""
    w = make()  # a restart repeats nothing
    assert await w.tick() == ""
    battery(root, "Discharging", 30, plugged=False)
    assert await w.tick() == "low"
    assert posts.got[-1][1] is True and "30%" in posts.got[-1][0]
    battery(root, "Discharging", 12, plugged=False)
    clock.mins(30)
    assert await make().tick() == ""
    w = make()
    battery(root, "Charging", 12, plugged=True)
    assert await w.tick() == ""
    clock.mins(1)
    assert await w.tick() == "back"
    assert posts.got[-1] == ("The server has power again (battery 12%).", False)
    clock.mins(60)
    assert await w.tick() == "" and len(posts.got) == 3


async def test_a_short_unplug_is_silent(env):
    root, clock, posts, make = env
    w = make()
    battery(root, "Discharging", 90, plugged=False)
    await w.tick()
    clock.mins(3)
    battery(root, "Charging", 89, plugged=True)
    await w.tick()
    battery(root, "Discharging", 89, plugged=False)
    clock.mins(3)
    await w.tick()  # counts from here again
    clock.mins(3)
    assert await w.tick() == "" and posts.got == []


async def test_low_from_the_start_is_one_urgent_notice(env):
    root, clock, posts, make = env
    w = make()
    battery(root, "Discharging", 15, plugged=False)
    assert await w.tick() == ""
    clock.mins(1)
    assert await w.tick() == "low"
    clock.mins(30)
    assert await w.tick() == "" and len(posts.got) == 1


async def test_a_notice_nobody_got_is_tried_again(env):
    root, clock, posts, make = env
    w = make()
    battery(root, "Discharging", 15, plugged=False)
    await w.tick()
    clock.mins(1)
    posts.fail = True
    with pytest.raises(RuntimeError):
        await w.tick()
    posts.fail = False
    assert await w.tick() == "low"


async def test_an_unreadable_battery_changes_nothing(env):
    root, clock, posts, make = env
    w = make()
    battery(root, "Discharging", 80, plugged=False)
    await w.tick()
    clock.mins(6)
    assert await w.tick() == "battery"
    battery(root, "Unknown", 80, plugged=False)
    clock.mins(6)
    assert await w.tick() == "" and w.state.warned


# ---- the feature: levels and roles ----


def feature_ctx(tmp_path, role="admin"):
    sent = []

    async def send(text, actions=None, **kw):
        sent.append((text, kw))
        return ["1"]

    settings = SimpleNamespace(
        instance=SimpleNamespace(role=role), notifications=SimpleNamespace(language="en")
    )
    ctx = FeatureContext(settings, {}, tmp_path, tz=BERLIN, notify=SimpleNamespace(send=send))
    return ctx, sent


async def test_only_the_urgent_notice_passes_quiet_hours(tmp_path):
    ctx, sent = feature_ctx(tmp_path)
    f = PowerFeature()
    assert f.build(ctx, PowerConfig()) is f
    await f._say("low", True)
    await f._say("battery", False)
    assert all(kw["audience"] == "system" for _, kw in sent)
    night = DtClock(datetime(2026, 3, 10, 3, 0, tzinfo=BERLIN))
    gate = NoticeGate(tmp_path / "n.db", "22:00-07:00", ["12:30"], BERLIN, clock=night)
    urgent, normal = (make_notice(kw["kind"], kw["tier"]) for _, kw in sent)
    assert gate.holds(urgent) == "" and gate.holds(normal) == "quiet"
    night.now = datetime(2026, 3, 10, 10, 0, tzinfo=BERLIN)
    assert gate.holds(normal) == ""  # by day at once, not in the next digest


def test_a_user_instance_leaves_it_to_the_admin(tmp_path):
    ctx, _ = feature_ctx(tmp_path, role="user")
    assert PowerFeature().build(ctx, PowerConfig()) is None


def test_no_power_folder_no_battery_loop(tmp_path, monkeypatch):
    from personal_claude_assistant.power import feature

    monkeypatch.setattr(feature, "SYSFS", tmp_path / "missing")
    f = PowerFeature()
    f.build(feature_ctx(tmp_path)[0], PowerConfig())
    assert f.watch is None and len(f.background()) == 1


# ---- offline notice ----


def outage(tmp_path, clock, mono, posts, **cfg) -> OutageWatch:
    return OutageWatch(
        PowerConfig(**cfg), tmp_path / "alive.json", posts, "en", BERLIN, clock=clock, mono=mono
    )


def at(*args) -> float:
    return datetime(*args, tzinfo=BERLIN).timestamp()


def test_outage_text_and_ordinary_restart(tmp_path):
    clock, mono, posts = Clock(at(2026, 3, 9, 21, 12)), Clock(0), Posts()
    first = outage(tmp_path, clock, mono, posts)
    assert first.notice() is None  # a new instance
    first.beat()
    clock.t = at(2026, 3, 9, 21, 20)
    assert outage(tmp_path, clock, mono, posts).notice() is None  # restart
    clock.t = at(2026, 3, 9, 22, 0)
    assert outage(tmp_path, clock, mono, posts).notice() == "I was offline from 21:12 to 22:00."
    clock.t = at(2026, 3, 10, 16, 20)
    assert outage(tmp_path, clock, mono, posts).notice() == "I was offline from 09.03. 21:12 to 10.03. 16:20."
    assert outage(tmp_path, clock, mono, posts, outage_notice_minutes=0).notice() is None


def test_outage_with_a_clock_that_is_set_after_the_start(tmp_path):
    clock, mono, posts = Clock(at(2026, 3, 9, 21, 12)), Clock(0), Posts()
    outage(tmp_path, clock, mono, posts).beat()
    w = outage(tmp_path, clock, mono, posts)  # the clock stood still while the power was gone
    mono.advance(120)
    clock.t = at(2026, 3, 10, 16, 22)  # the network time arrived
    assert w.notice() == "I was offline from 09.03. 21:12 to 10.03. 16:20."


async def test_outage_is_told_once_and_again_only_if_nobody_got_it(tmp_path):
    clock, mono, posts = Clock(at(2026, 3, 9, 21, 12)), Clock(0), Posts()
    outage(tmp_path, clock, mono, posts).beat()
    clock.t = at(2026, 3, 9, 23, 0)
    w, stop = outage(tmp_path, clock, mono, posts), asyncio.Event()
    posts.fail = True
    task = asyncio.create_task(w.run(stop, delay=0.001, every=0.001))
    await asyncio.sleep(0.05)
    assert posts.got == []
    posts.fail = False
    await asyncio.sleep(0.05)
    stop.set()
    await asyncio.wait_for(task, 2)
    assert posts.got == [("I was offline from 21:12 to 23:00.", False)]
    assert outage(tmp_path, clock, mono, posts).notice() is None  # alive again
