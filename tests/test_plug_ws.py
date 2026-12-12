"""Shelly websocket push -> plug rules, with a fake websocket transport and a fake home service."""

import asyncio
from contextlib import asynccontextmanager

import httpx

from personal_claude_assistant.config import PlugRuleConfig, PlugsConfig
from personal_claude_assistant.plugs.push import PlugPush
from personal_claude_assistant.plugs.rules import PlugRules
from personal_claude_assistant.plugs.sampler import make_rules_runner
from personal_claude_assistant.plugs.service import PlugService


class FakeHome:
    def __init__(self) -> None:
        self.calls: list[tuple[str, bool | None]] = []

    async def set(self, target: str, on: bool | None = None) -> str:
        self.calls.append((target, on))
        return "ok"


class FakeConn:
    def __init__(self) -> None:
        self.q: asyncio.Queue = asyncio.Queue()
        self.sent: list[dict] = []

    async def send_json(self, data):
        self.sent.append(data)

    def __aiter__(self):
        return self._it()

    async def _it(self):
        while True:
            f = await self.q.get()
            if f is None:  # drop
                return
            yield f


class FakeNet:
    def __init__(self) -> None:
        self.conns: list[FakeConn] = []
        self.refuse = False

    def __call__(self, host: str):
        @asynccontextmanager
        async def cm():
            if self.refuse:
                raise OSError("down")
            c = FakeConn()
            self.conns.append(c)
            yield c

        return cm()


class Http:
    def __init__(self) -> None:
        self.n = 0
        self.power = 50.0

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.n += 1
        if req.url.path == "/rpc/Shelly.GetDeviceInfo":
            return httpx.Response(200, json={"gen": 3})
        return httpx.Response(200, json={"output": True, "apower": self.power})


def build(device=None, **rule):
    http, home, net = Http(), FakeHome(), FakeNet()
    dev = {"name": "TV", "host": "tv.invalid", **(device or {})}
    svc = PlugService(PlugsConfig(enabled=True, devices=[dev]), httpx.MockTransport(http))
    rule = {"off_delay_seconds": 0, **rule}
    rules = PlugRules([PlugRuleConfig(plug="TV", lights="TV lights", **rule)], home)
    push = PlugPush(svc, rules, ["TV"], net, backoff=(0.01, 0.02))
    return http, home, net, svc, rules, push


async def settle(n=50):
    for _ in range(n):
        await asyncio.sleep(0)


def full(power, out=True):
    return {"id": 1, "result": {"switch:0": {"id": 0, "output": out, "apower": power}}}


def notify(**sw):
    return {"method": "NotifyStatus", "params": {"ts": 1, "switch:0": sw}}


async def started(push):
    stop = asyncio.Event()
    t = asyncio.create_task(push.run(stop))
    await settle()
    return stop, t


async def finish(stop, t):
    stop.set()
    await asyncio.wait_for(t, 1)


async def test_push_update_triggers_edge_without_polling():
    http, home, net, svc, rules, push = build()
    stop, t = await started(push)
    c = net.conns[0]
    assert c.sent[0]["method"] == "Shelly.GetStatus"
    await c.q.put(full(50.0))
    await c.q.put(notify(apower=0.0))
    await settle()
    assert home.calls == [("TV lights", False)]
    assert http.n == 0
    await finish(stop, t)


async def test_partial_updates_merge_into_last_status():
    http, home, net, svc, rules, push = build()
    stop, t = await started(push)
    c = net.conns[0]
    await c.q.put(notify(apower=0.0))  # before the full status: ignored
    await c.q.put(full(50.0))
    await c.q.put(notify(voltage=230.0))  # no power field: still on, no edge
    await settle()
    assert home.calls == []
    await c.q.put(notify(apower=0.2))
    await settle()
    assert push._last["TV"]["voltage_v"] == 230.0
    assert push._last["TV"]["power_w"] == 0.2
    assert home.calls == [("TV lights", False)]
    await c.q.put(notify(apower=40.0))
    await settle()
    assert home.calls[-1] == ("TV lights", True)
    await finish(stop, t)


async def test_reconnect_after_drop():
    http, home, net, svc, rules, push = build()
    stop, t = await started(push)
    assert push.is_live("TV")
    await net.conns[0].q.put(None)
    await settle()
    assert not push.is_live("TV")
    await asyncio.sleep(0.05)
    assert len(net.conns) == 2 and push.is_live("TV")
    await net.conns[1].q.put(full(50.0))
    await net.conns[1].q.put(notify(apower=0.0))
    await settle()
    assert home.calls == [("TV lights", False)]
    await finish(stop, t)


async def test_fallback_polling_while_disconnected_and_relaxed_while_live():
    http, home, net, svc, rules, push = build()
    net.refuse = True
    run = make_rules_runner(svc, rules, 0.01, push, relaxed=60)
    stop = asyncio.Event()
    t = asyncio.create_task(run(stop))
    await asyncio.sleep(0.1)
    assert http.n >= 5  # polled fast while the websocket is down
    net.refuse = False
    await asyncio.sleep(0.1)
    assert push.is_live("TV")
    n = http.n
    await asyncio.sleep(0.1)
    assert http.n - n <= 1  # relaxed while connected
    await finish(stop, t)


async def test_password_plug_and_gen1_use_polling_only():
    _, _, net, svc, rules, push = build(device={"password_env": "X_PW"})
    assert push.names == []
    assert build(device={"gen": 1})[5].names == []
    stop, t = await started(push)
    assert net.conns == []
    await finish(stop, t)


async def test_off_delay_still_honoured_via_push():
    http, home, net, svc, rules, push = build(off_delay_seconds=30)
    now = [100.0]
    rules.clock = lambda: now[0]
    stop, t = await started(push)
    c = net.conns[0]
    await c.q.put(full(50.0))
    await c.q.put(notify(apower=0.0))
    await settle()
    assert home.calls == []
    now[0] += 31
    await c.q.put(notify(apower=0.1))
    await settle()
    assert home.calls == [("TV lights", False)]
    await finish(stop, t)
