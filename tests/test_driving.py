"""Driving mode: shared state file, the agent hint, notices held while driving, the app endpoint."""

from datetime import UTC, datetime

import httpx
import pytest
from fastapi import FastAPI

from personal_claude_assistant.app_api.api import app_api_router
from personal_claude_assistant.app_api.devices import DeviceStore
from personal_claude_assistant.channels.app_ch import AppChannel
from personal_claude_assistant.channels.app_log import AppLog
from personal_claude_assistant.core.driving import HINT, MAX_AGE, DrivingState
from personal_claude_assistant.core.notice import make_notice
from personal_claude_assistant.core.noticegate import NoticeGate

NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)


def test_state_roundtrip_and_expiry(tmp_path):
    t = [1000.0]
    d = DrivingState(tmp_path / "d.json", clock=lambda: t[0])
    assert not d.on and d.hint() is None
    d.set(True)
    assert d.on and d.hint() == HINT
    t[0] += MAX_AGE + 1  # the phone never said "off": it expires by itself
    assert not d.on
    d.set(True)
    d.set(False)
    assert not d.on
    (tmp_path / "d.json").write_text("garbage")
    assert not d.on


async def test_gate_holds_non_urgent_while_driving_and_releases_after(tmp_path):
    d = DrivingState(tmp_path / "d.json")
    g = NoticeGate(tmp_path / "n.db", "", [], UTC, "en", lambda: NOW, driving=d)
    d.set(True)
    assert g.consider("digest me", make_notice("report", "whenever"))
    assert g.consider("for you", make_notice("nudge", "for_you"))
    assert not g.consider("tight", make_notice("time_critical", "act_now"))
    assert not g.consider("danger", make_notice("safety", "act_now"))
    assert not g.consider("approve?", make_notice("needs_you", "act_now"))
    assert not g.consider("reply", make_notice("conversation", "for_you"))
    assert not g.due(NOW)  # still driving
    sent: list[str] = []

    async def send(text, notice=None):
        sent.append(text)

    assert not await g.release(send)
    d.set(False)
    assert g.due(NOW)
    assert await g.release(send)
    assert len(sent) == 1 and "digest me" in sent[0] and "for you" in sent[0]
    assert not g.due(NOW)


async def test_agent_turn_gets_the_hint_not_the_system_prompt(tmp_path):
    from personal_claude_assistant.core.agent import MasterAgent

    agent = object.__new__(MasterAgent)
    agent.context_provider = None
    agent.driving = DrivingState(tmp_path / "d.json")
    assert await MasterAgent._context_line(agent, "k", NOW, True) is None
    agent.driving.set(True)
    assert await MasterAgent._context_line(agent, "k", NOW, True) == HINT


@pytest.fixture
def parts(tmp_path):
    log = AppLog(tmp_path / "app.db")
    ch = AppChannel(log, "42")
    devices = DeviceStore(tmp_path / "app.db")
    yield ch, devices
    log.close()
    devices.close()


async def test_driving_endpoint(parts, tmp_path):
    ch, devices = parts
    code, _ = devices.new_code("42")
    token, _ = devices.redeem(code, "Pixel")
    auth = {"Authorization": f"Bearer {token}"}
    app = FastAPI()
    f = tmp_path / "driving.json"
    app.include_router(app_api_router(ch, devices, driving_file=f))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        assert (await c.post("/api/v1/context/driving", json={"on": True})).status_code == 401
        r = await c.post("/api/v1/context/driving", json={"on": True}, headers=auth)
        assert r.json() == {"on": True} and DrivingState(f).on
        assert (await c.get("/api/v1/context/driving", headers=auth)).json() == {"on": True}
        assert (await c.post("/api/v1/context/driving", json={"on": "yes"}, headers=auth)).status_code == 400
        await c.post("/api/v1/context/driving", json={"on": False}, headers=auth)
        assert not DrivingState(f).on
