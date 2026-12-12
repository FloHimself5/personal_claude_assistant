"""Plug power drives lights: edge-triggered rules with a fake Shelly transport and a fake home service."""

import httpx
import pytest

from personal_claude_assistant.config import PlugRuleConfig, PlugsConfig
from personal_claude_assistant.plugs.rules import PlugRules
from personal_claude_assistant.plugs.sampler import sample_once
from personal_claude_assistant.plugs.service import PlugService


class FakeTv:
    def __init__(self) -> None:
        self.power, self.on, self.down = 0.0, True, False

    def __call__(self, req: httpx.Request) -> httpx.Response:
        if self.down:
            raise httpx.ConnectTimeout("t")
        if req.url.path == "/rpc/Shelly.GetDeviceInfo":
            return httpx.Response(200, json={"gen": 3})
        return httpx.Response(200, json={"output": self.on, "apower": self.power, "aenergy": {"total": 1.0}})


class FakeHome:
    def __init__(self) -> None:
        self.calls: list[tuple[str, bool | None]] = []

    async def set(self, target: str, on: bool | None = None) -> str:
        self.calls.append((target, on))
        return "ok"


class Clock:
    t = 1000.0

    def __call__(self) -> float:
        return self.t


def setup(**kw):
    tv, home, clock = FakeTv(), FakeHome(), Clock()
    cfg = PlugsConfig(enabled=True, devices=[{"name": "TV", "host": "tv.invalid"}])
    svc = PlugService(cfg, httpx.MockTransport(tv))
    rules = PlugRules([PlugRuleConfig(plug="TV", lights="TV lights", **kw)], home, clock)
    return tv, home, clock, svc, rules


async def tick(svc, rules, clock, dt=10.0):
    clock.t += dt
    await sample_once(svc, None, rules)


async def test_startup_does_not_act_then_edges_fire_once():
    tv, home, clock, svc, rules = setup(off_delay_seconds=30)
    tv.power = 50
    await tick(svc, rules, clock)  # initialise as on
    assert home.calls == []
    tv.power = 0.5
    await tick(svc, rules, clock)  # off pending
    await tick(svc, rules, clock, dt=20)
    assert home.calls == []
    await tick(svc, rules, clock, dt=15)  # 35 s below threshold
    assert home.calls == [("TV lights", False)]
    for _ in range(5):  # no repeated sends while it stays off
        await tick(svc, rules, clock, dt=60)
    assert home.calls == [("TV lights", False)]
    tv.power = 40
    await tick(svc, rules, clock)  # on edge, no delay
    assert home.calls == [("TV lights", False), ("TV lights", True)]
    await tick(svc, rules, clock)
    assert len(home.calls) == 2


async def test_startup_off_does_not_switch_lights():
    tv, home, clock, svc, rules = setup()
    tv.power = 0
    for _ in range(5):
        await tick(svc, rules, clock, dt=60)
    assert home.calls == []


async def test_off_delay_dip_resets():
    tv, home, clock, svc, rules = setup(off_delay_seconds=30)
    tv.power = 50
    await tick(svc, rules, clock)
    tv.power = 1
    await tick(svc, rules, clock, dt=20)
    tv.power = 50  # rebooting dip ends
    await tick(svc, rules, clock, dt=20)
    tv.power = 1
    await tick(svc, rules, clock, dt=20)
    await tick(svc, rules, clock, dt=20)
    assert home.calls == []  # never 30 s continuous


async def test_hysteresis_band_keeps_state():
    tv, home, clock, svc, rules = setup(off_delay_seconds=0, on_above_w=8, off_below_w=3)
    tv.power = 50
    await tick(svc, rules, clock)
    tv.power = 5  # inside the band: still on
    await tick(svc, rules, clock)
    assert home.calls == []
    tv.power = 2
    await tick(svc, rules, clock)
    assert home.calls == [("TV lights", False)]
    tv.power = 5  # band again: still off, no on edge
    await tick(svc, rules, clock)
    assert home.calls == [("TV lights", False)]


async def test_unreachable_never_counts_as_off():
    tv, home, clock, svc, rules = setup(off_delay_seconds=0)
    tv.power = 50
    await tick(svc, rules, clock)
    tv.down = True
    for _ in range(3):
        await tick(svc, rules, clock, dt=60)
    assert home.calls == []
    tv.down = False
    await tick(svc, rules, clock)
    assert home.calls == []


async def test_relay_off_counts_as_off():
    tv, home, clock, svc, rules = setup(off_delay_seconds=0)
    tv.power = 50
    await tick(svc, rules, clock)
    tv.on, tv.power = False, 50
    await tick(svc, rules, clock)
    assert home.calls == [("TV lights", False)]


async def test_pause_suppresses_but_tracks_state():
    tv, home, clock, svc, rules = setup(off_delay_seconds=0)
    tv.power = 50
    await tick(svc, rules, clock)
    assert "paused for 2.0 h" in rules.pause("tv lights", 7200)
    tv.power = 0
    await tick(svc, rules, clock)
    assert home.calls == []
    assert "paused" in rules.lines()[0] and "device off" in rules.lines()[0]
    rules.pause("TV", 0)
    await tick(svc, rules, clock, dt=60)
    assert home.calls == []  # edge already consumed, nothing forced afterwards
    assert "unknown rule" in rules.pause("nope", 60)


async def test_disabled_rule_and_failing_home():
    tv, home, clock, svc, _ = setup()
    off = PlugRules([PlugRuleConfig(plug="TV", lights="x", enabled=False)], home, clock)
    tv.power = 50
    await tick(svc, off, clock)
    tv.power = 0
    await tick(svc, off, clock, dt=100)
    assert home.calls == []

    class Boom:
        async def set(self, target, on=None):
            raise RuntimeError("bridge down")

    r = PlugRules([PlugRuleConfig(plug="TV", lights="x", off_delay_seconds=0)], Boom(), clock)
    tv.power = 50
    await tick(svc, r, clock)
    tv.power = 0
    await tick(svc, r, clock)  # must not raise


def test_config_band_validated():
    with pytest.raises(ValueError):
        PlugRuleConfig(plug="TV", lights="x", on_above_w=2, off_below_w=5)


async def test_fast_rules_runner_switches_lights_without_delay():
    import asyncio

    from personal_claude_assistant.plugs.sampler import make_rules_runner

    tv, home, _clock, svc, rules = setup(off_delay_seconds=0)
    tv.power = 50
    stop = asyncio.Event()
    task = asyncio.create_task(make_rules_runner(svc, rules, 0.01)(stop))
    await asyncio.sleep(0.05)  # initialised as on, no action
    assert home.calls == []
    tv.power = 0.5
    await asyncio.sleep(0.1)
    tv.power = 50
    await asyncio.sleep(0.1)
    stop.set()
    await task
    assert home.calls == [("TV lights", False), ("TV lights", True)]
