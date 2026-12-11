"""POST /help-request: a user app asks its admin for help (topic + text + status note)."""

import httpx
import pytest
from fakes import Clock
from fastapi import FastAPI

from personal_claude_assistant.app_api import help as hr
from personal_claude_assistant.app_api.api import app_api_router
from personal_claude_assistant.app_api.devices import DeviceStore
from personal_claude_assistant.channels.app_ch import AppChannel
from personal_claude_assistant.channels.app_log import AppLog


class FakeMessages:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str]] = []

    def send(self, to, text):
        self.sent.append((to, text))
        return None, "Sent to Alex."


@pytest.fixture
def env(tmp_path):
    clock = Clock()
    log = AppLog(tmp_path / "app.db", keep_events=20, clock=clock)
    ch = AppChannel(log, "42", clock=clock)
    devices = DeviceStore(tmp_path / "app.db", clock=clock)
    code, _ = devices.new_code("42")
    token, _ = devices.redeem(code, "Pixel")
    msgs = FakeMessages()
    app = FastAPI()
    app.include_router(
        app_api_router(
            ch,
            devices,
            version="0.5.3",
            role="user",
            admin_name="Alex",
            messages=msgs,
            clock=clock,
            wall=clock,
        )
    )
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")
    headers = {"Authorization": f"Bearer {token}", "X-App-Version": "0.5.3"}
    yield client, headers, msgs
    log.close()
    devices.close()


async def test_topic_and_text(env):
    c, h, msgs = env
    r = await c.post(
        "/api/v1/help-request", json={"topic": "Kitchen", "text": "Stock\nwon't  load"}, headers=h
    )
    assert r.status_code == 200 and r.json()["ok"]
    assert msgs.sent == [
        ("Alex", "\U0001f198 Help request — Kitchen: Stock won't load · App 0.5.3, server 0.5.3, connected")
    ]


async def test_old_app_empty_body_status_only(env):
    c, h, msgs = env
    r = await c.post("/api/v1/help-request", headers=h)
    assert r.status_code == 200
    assert msgs.sent == [("Alex", "\U0001f198 Help request · App 0.5.3, server 0.5.3, connected")]


@pytest.mark.parametrize(
    "body",
    [
        {"topic": "Kitchen"},
        {"topic": "Kitchen", "text": "  "},
        {"topic": "Kitchen", "text": "x" * 1001},
        {"topic": "Nope", "text": "hi"},
        {"topic": 5, "text": "hi"},
        {"text": 5},
    ],
)
async def test_validation(env, body):
    c, h, msgs = env
    assert (await c.post("/api/v1/help-request", json=body, headers=h)).status_code == 400
    assert msgs.sent == []


async def test_missing_topic_defaults_other_and_limit_ok(env):
    c, h, msgs = env
    assert (await c.post("/api/v1/help-request", json={"text": "x" * 1000}, headers=h)).status_code == 200
    assert "Other: " in msgs.sent[0][1]


async def test_requires_auth(env):
    c, _, _ = env
    assert (await c.post("/api/v1/help-request", json={"text": "hi"})).status_code == 401


def test_parse_and_build():
    assert hr.parse({}) == ("", "")
    assert hr.parse({"topic": "Lidl", "text": " a  b "}) == ("Lidl", "a b")
    assert "server ?" in hr.build("", "", "1", "")
