"""Find my phone: ring command, honest no-delivery text, permission rule, rate limit, API routes."""

import asyncio
from types import SimpleNamespace

import httpx
import pytest
from fastapi import APIRouter, FastAPI

from personal_claude_assistant.connections.commands import CommandQueue
from personal_claude_assistant.core.feature import ApiDeps
from personal_claude_assistant.findphone.feature import FindPhoneFeature
from personal_claude_assistant.findphone.service import NOT_REACHABLE, FindPhoneService, authorize


class Chan:
    def __init__(self, online=True, ack=None):
        self.online, self.ack, self.sent, self.q = online, ack, [], None

    def has_listeners(self):
        return self.online

    def broadcast(self, type_, data):
        self.sent.append((type_, data))
        if self.ack is not None and type_ == "command":
            asyncio.get_running_loop().call_soon(self.q.ack, data["id"], self.ack)


class Clock:
    t = 100.0

    def __call__(self):
        return self.t


def make(tmp_path, **kw):
    chan = Chan(**kw)
    q = CommandQueue(tmp_path / "c.db")
    q.bind(chan)
    chan.q = q
    clock = Clock()
    return FindPhoneService(q, ack_seconds=0.05, min_interval=10, auto_stop=60, clock=clock), chan, clock


async def test_ring_acked(tmp_path):
    svc, chan, _ = make(tmp_path, ack={"ok": True, "device": "Pixel"})
    res = await svc.ring("Pixel")
    assert res.ok and "ringing" in res.text and "Pixel" in res.text
    kind, data = chan.sent[0]
    assert data["type"] == "phone.ring" and data["payload"] == {
        "seconds": 60,
        "by": "self",
        "device": "Pixel",
    }


async def test_offline_never_claims_success(tmp_path):
    svc, chan, _ = make(tmp_path, online=False)
    res = await svc.ring()
    assert not res.ok and res.text == NOT_REACHABLE and res.status == 502
    assert chan.sent == []


async def test_no_ack_is_not_success(tmp_path):
    svc, _, _ = make(tmp_path, ack=None)  # stream open, phone never answers
    res = await svc.ring()
    assert not res.ok and "nothing is ringing" in res.text


async def test_phone_error_reported(tmp_path):
    svc, _, _ = make(tmp_path, ack={"ok": False, "error": "no such device"})
    res = await svc.ring()
    assert not res.ok and "no such device" in res.text


async def test_rate_limit_and_stop(tmp_path):
    svc, _, clock = make(tmp_path, ack={"ok": True})
    assert (await svc.ring()).ok
    again = await svc.ring()
    assert not again.ok and again.status == 429
    assert (await svc.stop()).ok  # stopping is never rate limited
    clock.t += 11
    assert (await svc.ring()).ok


async def test_stop_offline(tmp_path):
    svc, _, _ = make(tmp_path, online=False)
    res = await svc.stop()
    assert not res.ok and "could not reach" in res.text


def test_authorize_admin_gets_no_exception():
    assert authorize("me", "me") is None
    assert authorize("admin", "sam") is not None
    assert authorize("admin", "sam", allow_others=True) is None


async def test_other_users_phone_refused(tmp_path):
    svc, chan, _ = make(tmp_path, ack={"ok": True})
    res = await svc.ring("", requester="admin", owner="sam")
    assert not res.ok and res.status == 403 and chan.sent == []


async def test_tool_and_command(tmp_path):
    svc, _, _ = make(tmp_path, ack={"ok": True})
    f = FindPhoneFeature()
    f.svc = svc
    server, names = f.mcp_servers()["findphone"]
    assert names == ["mcp__findphone__find_phone"]
    out = await f.commands()["findphone"](None, "")
    assert "ringing" in out
    assert "wait" in await f.commands()["findphone"](None, "")  # second one is rate limited
    assert "Stopped" in await f.commands()["findphone"](None, "stop")


async def test_api_routes(tmp_path):
    svc, _, clock = make(tmp_path, ack={"ok": True})
    f = FindPhoneFeature()
    f.svc = svc
    router = APIRouter()
    f.api_routes(router, ApiDeps(auth=lambda: SimpleNamespace(user_id="me")))
    app = FastAPI()
    app.include_router(router)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        r = await c.post("/devices/ring", json={})
        assert r.status_code == 200 and r.json()["ok"]
        assert (await c.post("/devices/ring", json={})).status_code == 429
        clock.t += 11
        assert (await c.post("/devices/ring", json={"user": "sam"})).status_code == 403
        assert (await c.post("/devices/ring/stop")).status_code == 200


@pytest.mark.parametrize("name", ["findphone"])
def test_registered(name):
    from personal_claude_assistant.core.features_registry import BUILTIN

    assert any(n.startswith("findphone.") for n in BUILTIN)
