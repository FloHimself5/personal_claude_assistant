"""R09: Claude login from the app. Status check, auth error classifier, the URL + code flow (subprocess
faked), the setup-token paste (never logged / returned, mode 600), admin only, audited. Fakes only."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import stat
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import APIRouter, FastAPI
from httpx import ASGITransport, AsyncClient

from personal_claude_assistant.admin_console.audit import AuditLog
from personal_claude_assistant.claude_login import feature as feat_mod
from personal_claude_assistant.claude_login.feature import ClaudeLoginFeature, _AuthLogWatch
from personal_claude_assistant.claude_login.flow import FAILED, WAITING, LoginFlow, find_url
from personal_claude_assistant.claude_login.service import DEEP_LINK, ClaudeLoginService
from personal_claude_assistant.claude_login.status import (
    TOKEN_VAR,
    LoginStatus,
    check_status,
    cli_env,
    is_auth_error,
    parse_status,
    status_line,
)
from personal_claude_assistant.claude_login.token import (
    TokenError,
    check_token,
    clear_token,
    load_token,
    save_token,
)
from personal_claude_assistant.config import ClaudeLoginConfig, Settings
from personal_claude_assistant.core.feature import ApiDeps, FeatureContext
from personal_claude_assistant.instances import secrets_state

TOKEN = "sk-ant-oat01-" + "A" * 60 + "_SECRETTOKEN"
CODE = "AUTHCODE1234567890#STATEXYZ"
EMAIL = "someone@example.invalid"
LOGGED_IN = json.dumps({
    "loggedIn": True, "authMethod": "claude.ai", "subscriptionType": "max", "email": EMAIL,
    "orgId": "org-123", "loginExpiresAt": "2027-01-01T08:00:00Z",
})  # fmt: skip
LOGGED_OUT = json.dumps({"loggedIn": False})


# ---- classifier / status ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "Invalid API key · Please run /login",
        "Not logged in · Please run /login",
        "OAuth token has expired. Please obtain a new token or refresh your existing token.",
        'API Error: 401 {"error":{"type":"authentication_error","message":"invalid x-api-key"}}',
    ],
)
def test_classifier_spots_auth_errors(text):
    assert is_auth_error(text)


@pytest.mark.parametrize(
    "text",
    [
        "",
        None,
        "Your train leaves at 08:24.",
        "Sorry, that took too long and I stopped.",
        "Here is how logins work: " + "x" * 700 + " not logged in",  # long answers are never classified
    ],
)
def test_classifier_ignores_ordinary_text(text):
    assert not is_auth_error(text)


def test_parse_status_keeps_only_safe_fields():
    st = parse_status(LOGGED_IN)
    assert st.logged_in is True and st.method == "subscription" and st.subscription == "max"
    assert EMAIL not in json.dumps(st.as_dict()) and "org-123" not in json.dumps(st.as_dict())
    assert parse_status(LOGGED_OUT).logged_in is False
    assert parse_status("garbage").logged_in is None
    assert parse_status(json.dumps({"loggedIn": True, "authMethod": "oauth_token"})).method == "token"
    assert parse_status(json.dumps({"loggedIn": True, "authMethod": "api_key"})).method == "api_key"


def test_cli_env_never_carries_an_api_key():
    env = cli_env({"ANTHROPIC_API_KEY": "k", "ANTHROPIC_AUTH_TOKEN": "t", TOKEN_VAR: "x", "PATH": "/bin"})
    assert "ANTHROPIC_API_KEY" not in env and "ANTHROPIC_AUTH_TOKEN" not in env and env[TOKEN_VAR] == "x"
    assert TOKEN_VAR not in cli_env({TOKEN_VAR: "x"}, keep_token=False)


class FakeRun:
    """Fake CLI: ``auth status`` answers ``status``; ``-p`` (the test call) answers ``reply``."""

    def __init__(self, status: str = LOGGED_IN, reply: str = "OK") -> None:
        self.status, self.reply = status, reply
        self.calls: list[tuple[list[str], dict[str, str]]] = []

    async def __call__(self, argv, env, timeout):
        self.calls.append((list(argv), dict(env)))
        if argv[1:3] == ["auth", "status"]:
            return 0, self.status, ""
        if "-p" in argv:
            return 0, self.reply, ""
        raise AssertionError(argv)


async def test_check_status_and_line(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "should-not-pass")
    run = FakeRun()
    st = await check_status("/x/claude", run)
    assert st.logged_in and st.checked_at
    assert "ANTHROPIC_API_KEY" not in run.calls[0][1]
    line = status_line(LoginStatus(True, "subscription", checked_at="2026-12-11T14:05:00+01:00"))
    assert line == "Claude: logged in (subscription) · checked 14:05"
    assert status_line(LoginStatus(False, checked_at="2026-12-11T09:30:00")) == (
        "Claude: not logged in · checked 09:30"
    )
    assert (await check_status(None, run)).logged_in is None


# ---- token ------------------------------------------------------------------------------------------


def test_token_saved_600_used_and_cleared(tmp_path):
    env: dict[str, str] = {}
    path = tmp_path / "admin" / "claude_oauth_token"
    save_token(path, "  " + TOKEN + "\n", env)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert path.read_text() == TOKEN and env[TOKEN_VAR] == TOKEN
    env2: dict[str, str] = {}
    assert load_token(path, env2) and env2[TOKEN_VAR] == TOKEN
    assert not load_token(path, {TOKEN_VAR: "already"})
    assert clear_token(path, env) and not path.exists() and TOKEN_VAR not in env


def test_token_refuses_api_keys_and_junk_without_echoing():
    for bad in ("sk-ant-api03-" + "B" * 40, "short", "has spaces in it " * 3):
        with pytest.raises(TokenError) as e:
            check_token(bad)
        assert bad.strip() not in str(e.value)


# ---- the flow (subprocess faked) ----------------------------------------------------------------------


class FakeSession:
    def __init__(self, chunks: list[str], rc: int = 0) -> None:
        self.chunks, self.rc = list(chunks), rc
        self.written: list[str] = []
        self.killed = False
        self.exited = asyncio.Event()

    async def read(self, timeout):
        if self.chunks:
            return self.chunks.pop(0)
        if self.exited.is_set() or self.killed:
            return ""
        await asyncio.sleep(0.01)
        return None

    async def write(self, text):
        self.written.append(text)
        self.chunks.append(text.replace("\r", "\r\n"))  # the terminal echoes the code
        self.chunks.append("Login successful.\r\n")
        self.exited.set()

    async def wait(self, timeout):
        await asyncio.wait_for(self.exited.wait(), timeout)
        return self.rc

    def kill(self):
        self.killed = True


URL = "https://claude.ai/oauth/authorize?code=true&client_id=abc&state=xyz"
OUTPUT = [
    "\x1b[?25l\x1b[1mBrowser didn't open? Use the url below to sign in:\x1b[0m\r\n\r\n",
    f"\x1b]8;;{URL}\x07{URL}\x1b]8;;\x07\r\n\r\nPaste code here if prompted > ",
]


class Spawner:
    def __init__(self, session: FakeSession) -> None:
        self.session = session
        self.argv: list[str] = []
        self.env: dict[str, str] = {}

    async def __call__(self, argv, env):
        self.argv, self.env = list(argv), dict(env)
        return self.session


def test_find_url_strips_terminal_codes():
    assert find_url("".join(OUTPUT)) == URL
    assert find_url("see https://example.com/help") is None


async def test_flow_url_then_code(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "nope")
    sess = FakeSession(OUTPUT)
    sp = Spawner(sess)
    flow = LoginFlow(lambda: "/x/claude", sp, url_wait_s=2)
    view = await flow.start()
    assert view["state"] == WAITING and view["url"] == URL
    assert sp.argv == ["/x/claude", "auth", "login", "--claudeai"]  # subscription, never --console
    assert "ANTHROPIC_API_KEY" not in sp.env and TOKEN_VAR not in sp.env
    assert (await flow.start())["url"] == URL  # a second start returns the waiting one
    with pytest.raises(ValueError):
        await flow.submit("bad code with spaces")
    assert await flow.submit(CODE) is True
    assert sess.written == [CODE + "\r"] and sess.killed
    assert CODE not in json.dumps(flow.view())


async def test_flow_without_url_fails_and_expires():
    flow = LoginFlow(lambda: "/x/claude", Spawner(FakeSession(["no link here\r\n", ""])), url_wait_s=0.3)
    view = await flow.start()
    assert view["state"] == FAILED and "sign-in link" in view["error"]
    t = [0.0]
    flow = LoginFlow(lambda: "/x/claude", Spawner(FakeSession(OUTPUT)), timeout_s=60, clock=lambda: t[0])
    assert (await flow.start())["state"] == WAITING
    t[0] = 61
    assert flow.view()["state"] == FAILED
    with pytest.raises(RuntimeError):
        await flow.submit(CODE)
    assert (await LoginFlow(lambda: None).start())["state"] == FAILED


# ---- service: notice, suspect, verify ----------------------------------------------------------------


class Notes:
    def __init__(self) -> None:
        self.sent: list[tuple[str, dict[str, Any]]] = []

    async def __call__(self, text, actions=None, **kw):
        self.sent.append((text, kw))


def _svc(tmp_path, run=None, spawner=None, audit=None, notify=None, **cfg) -> ClaudeLoginService:
    return ClaudeLoginService(
        ClaudeLoginConfig(**cfg), tmp_path / "data", tmp_path / "data" / "claude_oauth_token",
        audit=audit, notify=notify, cli=lambda: "/x/claude", run=run or FakeRun(),
        spawner=spawner or Spawner(FakeSession(OUTPUT)),
    )  # fmt: skip


async def test_notice_once_while_logged_out_then_again_after_recovery(tmp_path):
    notes, run = Notes(), FakeRun(LOGGED_OUT)
    svc = _svc(tmp_path, run=run, notify=notes)
    await svc.check("start")
    await svc.check("periodic")
    assert len(notes.sent) == 1
    text, kw = notes.sent[0]
    assert text.startswith("Claude login needed") and kw["audience"] == "system" and kw["kind"] == "needs_you"
    assert kw["open"] == DEEP_LINK and kw["card"].buttons[0].label == "Open login"
    assert kw["card"].buttons[0].url == DEEP_LINK
    run.status = LOGGED_IN
    await svc.check()
    assert svc.view()["line"].startswith("Claude: logged in (subscription) · checked ")
    run.status = LOGGED_OUT
    await svc.check()
    assert len(notes.sent) == 2
    saved = json.loads((tmp_path / "data" / "claude_login.json").read_text())
    assert saved["logged_in"] is False and EMAIL not in json.dumps(saved)


async def test_suspect_is_debounced_and_classified(tmp_path):
    t = [1000.0]
    svc = _svc(tmp_path)
    svc.clock = lambda: t[0]
    assert not svc.suspect("All good, here is your plan.")
    assert svc.suspect("Not logged in · Please run /login") and svc.wake.is_set()
    assert not svc.suspect("Not logged in · Please run /login")
    t[0] += 200
    assert svc.suspect()


async def test_loop_checks_at_start_and_on_wake(tmp_path):
    run = FakeRun()
    svc = _svc(tmp_path, run=run, check_delay_seconds=0)
    stop = asyncio.Event()
    task = asyncio.create_task(svc.loop(stop))
    for _ in range(50):
        await asyncio.sleep(0.01)
        if run.calls:
            break
    svc.suspect()
    for _ in range(50):
        await asyncio.sleep(0.01)
        if len(run.calls) >= 2:
            break
    stop.set()
    await asyncio.wait_for(task, 2)
    assert len(run.calls) >= 2


def test_log_watch_calls_suspect():
    hits: list[int] = []
    watch = _AuthLogWatch(lambda: hits.append(1))
    logger = logging.getLogger("personal_claude_assistant.test_r09")
    logger.addHandler(watch)
    try:
        try:
            raise RuntimeError("Invalid API key · Please run /login")
        except RuntimeError:
            logger.exception("agent failed for app:1")
        logger.error("something unrelated broke")
    finally:
        logger.removeHandler(watch)
    assert hits == [1]


# ---- API: admin only, audited, secrets never returned or logged --------------------------------------


def _settings(tmp_path, role: str = "admin") -> Settings:
    s = Settings()
    s.base_dir = tmp_path
    s.data_dir = tmp_path / "data"
    s.data_dir.mkdir(exist_ok=True)
    s.instance.role = role
    return s


async def _client(feature: ClaudeLoginFeature):
    router = APIRouter(prefix="/api/v1")

    async def auth() -> Any:
        return SimpleNamespace(name="Pixel")

    feature.api_routes(router, ApiDeps(auth=auth))
    app = FastAPI()
    app.include_router(router)
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://t")


@pytest.fixture
def admin(tmp_path, monkeypatch):
    monkeypatch.delenv(TOKEN_VAR, raising=False)
    s = _settings(tmp_path)
    audit = AuditLog(tmp_path / "audit.db")
    monkeypatch.setattr("personal_claude_assistant.admin_console.service.audit_path", lambda _s: audit.path)
    f = ClaudeLoginFeature()
    svc = f.build(FeatureContext(s, {}, s.data_dir), ClaudeLoginConfig())
    assert svc is not None
    run, sess = FakeRun(), FakeSession(OUTPUT)
    svc.run, svc.cli = run, (lambda: "/x/claude")
    svc.flow = LoginFlow(lambda: "/x/claude", Spawner(sess), url_wait_s=2)
    yield f, svc, run, AuditLog(audit.path), s
    os.environ.pop(TOKEN_VAR, None)


async def test_api_url_code_login_audited_and_verified(admin, caplog):
    f, svc, run, audit, _s = admin
    caplog.set_level(logging.DEBUG)
    async with await _client(f) as c:
        r = (await c.post("/api/v1/admin/claude/login")).json()
        assert r["flow"]["state"] == WAITING and r["flow"]["url"] == URL
        r = await c.post("/api/v1/admin/claude/login/code", json={"code": CODE})
        assert r.status_code == 200
        body = r.json()
        assert body["flow"]["state"] == "done" and body["status"]["logged_in"] is True
        assert CODE not in r.text and EMAIL not in r.text
        assert any("-p" in argv for argv, _ in run.calls)  # the tiny test call
        assert (await c.post("/api/v1/admin/claude/login/code", json={"code": CODE})).status_code == 409
        st = (await c.get("/api/v1/admin/claude")).json()
        assert st["line"].startswith("Claude: logged in (subscription)")
    rows = audit.recent()
    actions = [(e.actor, e.action, e.result) for e in rows]
    assert ("app:Pixel", "claude_login.start", "ok") in actions
    assert ("app:Pixel", "claude_login.code", "ok") in actions
    assert CODE not in caplog.text
    assert CODE not in json.dumps([e.as_dict() for e in rows])


async def test_api_token_stored_never_returned_or_logged(admin, caplog):
    f, svc, run, audit, s = admin
    run.status = json.dumps({"loggedIn": True, "authMethod": "oauth_token", "subscriptionType": "max"})
    caplog.set_level(logging.DEBUG)
    async with await _client(f) as c:
        r = await c.post("/api/v1/admin/claude/token", json={"token": "sk-ant-api03-" + "C" * 40})
        assert r.status_code == 400 and "API key" in r.json()["detail"]
        r = await c.post("/api/v1/admin/claude/token", json={"token": TOKEN})
        assert r.status_code == 200 and TOKEN not in r.text
        assert r.json()["token_stored"] is True and r.json()["status"]["method"] == "token"
    path = s.data_dir / "claude_oauth_token"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600 and os.environ[TOKEN_VAR] == TOKEN
    assert TOKEN not in caplog.text
    rows = audit.recent()
    assert TOKEN not in json.dumps([e.as_dict() for e in rows])
    assert sorted(e.result for e in rows if e.action == "claude_login.token") == ["ok", "refused"]
    # a failed verification drops the token again
    run.status = LOGGED_OUT
    async with await _client(f) as c:
        r = await c.post("/api/v1/admin/claude/token", json={"token": TOKEN})
    assert r.json()["flow"]["state"] == FAILED and not path.exists() and TOKEN_VAR not in os.environ


async def test_user_instance_never_sees_the_login(tmp_path, monkeypatch):
    monkeypatch.delenv(TOKEN_VAR, raising=False)
    s = _settings(tmp_path, role="user")
    s.instance.person = "Alex"
    told: list[str] = []

    async def to_admin(text):
        told.append(text)
        return True

    ctx = FeatureContext(s, {}, s.data_dir, notify=SimpleNamespace(to_admin=to_admin))
    f = ClaudeLoginFeature()
    assert f.build(ctx, ClaudeLoginConfig()) is f and f.svc is None
    assert f.background() == [] and f.doctor_checks() == {}
    async with await _client(f) as c:
        assert (await c.get("/api/v1/admin/claude")).status_code == 404
        assert (await c.post("/api/v1/admin/claude/login")).status_code == 404
    hook = f.reply_hooks()[0]
    await hook("app", "1", "Not logged in · Please run /login", [], True)
    await hook("app", "1", "Not logged in · Please run /login", [], True)
    await hook("app", "1", "Here is the weather.", [], True)
    assert told == ["Claude login needed: Alex got an auth error"]


async def test_user_instance_loads_the_shared_token(tmp_path, monkeypatch):
    monkeypatch.delenv(TOKEN_VAR, raising=False)
    s = _settings(tmp_path, role="user")
    s.instance.managed = True
    monkeypatch.setattr("personal_claude_assistant.instances.home.jarvis_root", lambda: tmp_path / "root")
    save_token(tmp_path / "root" / "shared" / "admin" / "claude_oauth_token", TOKEN, {})
    ClaudeLoginFeature().build(FeatureContext(s, {}, s.data_dir), ClaudeLoginConfig())
    assert os.environ.get(TOKEN_VAR) == TOKEN
    monkeypatch.delenv(TOKEN_VAR)


async def test_doctor_check_reports_not_logged_in(admin):
    f, svc, run, _audit, _s = admin
    run.status = LOGGED_OUT
    c = await f.doctor_checks()["Claude login"]()
    assert not c.ok and "not logged in" in c.detail and "Server" in c.fix_hint


def test_secrets_page_shows_the_login_line(tmp_path):
    s = _settings(tmp_path)
    out = secrets_state.collect(s, environ={})
    login = next(i for i in out["items"] if i["kind"] == "login")
    assert login["set"] is False and login["changed"] is None
    (s.data_dir / "claude_login.json").write_text(json.dumps(
        LoginStatus(False, checked_at="2026-12-11T09:30:00").as_dict()
    ))  # fmt: skip
    out = secrets_state.collect(s, environ={})
    assert any(m.startswith("Claude: not logged in") for m in out["missing"])
    (s.data_dir / "claude_login.json").write_text(json.dumps(
        LoginStatus(True, "subscription", checked_at="2026-12-11T09:30:00").as_dict()
    ))  # fmt: skip
    save_token(s.data_dir / "claude_oauth_token", TOKEN, {})
    out = secrets_state.collect(s, environ={})
    by = {i["name"]: i for i in out["items"]}
    assert by["Claude login (subscription)"]["set"] and by["claude_oauth_token"]["set"]
    assert TOKEN not in json.dumps(out)


def test_feature_is_registered():
    from personal_claude_assistant.core.features_registry import BUILTIN

    assert "claude_login.feature:ClaudeLoginFeature" in BUILTIN
    assert feat_mod.ClaudeLoginFeature.name == "claude_login"
    assert Path(feat_mod.__file__).name == "feature.py"


# ---- real sessions: a small Python script stands in for the CLI -----------------------------------------

_ECHO_CHILD = (
    "import sys; print('ready', flush=True); print('code ' + sys.stdin.readline().strip(), flush=True)"
)


async def _talk(session) -> str:
    seen = ""
    try:
        while "ready" not in seen:
            chunk = await session.read(5)
            assert chunk, "the child ended or stayed silent before it was ready"
            seen += chunk
        await session.write("abc\n")
        while "code abc" not in seen:
            chunk = await session.read(5)
            if chunk == "":  # closed
                break
            seen += chunk or ""
        assert await session.wait(5) == 0
    finally:
        session.kill()
    return seen


@pytest.mark.skipif(sys.platform == "win32", reason="pseudo terminals are POSIX only")
async def test_spawn_talks_to_the_child_through_a_terminal():
    from personal_claude_assistant.claude_login import flow

    assert "code abc" in await _talk(await flow.spawn([sys.executable, "-c", _ECHO_CHILD], os.environ))


async def test_spawn_uses_pipes_on_windows(monkeypatch):
    from personal_claude_assistant.claude_login import flow

    monkeypatch.setattr(flow.sys, "platform", "win32")
    session = await flow.spawn([sys.executable, "-c", _ECHO_CHILD], os.environ)
    monkeypatch.undo()
    assert type(session).__name__ == "_PipeSession"
    assert "code abc" in await _talk(session)
