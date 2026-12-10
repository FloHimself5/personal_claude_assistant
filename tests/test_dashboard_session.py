"""Companion-app dashboard login: POST /api/v1/dashboard-session -> one-time /app-login nonce -> session
cookie bound to the device (never the master token); expiry, revocation, open-redirect protection."""

from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from personal_claude_assistant.app_api.api import app_api_router
from personal_claude_assistant.app_api.devices import DeviceStore
from personal_claude_assistant.channels.app_ch import AppChannel
from personal_claude_assistant.channels.app_log import AppLog
from personal_claude_assistant.config import Settings
from personal_claude_assistant.core.sessions import SessionStore
from personal_claude_assistant.dashboard.app import COOKIE, create_app, safe_next
from personal_claude_assistant.dashboard.context import DashboardContext
from personal_claude_assistant.dashboard.health import LogBuffer
from personal_claude_assistant.dashboard.sessions import NONCE_TTL, SESSION_TTL, WebSessions
from personal_claude_assistant.delegation.store import JobStore
from personal_claude_assistant.todos.store import TodoStore
from personal_claude_assistant.usage.events import UsageStore

MASTER = "master-token-abc"
USER = "42"


class Clock:
    def __init__(self) -> None:
        self.t = 1_000_000.0

    def __call__(self) -> float:
        return self.t


@pytest.fixture
def env(tmp_path):
    clock = Clock()
    db = tmp_path / "state.db"
    devices = DeviceStore(tmp_path / "app.db", clock=clock)
    log = AppLog(tmp_path / "app.db", keep_events=20, clock=clock)
    ctx = DashboardContext(
        settings=Settings(data_dir=tmp_path),
        usage_store=UsageStore(db),
        job_store=JobStore(db),
        registry={},
        todo_store=TodoStore(db),
        session_store=SessionStore(db),
        health=LogBuffer(),
        token=MASTER,
        started_at=datetime.now().astimezone(),
        web_sessions=WebSessions(clock=clock, is_active=devices.is_active),
    )
    app = create_app(ctx)
    ch = AppChannel(log, USER, clock=clock)
    app.include_router(app_api_router(ch, devices, clock=clock, wall=clock, dashboard=ctx.web_sessions))
    code, _ = devices.new_code(USER)
    token, _ = devices.redeem(code, "Phone")
    with TestClient(app, base_url="https://dash.test") as c:
        yield c, {"Authorization": f"Bearer {token}"}, clock, devices
    log.close()
    devices.close()


