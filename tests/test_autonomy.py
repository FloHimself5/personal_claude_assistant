"""Autonomy framework: event bus, policy (levels, caps, hard-never, kill switch, adaptive), done-log + undo,
usage gate (A32), loop supervisor (A33) and the phone API."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from types import SimpleNamespace

import httpx
import pytest
from fakes import Clock, FakeNotify
from fastapi import APIRouter, FastAPI

from personal_claude_assistant.core import actions as act
from personal_claude_assistant.core import autonomy as au
from personal_claude_assistant.core import events as ev
from personal_claude_assistant.core.autonomy import ActionKind, Policy, register_kind
from personal_claude_assistant.core.autonomy_service import Autonomy, set_autonomy
from personal_claude_assistant.core.donelog import DoneLog
from personal_claude_assistant.core.supervise import supervise
from personal_claude_assistant.core.usage_gate import UsageGate, set_usage_gate

# ---- event bus ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Ping:
    n: int
    topic: str = "ping"


async def test_bus_by_type_topic_and_star():
    bus = ev.EventBus()
    seen: list[str] = []

    async def a(e):
        seen.append(f"type{e.n}")

    def boom(e):
        raise RuntimeError("x")

    bus.subscribe(Ping, a)
    bus.subscribe(Ping, boom)  # a failing listener never stops the others
    un = bus.subscribe("ping", lambda e: seen.append("topic"))
    bus.subscribe("*", lambda e: seen.append("star"))
    bus.subscribe("other", lambda e: seen.append("never"))
    assert await bus.publish(Ping(1)) == 3
    assert seen == ["type1", "topic", "star"]
    un()
    seen.clear()
    await bus.publish_nowait(Ping(2))
    assert seen == ["type2", "star"]
    assert ev.topic_of(object()) == "object"


async def test_location_bus_forwards_to_core_bus():
    from personal_claude_assistant.location.events import EventBus
    from personal_claude_assistant.location.store import ZoneEvent

    core = ev.reset_bus()
    local, glob = [], []
    lb = EventBus()
    lb.subscribe(lambda e: local.append(e.zone))
    core.subscribe(ZoneEvent, lambda e: glob.append(e.kind))
    await lb.emit(ZoneEvent(1.0, "arrived", "home"))
    assert local == ["home"] and glob == ["arrived"]
    ev.reset_bus()


# ---- policy -------------------------------------------------------------------------------------


@pytest.fixture
def kinds():
    names: list[str] = []

    def reg(kind: ActionKind, do=None, undo=None) -> ActionKind:
        names.append(kind.name)
        return register_kind(kind, do, undo)

    yield reg
    for n in names:
        au.unregister_kind(n)


class FakeLog:
    def __init__(self, undone=0, streak=0, today=0):
        self.undone, self.streak, self.today = undone, streak, today

    def count(self, kind, state, since):
        return self.undone if state == "undone" else self.today

    def approval_streak(self, kind):
        return self.streak


def test_levels_caps_and_lowering(kinds):
    kinds(ActionKind("t.add", reversible=True, max_level="tell", default_level="ask"), undo=lambda p: None)
    pol = Policy()
    assert pol.level_of("t.add") == "ask"
    pol.levels = {"t.add": "silent"}  # raising stops at the cap
    assert pol.level_of("t.add") == "tell"
    pol.levels = {"t.*": "off"}  # globs lower too
    assert pol.level_of("t.add") == "off" and not pol.decide("t.add")
    pol.levels = {"t.*": "off", "t.add": "tell"}  # the exact name wins
    assert pol.decide("t.add").level == "tell"
    assert pol.decide("nope.kind").reason == "unknown kind"


def test_no_inverse_no_act_level(kinds):
    kinds(ActionKind("t.irrev", reversible=False, max_level="silent", default_level="silent"))
    assert Policy().level_of("t.irrev") == "ask"
    kinds(
        ActionKind("t.harmless", reversible=False, harmless=True, max_level="silent", default_level="silent")
    )
    assert Policy().level_of("t.harmless") == "silent"
    with pytest.raises(ValueError):
        register_kind(ActionKind("t.noundo", reversible=True))


def test_hard_never_cannot_be_raised(kinds):
    nop = {"undo": lambda p: None}
    kinds(ActionKind("money.pay_bill", reversible=True, max_level="silent", default_level="silent"), **nop)
    kinds(ActionKind("files.delete_old", reversible=True, max_level="silent", default_level="tell"), **nop)
    kinds(ActionKind("us.partner_mood", reversible=True, max_level="silent", default_level="tell"), **nop)
    kinds(ActionKind("x.reply", reversible=True, max_level="silent", default_level="silent",
                     risks=("send_external",)), **nop)  # fmt: skip
    pol = Policy(levels={"*.*": "silent", "money.pay_bill": "silent"})
    assert pol.level_of("money.pay_bill") == "off" and not pol.decide("money.pay_bill")
    assert pol.level_of("files.delete_old") == "off"
    assert pol.level_of("us.partner_mood") == "off"
    assert pol.level_of("x.reply") == "ask"  # outside mail only with an approval
    assert "pay" in au.get_kind("money.pay_bill").never


def test_kill_switch_keeps_asks(kinds):
    kinds(ActionKind("t.a", reversible=True, max_level="tell", default_level="tell"), undo=lambda p: None)
    kinds(ActionKind("t.b", reversible=False, default_level="ask"))
    pol = Policy(kill_switch=True)
    assert pol.decide("t.a").reason == "autonomy paused"
    assert pol.decide("t.b").allowed
    assert not Policy(enabled=False).decide("t.a")


def test_adaptive_drop_and_suggestion(kinds):
    kinds(ActionKind("t.a", reversible=True, max_level="silent", default_level="tell"), undo=lambda p: None)
    kinds(ActionKind("t.q", reversible=True, max_level="tell", default_level="ask"), undo=lambda p: None)
    pol = Policy(log=FakeLog(undone=3))
    assert pol.level_of("t.a") == "ask" and pol.describe("t.a")["lowered"]
    pol = Policy(log=FakeLog(streak=10))
    assert pol.suggest_raise("t.q") and pol.level_of("t.q") == "ask"  # a suggestion only
    assert not Policy(log=FakeLog(streak=9)).suggest_raise("t.q")


def test_budget_usage_rate_and_hold(kinds):
    kinds(ActionKind("t.m", reversible=True, default_level="tell", uses_model=True, max_per_day=2),
          undo=lambda p: None)  # fmt: skip
    budget = SimpleNamespace(reached=lambda: True)
    assert Policy(budget=lambda: budget).decide("t.m").reason == "daily budget reached"
    usage = UsageGate(lambda: (95.0, None))
    assert Policy(usage=lambda: usage).decide("t.m").reason == "5-hour window nearly used"
    assert Policy(log=FakeLog(today=2)).decide("t.m").reason == "rate cap"
    gate = SimpleNamespace(quiet_now=lambda: True, driving_now=lambda: False)
    d = Policy(gate=gate).decide("t.m")
    assert d.allowed and d.hold == "quiet"


# ---- service: done-log, tell + undo, ask -------------------------------------------------------


class Audit:
    def __init__(self):
        self.rows = []

    def record(self, actor, action, target="", detail=None, result=""):
        self.rows.append((action, target, detail))


@pytest.fixture
def svc(kinds):
    clock = Clock()
    act.set_registry(act.ActionRegistry(clock=clock))
    items: list[str] = []

    async def add(p):
        items.append(p["item"])

    def remove(p):
        items.remove(p["item"])

    kinds(ActionKind("kitchen.t_add", reversible=True, max_level="silent", default_level="tell"), add, remove)
    kinds(ActionKind("kitchen.t_ask", reversible=True, max_level="tell", default_level="ask"), add, remove)
    audit = Audit()
    notify = FakeNotify()
    s = Autonomy(Policy(), DoneLog(clock=clock, audit=audit), notify)
    s.items, s.clock, s.audit, s.notify_ = items, clock, audit, notify
    yield s
    act.set_registry(None)


async def test_tell_records_and_undo_button(svc):
    out = await svc.propose("kitchen.t_add", {"item": "milk"}, title="Milk is out: added")
    assert out.state == "done" and svc.items == ["milk"]
    text, actions, kw = svc.notify_.sent[0]
    assert text == "Milk is out: added" and "Undo" in actions and kw["notice"].tier == "whenever"
    await actions["Undo"]()  # the durable chat button
    assert svc.items == [] and svc.log.get(out.id)["state"] == "undone"
    assert await svc.undo(out.id) == "not_undoable"
    assert [r[0] for r in svc.audit.rows] == ["autonomy.done", "autonomy.undone"]
    assert all("milk" not in str(r) for r in svc.audit.rows)  # counts only, no content


async def test_undo_expires_after_24h(svc):
    svc.policy.levels = {"kitchen.t_add": "silent"}
    out = await svc.propose("kitchen.t_add", {"item": "eggs"}, title="Eggs added")
    assert svc.notify_.sent == []  # silent: no line
    item = svc.feed()[0]
    assert item["can_undo"] and item["level"] == "silent"
    svc.clock.advance(24 * 3600 + 1)
    assert await svc.undo(out.id) == "expired" and svc.items == ["eggs"]
    assert not svc.feed()[0]["can_undo"]
    assert await svc.undo("nope") == "unknown"


async def test_ask_approve_deny_and_inbox(svc):
    out = await svc.propose("kitchen.t_ask", {"item": "rice"}, title="Add rice?")
    assert out.state == "pending" and svc.items == []
    text, choices, kw = svc.notify_.sent[0]
    assert set(choices) == {"Do it", "Skip"} and kw["notice"].inbox == "approval"
    assert await svc.approve(out.id) == "done" and svc.items == ["rice"]
    assert await svc.approve(out.id) == "expired"
    assert svc.feed()[0]["can_undo"]  # an approved action can be undone too
    out2 = await svc.propose("kitchen.t_ask", {"item": "oil"}, title="Add oil?")
    assert await svc.deny(out2.id) == "denied" and "oil" not in svc.items
    svc.notify_.held = True  # quiet hours: the card was held -> the app inbox lists it
    out3 = await svc.propose("kitchen.t_ask", {"item": "salt"}, title="Add salt?")
    pending = [r["id"] for r in svc.log.pending() if not r["card"]]
    assert pending == [out3.id]


async def test_failing_handler_is_recorded(svc, kinds):
    def bad(p):
        raise RuntimeError("x")

    kinds(ActionKind("t.bad", reversible=True, max_level="silent", default_level="silent"), bad, bad)
    out = await svc.propose("t.bad", {}, title="Bad")
    assert out.state == "failed" and svc.log.get(out.id)["state"] == "failed"


async def test_approval_streak_and_undo_counts(svc):
    for i in range(3):
        out = await svc.propose("kitchen.t_add", {"item": f"x{i}"}, title="x")
        await svc.undo(out.id)
    assert svc.policy.level_of("kitchen.t_add") == "ask"  # undone 3 times: one level lower
    for i in range(10):
        out = await svc.propose("kitchen.t_ask", {"item": f"y{i}"}, title="y")
        await svc.approve(out.id)
    assert svc.log.approval_streak("kitchen.t_ask") == 10
    assert svc.policy.suggest_raise("kitchen.t_ask")


# ---- usage gate (A32) ---------------------------------------------------------------------------


async def test_usage_gate_defers_at_90_until_reset(monkeypatch):
    monkeypatch.setattr("personal_claude_assistant.core.usage_gate.MIN_DELAY", 0.001)
    clock = Clock(1000.0)
    reading = {"pct": 92.0, "reset": 1003.0}
    noted = []
    gate = UsageGate(
        lambda: (reading["pct"], reading["reset"]), 90, clock=clock, on_defer=lambda *a: noted.append(a)
    )
    assert gate.deferring() and gate.state()["deferring"]
    assert not UsageGate(lambda: (89.0, None)).deferring()
    assert not UsageGate().deferring()

    async def tick():
        while True:
            await asyncio.sleep(0)
            clock.advance(1)
            if clock() > 1003:
                break

    t = asyncio.create_task(tick())
    gate_task = asyncio.create_task(gate.wait("memory_upkeep", poll=0.001))
    await asyncio.sleep(0.01)
    await t
    assert await asyncio.wait_for(gate_task, 2) is True  # reset passed: the reading no longer counts
    assert noted == [("memory_upkeep", 1003.0)]
    assert gate.state()["waiting"] == []
    reading["pct"] = 50.0
    assert await gate.wait("x") is False


async def test_scheduled_delegation_waits_for_window(monkeypatch):
    from personal_claude_assistant.config import DelegationRoutineConfig
    from personal_claude_assistant.routines.service import RoutineService

    waited = []

    class Gate:
        async def wait(self, label, stop=None):
            waited.append(label)
            return True

    monkeypatch.setattr("personal_claude_assistant.routines.service.usage_gate", lambda: Gate())
    svc = RoutineService.__new__(RoutineService)
    svc.manager = SimpleNamespace(registry={})

    async def over(name):
        return True  # stop right after the gate

    svc._over_budget = over
    d = DelegationRoutineConfig(name="news", agent="a", goal="g", time="07:00")
    await svc._delegate(d)
    assert waited == ["delegation:news"]
    waited.clear()
    await svc._delegate(d.model_copy(update={"deferrable": False}))
    assert waited == []


# ---- supervisor (A33) ---------------------------------------------------------------------------


async def test_supervisor_restarts_then_gives_up(svc):
    set_autonomy(svc)
    runs = []
    alerts = []

    async def loop():
        runs.append(1)
        raise RuntimeError("boom")

    async def alert(text):
        alerts.append(text)

    stop = asyncio.Event()
    await asyncio.wait_for(
        supervise("kitchen-0", loop, stop, service=lambda: svc, alert=alert, backoff=(0.0, 0.0, 0.0)), 2
    )
    assert len(runs) == 4  # first run + 3 restarts in the hour
    assert len(alerts) == 1 and "keeps crashing" in alerts[0]
    restarts = [i for i in svc.feed() if i["kind"] == "system.loop_restart"]
    assert len(restarts) == 3 and restarts[0]["level"] == "silent" and not restarts[0]["can_undo"]
    set_autonomy(None)


async def test_supervisor_normal_end_and_kill_switch(svc):
    calls = []

    async def ok():
        calls.append(1)

    stop = asyncio.Event()
    await supervise("x-0", ok, stop)
    assert calls == [1]
    svc.policy.kill_switch = True
    alerts = []

    async def bad():
        calls.append(2)
        raise ValueError

    async def alert(t):
        alerts.append(t)

    await asyncio.wait_for(supervise("x-1", bad, stop, service=lambda: svc, alert=alert, backoff=(0.0,)), 2)
    assert calls == [1, 2] and "not restarted" in alerts[0]


async def test_supervisor_recovers_without_service():
    n = []

    async def flaky():
        n.append(1)
        if len(n) < 2:
            raise RuntimeError
        return None

    await asyncio.wait_for(supervise("y-0", flaky, asyncio.Event(), backoff=(0.0,)), 2)
    assert len(n) == 2


# ---- feature + phone API -------------------------------------------------------------------------


def _feature(tmp_path, role="admin", name="alex"):
    from personal_claude_assistant.autonomy.feature import AutonomyFeature
    from personal_claude_assistant.config import AutonomyConfig

    settings = SimpleNamespace(
        instance=SimpleNamespace(role=role, name=name, managed=False),
        base_dir=tmp_path,
        data_dir=tmp_path / "data",
        dashboard=SimpleNamespace(plan_usage_file=tmp_path / "none.json"),
    )
    ctx = SimpleNamespace(settings=settings, data_dir=tmp_path / "data", notify=FakeNotify(), agent=None)
    f = AutonomyFeature()
    f.build(ctx, AutonomyConfig(levels={"kitchen.t_add": "silent"}))
    return f


def _client(f):
    from personal_claude_assistant.core.feature import ApiDeps

    app = FastAPI()
    router = APIRouter(prefix="/api/v1")
    f.api_routes(router, ApiDeps(auth=lambda: SimpleNamespace(id="d")))
    app.include_router(router)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


async def test_api_feed_undo_and_decide(tmp_path, kinds):
    act.set_registry(act.ActionRegistry())
    items: list[str] = []
    kinds(ActionKind("kitchen.t_add", reversible=True, max_level="silent", default_level="tell"),
          lambda p: items.append(p["i"]), lambda p: items.remove(p["i"]))  # fmt: skip
    kinds(ActionKind("kitchen.t_ask", reversible=False, default_level="ask"), lambda p: items.append("ask"))
    f = _feature(tmp_path)
    try:
        done = await f.svc.propose("kitchen.t_add", {"i": "milk"}, title="Milk added")
        ask = await f.svc.propose("kitchen.t_ask", {}, title="Do it?")
        async with _client(f) as c:
            r = (await c.get("/api/v1/autonomy/feed")).json()
            assert [i["id"] for i in r["items"]] == [ask.id, done.id]
            assert r["meta"]["usage"]["threshold"] == 90 and r["meta"]["kill_switch"] is False
            assert (await c.post(f"/api/v1/autonomy/undo/{done.id}")).json() == {"state": "undone"}
            assert (await c.post(f"/api/v1/autonomy/undo/{done.id}")).status_code == 409
            assert (await c.post("/api/v1/autonomy/undo/nope")).status_code == 404
            assert (await c.post(f"/api/v1/autonomy/approve/{ask.id}")).json() == {"state": "done"}
            assert (await c.post(f"/api/v1/autonomy/deny/{ask.id}")).status_code == 409
        assert items == ["ask"]
    finally:
        await f.close()
        act.set_registry(None)


async def test_api_levels_own_and_other(tmp_path, monkeypatch, kinds):
    from personal_claude_assistant.instances import overrides
    from personal_claude_assistant.instances.registry import Instance, save

    kinds(
        ActionKind("kitchen.t_add", reversible=True, max_level="tell", default_level="ask"), undo=lambda p: 0
    )
    root = tmp_path / "root"
    monkeypatch.setenv("JARVIS_ROOT", str(root))
    save([Instance("alex", 8001), Instance("sam", 8002)], root)
    (root / "instances" / "sam").mkdir(parents=True)
    own = tmp_path / "own"
    own.mkdir()
    f = _feature(own)
    try:
        async with _client(f) as c:
            r = (await c.get("/api/v1/autonomy/levels")).json()
            k = next(k for k in r["kinds"] if k["name"] == "kitchen.t_add")
            assert k["level"] == "tell" and k["cap"] == "tell"  # configured silent, capped
            assert r["labels"]["kitchen.t_add"] == k["title"]
            body = {"levels": {"kitchen.t_add": "ask"}, "kill_switch": True}
            r = (await c.put("/api/v1/autonomy/levels", json=body)).json()
            assert r["kill_switch"] is True and f.svc.policy.level_of("kitchen.t_add") == "ask"
            assert overrides.load(own)["autonomy.levels"] == {"kitchen.t_add": "ask"}
            bad = await c.put("/api/v1/autonomy/levels", json={"levels": {"kitchen.t_add": "always"}})
            assert bad.status_code == 400
            r = await c.put(
                "/api/v1/autonomy/levels", json={"instance": "sam", "levels": {"kitchen.*": "off"}}
            )
            assert r.json()["restart_needed"] and r.json()["live"] is False
            assert overrides.load(root / "instances" / "sam")["autonomy.levels"] == {"kitchen.*": "off"}
            r = (await c.get("/api/v1/autonomy/levels?instance=sam")).json()
            assert next(k for k in r["kinds"] if k["name"] == "kitchen.t_add")["level"] == "off"
            assert (await c.get("/api/v1/autonomy/levels?instance=ghost")).status_code == 404
    finally:
        await f.close()
    u = _feature(tmp_path / "own", role="user", name="sam")
    try:
        async with _client(u) as c:
            assert (await c.put("/api/v1/autonomy/levels", json={"instance": "alex"})).status_code == 403
            assert (await c.get("/api/v1/autonomy/levels?instance=alex")).status_code == 403
            assert (await c.get("/api/v1/autonomy/levels?instance=sam")).status_code == 200
    finally:
        await u.close()


async def test_auto_command_and_inbox(tmp_path, kinds):
    act.set_registry(act.ActionRegistry())
    kinds(ActionKind("kitchen.t_ask", reversible=False, default_level="ask"))
    f = _feature(tmp_path)
    try:
        f.svc.notify.held = True
        await f.svc.propose("kitchen.t_ask", {}, title="Add rice?")
        assert [i["title"] for i in f.inbox_items()] == ["Add rice?"]
        cmd = f.commands()["auto"]
        assert "paused" in await cmd(None, "off") and f.svc.policy.kill_switch
        assert "paused" in await cmd(None, "")
        assert await cmd(None, "on") == "Autonomy on." and not f.svc.policy.kill_switch
    finally:
        await f.close()
        set_usage_gate(None)
        act.set_registry(None)


def test_registered_builtin():
    from personal_claude_assistant.core.features_registry import BUILTIN

    assert "autonomy.feature:AutonomyFeature" in BUILTIN


def test_every_kind_title_has_german(monkeypatch):
    import personal_claude_assistant.core.notice as notice
    from personal_claude_assistant.core.autonomy import TITLES_DE, ActionKind, kind_title

    monkeypatch.setattr(notice, "stored_language", lambda: "de")
    k = ActionKind("paperwork.file_scan", reversible=True, title="Confident scans file themselves")
    assert kind_title(k) == TITLES_DE["paperwork.file_scan"]
    assert kind_title(ActionKind("x.y", reversible=True, title="T")) == "T"
