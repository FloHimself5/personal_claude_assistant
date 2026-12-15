"""Plug energy insights (kWh per day/week, standby) and generic appliance alerts."""

from datetime import UTC, datetime, timedelta

import pytest

from personal_claude_assistant.config import PlugAlertConfig
from personal_claude_assistant.plugs.alerts import PlugAlerts
from personal_claude_assistant.plugs.energy import energy_report, energy_text, weekly_line
from personal_claude_assistant.plugs.readings import ReadingsStore

NOW = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)


def fill(
    store: ReadingsStore, plug: str, start: datetime, powers: list[float], on: bool = True, step=60
) -> None:
    for i, w in enumerate(powers):
        ts = (start + timedelta(seconds=step * i)).isoformat(timespec="seconds")
        store.add({"name": plug, "reachable": True, "on": on, "power_w": w}, ts)


def test_energy_integrates_per_day_and_caps_gaps():
    store = ReadingsStore(":memory:")
    fill(store, "Oven", NOW - timedelta(days=1, hours=1), [600.0] * 61)  # 1 h at 600 W yesterday
    fill(store, "Oven", NOW - timedelta(hours=3), [1000.0, 1000.0])  # 1 min at 1 kW
    fill(store, "Oven", NOW - timedelta(hours=1), [1000.0])  # 2 h hole before: not integrated
    r = energy_report(store, "Oven", 3, UTC, NOW)["Oven"]
    by_day = {d["date"]: d["kwh"] for d in r["days"]}
    assert by_day["2026-12-14"] == pytest.approx(0.6, abs=0.001)
    assert by_day["2026-12-15"] == pytest.approx(1000 / 60 / 1000, abs=0.001)
    assert r["total_kwh"] == pytest.approx(0.6167, abs=0.002)
    assert sum(w["kwh"] for w in r["weeks"]) == pytest.approx(r["total_kwh"], abs=0.001)
    assert "Oven" in energy_text({"Oven": r})


def test_standby_is_lowest_sustained_power_and_off_relay_ignored():
    store = ReadingsStore(":memory:")
    fill(store, "TV", NOW - timedelta(hours=3), [80.0] * 5 + [2.0, 9.0, 2.0, 2.0, 2.0, 2.0, 2.0] + [80.0])
    fill(store, "Lamp", NOW - timedelta(hours=3), [0.0] * 8, on=False)
    rep = energy_report(store, "", 1, UTC, NOW)
    assert rep["TV"]["standby_w"] == 2.0  # five 2 W readings in a row; the 9 W blip does not count
    assert rep["Lamp"]["standby_w"] is None
    line = weekly_line(rep)
    assert line.startswith("Plugs, last 7 days: TV") and "standby: TV 2 W" in line
    assert weekly_line({}) == ""


class Sink:
    def __init__(self) -> None:
        self.sent: list[tuple[str, dict | None, dict]] = []

    async def __call__(self, text, actions=None, **kw):
        self.sent.append((text, actions, kw))


class Clock:
    t = 1000.0

    def __call__(self) -> float:
        return self.t


def alerts_for(cfgs, away=lambda: False, lang="en"):
    sink, clock, off = Sink(), Clock(), []

    async def switch_off(name):
        off.append(name)

    return PlugAlerts(cfgs, sink, away, switch_off, lambda: lang, clock), sink, clock, off


def st(name, w, reachable=True):
    return {"name": name, "reachable": reachable, "power_w": w}


async def test_cycle_done_edge_triggered_once():
    cfg = PlugAlertConfig(plug="Washer", enabled=True, label="Washer", start_minutes=1, done_minutes=2)
    a, sink, clock, _ = alerts_for([cfg])
    for w, dt in [(100, 0), (100, 60), (100, 600), (2, 60), (2, 60), (2, 60), (2, 60)]:
        clock.t += dt
        await a.observe(st("Washer", w))
    assert [s[0] for s in sink.sent] == ["Washer is done."]
    clock.t += 600
    await a.observe(st("Washer", 2))  # idle stays idle: no second notice
    assert len(sink.sent) == 1


async def test_cycle_needs_sustained_start_and_ignores_offline():
    cfg = PlugAlertConfig(plug="Washer", enabled=True, start_minutes=2, done_minutes=1)
    a, sink, clock, _ = alerts_for([cfg])
    await a.observe(st("Washer", 100))
    clock.t += 30
    await a.observe(st("Washer", 1))  # blip: never counted as a cycle
    clock.t += 600
    await a.observe(st("Washer", 1))
    await a.observe(st("Washer", None, reachable=False))
    assert sink.sent == []


async def test_disabled_by_default():
    a, sink, clock, _ = alerts_for([PlugAlertConfig(plug="Washer")])
    assert a.alerts == []
    await a.observe(st("Washer", 500))
    assert sink.sent == []


async def test_still_on_asks_only_when_away_and_switches_off_german():
    away = [False]
    cfg = PlugAlertConfig(plug="Iron", kind="still_on", enabled=True, above_w=20, minutes=5)
    a, sink, clock, off = alerts_for([cfg], lambda: away[0], "de")
    await a.observe(st("Iron", 900))
    clock.t += 900
    await a.observe(st("Iron", 900))
    assert sink.sent == []  # someone is home
    away[0] = True
    await a.observe(st("Iron", 900))
    clock.t += 301
    await a.observe(st("Iron", 900))
    await a.observe(st("Iron", 900))  # latched: once
    assert len(sink.sent) == 1
    text, actions, kw = sink.sent[0]
    assert "niemand ist zu Hause" in text and kw["kind"] == "nudge"
    await actions["Ausschalten"]()
    assert off == ["Iron"] and "ausgeschaltet" in sink.sent[-1][0]
    await a.observe(st("Iron", 0))  # re-armed after the load drops
    assert a._st[0].latched is False


async def test_energy_command_endpoint_tool_and_collector():
    from test_plug_readings import _client

    from personal_claude_assistant.core.interfaces import IncomingMessage
    from personal_claude_assistant.plugs.tools import plug_tools

    store = ReadingsStore(":memory:")
    now = datetime.now(UTC)
    fill(store, "Desk", now - timedelta(hours=2), [100.0] * 31)
    f, c = _client(store)
    msg = IncomingMessage(channel="t", chat_id="1", user_id="u", text="")
    out = await f.commands()["plug"](msg, "energy desk 2")
    assert "Desk: 0.050 kWh" in out
    assert "unknown plug" in await f.commands()["plug"](msg, "energy oven")
    body = c.get("/plugs/energy", params={"days": 2}).json()["energy"]
    assert body["Desk"]["total_kwh"] == pytest.approx(0.05, abs=0.002)
    assert c.get("/plugs/energy", params={"days": 0}).status_code == 422
    tools = plug_tools(f.svc, None, store, None)
    energy = next(t for t in tools if t.name == "plug_energy")
    assert "Desk" in (await energy.handler({"days": 2}))["content"][0]["text"]
    ctx = type("Ctx", (), {"now": now})()
    assert (await f.collectors()["plugs"](ctx, "weekly"))[0].startswith("Plugs, last 7 days: Desk")
    assert await f.collectors()["plugs"](ctx, "briefing") is None