def login_path(c, headers) -> str:
    r = c.post("/api/v1/dashboard-session", headers=headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["expires_in"] == 60 and body["url"] == "https://dash.test" + body["path"]
    assert body["path"].startswith("/app-login?t=") and MASTER not in r.text
    return body["path"]


def test_needs_bearer(env):
    c, _, _, _ = env
    assert c.post("/api/v1/dashboard-session").status_code == 401
    assert c.post("/api/v1/dashboard-session", headers={"Authorization": "Bearer nope"}).status_code == 401


def test_status_advertises_dashboard(env):
    c, h, _, _ = env
    assert c.get("/api/v1/status", headers=h).json()["features"]["dashboard"] is True


def test_login_sets_session_cookie_not_master(env):
    c, h, _, _ = env
    assert c.get("/").status_code == 401
    r = c.get(login_path(c, h), follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/"
    cookie = r.cookies.get(COOKIE)
    assert cookie and cookie != MASTER
    assert "httponly" in r.headers["set-cookie"].lower() and "secure" in r.headers["set-cookie"].lower()
    assert c.get("/").status_code == 200
    assert c.get("/panel/todos").status_code == 200


def test_nonce_is_one_time(env):
    c, h, _, _ = env
    path = login_path(c, h)
    assert c.get(path, follow_redirects=False).status_code == 303
    c.cookies.clear()
    assert c.get(path, follow_redirects=False).status_code == 401
    assert c.get("/").status_code == 401


def test_nonce_expires(env):
    c, h, clock, _ = env
    path = login_path(c, h)
    clock.t += NONCE_TTL + 1
    assert c.get(path, follow_redirects=False).status_code == 401


def test_session_expires(env):
    c, h, clock, _ = env
    c.get(login_path(c, h), follow_redirects=False)
    assert c.get("/").status_code == 200
    clock.t += SESSION_TTL + 1
    assert c.get("/").status_code == 401


def test_revoked_device_loses_session_and_nonce(env):
    c, h, _, devices = env
    pending = login_path(c, h)
    c.get(login_path(c, h), follow_redirects=False)
    assert c.get("/").status_code == 200
    devices.revoke("Phone")
    assert c.get("/").status_code == 401
    c.cookies.clear()
    assert c.get(pending, follow_redirects=False).status_code == 401
    assert c.post("/api/v1/dashboard-session", headers=h).status_code == 401


@pytest.mark.parametrize(
    ("target", "expected"),
    [
        ("/files?q=x", "/files?q=x"),
        ("/tasks/abc", "/tasks/abc"),
        ("https://evil.example/", "/"),
        ("//evil.example/x", "/"),
        ("/\\evil.example", "/"),
        ("javascript:alert(1)", "/"),
        ("files", "/"),
        ("/\nx", "/"),
        ("", "/"),
    ],
)
def test_safe_next(target, expected):
    assert safe_next(target) == expected


def test_app_login_next_same_origin_only(env):
    c, h, _, _ = env
    r = c.get(login_path(c, h) + "&next=/files", follow_redirects=False)
    assert r.headers["location"] == "/files"
    r = c.get(login_path(c, h) + "&next=//evil.example/", follow_redirects=False)
    assert r.headers["location"] == "/"


def test_regular_login_supports_next(env):
    c, _, _, _ = env
    r = c.get("/login", params={"token": MASTER, "next": "/files"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/files"
    r = c.get("/login", params={"token": MASTER, "next": "https://evil.example"}, follow_redirects=False)
    assert r.headers["location"] == "/"


def test_session_endpoint_rate_limited(env):
    c, h, _, _ = env
    codes = [c.post("/api/v1/dashboard-session", headers=h).status_code for _ in range(8)]
    assert codes[:6] == [200] * 6 and codes[-1] == 429


def test_failed_logins_throttled(env):
    c, _, clock, _ = env
    codes = [c.get("/app-login", params={"t": f"bad{i}"}).status_code for i in range(22)]
    assert codes[0] == 401 and codes[-1] == 429
    clock.t += 61
    assert c.get("/app-login", params={"t": "bad"}).status_code == 401


def test_without_dashboard_endpoint_is_404(tmp_path):
    clock = Clock()
    devices = DeviceStore(tmp_path / "app.db", clock=clock)
    log = AppLog(tmp_path / "app.db", keep_events=20, clock=clock)
    from fastapi import FastAPI

    app = FastAPI()
    app.include_router(app_api_router(AppChannel(log, USER, clock=clock), devices, clock=clock, wall=clock))
    code, _ = devices.new_code(USER)
    token, _ = devices.redeem(code, "Phone")
    with TestClient(app) as c:
        r = c.post("/api/v1/dashboard-session", headers={"Authorization": f"Bearer {token}"})
        assert r.status_code == 404
    log.close()
    devices.close()


def test_unauth_page_has_marker(env):
    c, _, _, _ = env
    r = c.get("/health-data")
    assert r.status_code == 401
    assert "<meta name=jarvis-auth content=required>" in r.text
    assert r.headers["x-auth-required"] == "dashboard"


def test_sessions_persist_across_instances(tmp_path):
    clock = Clock()
    devices = DeviceStore(tmp_path / "app.db", clock=clock)
    code, _ = devices.new_code(USER)
    _, dev = devices.redeem(code, "Phone")
    dev_id = dev.id
    a = WebSessions(clock=clock, is_active=devices.is_active)
    a.persist_to(tmp_path / "app.db")
    token = a.redeem(a.issue_nonce(dev_id))
    assert token and a.check(token)
    a.close()
    raw = (tmp_path / "app.db").read_bytes()
    assert token.encode() not in raw  # only the hash is stored

    b = WebSessions(clock=clock, is_active=devices.is_active)  # "server restart"
    b.persist_to(tmp_path / "app.db")
    assert b.check(token)
    assert not b.check("forged")
    b.close()

    devices.revoke("Phone")  # revoke still ends it, and drops the row
    c = WebSessions(clock=clock, is_active=devices.is_active)
    c.persist_to(tmp_path / "app.db")
    assert not c.check(token)
    c.close()
    d = WebSessions(clock=clock, is_active=lambda _: True)
    d.persist_to(tmp_path / "app.db")
    assert not d.check(token)
    d.close()
    devices.close()


def test_persisted_session_expires(tmp_path):
    clock = Clock()
    a = WebSessions(clock=clock, is_active=lambda _: True)
    a.persist_to(tmp_path / "app.db")
    token = a.redeem(a.issue_nonce(1))
    a.close()
    clock.t += SESSION_TTL + 1
    b = WebSessions(clock=clock, is_active=lambda _: True)
    b.persist_to(tmp_path / "app.db")  # expired rows are purged on load
    assert not b.sessions and not b.check(token)
    b.close()
