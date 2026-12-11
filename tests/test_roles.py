"""Admin / user roles: registry, /status, command guard, dashboard guard, approvals, routing, ops summary."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

import httpx
import pytest
from claude_agent_sdk import PermissionResultAllow, PermissionResultDeny
from fakes import FakeAgent, FakeChannel
from fastapi import FastAPI
from fastapi.testclient import TestClient

from personal_claude_assistant.app_api.api import app_api_router
from personal_claude_assistant.app_api.devices import DeviceStore
from personal_claude_assistant.channels.app_ch import AppChannel
from personal_claude_assistant.channels.app_log import AppLog
from personal_claude_assistant.config import Settings, load_settings
from personal_claude_assistant.core.interfaces import IncomingMessage, admin_only
from personal_claude_assistant.core.notify import Notify
from personal_claude_assistant.core.router import TELL_BUTTON, Router
from personal_claude_assistant.core.sessions import SessionStore
from personal_claude_assistant.dashboard.app import create_app
from personal_claude_assistant.dashboard.context import DashboardContext
from personal_claude_assistant.dashboard.health import LogBuffer
from personal_claude_assistant.delegation.manager import DelegationLimits, JobManager, RunHooks
from personal_claude_assistant.delegation.registry import AgentSpec, Rule, user_denied
from personal_claude_assistant.delegation.store import JobStore
from personal_claude_assistant.diagnostics.audience import user_text
from personal_claude_assistant.diagnostics.tracker import ErrorStore
from personal_claude_assistant.doctor.checks import Check
from personal_claude_assistant.doctor.commands import doctor_command
from personal_claude_assistant.doctor.service import is_system_check
from personal_claude_assistant.instances import cli, ops, registry
from personal_claude_assistant.instances.registry import Instance
from personal_claude_assistant.messages.service import MessageService
from personal_claude_assistant.messages.store import MessageStore
from personal_claude_assistant.todos.store import TodoStore
from personal_claude_assistant.usage.events import UsageStore

TOKEN = "tok-123"


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_ROOT", str(tmp_path / "root"))
    monkeypatch.delenv("JARVIS_HOME", raising=False)
    monkeypatch.chdir(tmp_path)


def _home(root: Path, name: str) -> Path:
    home = root / "instances" / name
    (home / "data").mkdir(parents=True)
    (home / "config.yaml").write_text("agent: {workspace: workspace}\n")
    return home


# --- phase 1: registry -----------------------------------------------------------------------------


def test_registry_role_defaults_and_admin(tmp_path):
    root = tmp_path / "root"
    registry.save([Instance("alex", 8787), Instance("sam", 8788)], root)
    assert registry.role_of("alex", root) == registry.role_of("sam", root) == "admin"  # before roles
    registry.save(registry.load(root), root, admin="alex")
    assert registry.role_of("alex", root) == "admin" and registry.role_of("sam", root) == "user"
    assert registry.admin_instance(root).name == "alex"
    registry.upsert(Instance("kim", 8789, role="admin"), root)  # a later save keeps admin:
    assert registry.load_admin(root) == "alex" and registry.role_of("kim", root) == "admin"
    text = registry.registry_path(root).read_text()
    assert text.index("admin: alex") < text.index("instances:") and "role: admin" in text


def test_cli_role_command(tmp_path, capsys):
    root = tmp_path / "root"
    registry.save([Instance("alex", 8787), Instance("sam", 8788)], root)
    assert cli.main(["--root", str(root), "role", "alex", "admin"]) == 0
    assert cli.main(["--root", str(root), "role", "sam", "user"]) == 0
    assert {i.name: i.role for i in registry.load(root)} == {"alex": "admin", "sam": "user"}
    assert registry.load_admin(root) == "alex"
    assert cli.main(["--root", str(root), "role", "sam", "admin"]) == 0  # one admin
    assert registry.role_of("alex", root) == "user" and registry.load_admin(root) == "sam"
    assert cli.main(["--root", str(root), "role", "nobody", "user"]) == 1
    with pytest.raises(SystemExit):
        cli.main(["--root", str(root), "role", "sam", "guest"])
    assert "restart" in capsys.readouterr().out


def test_settings_role_from_registry_and_classic_default(tmp_path, monkeypatch):
    root = tmp_path / "root"
    registry.save(
        [Instance("alex", 8787, person="Alex"), Instance("sam", 8788, role="user")], root, admin="alex"
    )
    homes = {n: _home(root, n) for n in ("alex", "sam")}
    monkeypatch.setenv("JARVIS_HOME", str(homes["sam"]))
    s = load_settings("config.yaml").instance
    assert (s.role, s.admin_instance, s.admin_name, s.person) == ("user", "alex", "Alex", "Sam")
    monkeypatch.setenv("JARVIS_HOME", str(homes["alex"]))
    assert load_settings("config.yaml").instance.role == "admin"
    monkeypatch.delenv("JARVIS_HOME")
    (tmp_path / "config.yaml").write_text("{}\n")
    assert load_settings(tmp_path / "config.yaml").instance.role == "admin"  # classic mode


async def test_status_returns_role_and_records_app_version(tmp_path):
    log = AppLog(tmp_path / "app.db", keep_events=20)
    ch, devices = AppChannel(log, "u1"), DeviceStore(tmp_path / "app.db")
    code, _ = devices.new_code("u1")
    token, _ = devices.redeem(code, "Pixel")
    app = FastAPI()
    app.include_router(app_api_router(ch, devices, role="user", admin_name="Alex"))
    auth = {"Authorization": f"Bearer {token}", "X-App-Version": "1.9"}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        s = (await c.get("/api/v1/status", headers=auth)).json()
    assert s["role"] == "user" and s["admin_name"] == "Alex"
    assert devices.app_versions()[0]["app_version"] == "1.9"
    log.close()
    devices.close()


# --- phase 2: command guard ------------------------------------------------------------------------


def _msg(text: str) -> IncomingMessage:
    return IncomingMessage(channel="fake", chat_id="c1", user_id="1", text=text, message_id="m1")


def _router(role: str = "user") -> tuple[Router, FakeChannel, list[str]]:
    ch = FakeChannel()
    router = Router(FakeAgent(), {"fake": ch}, {"fake": {"1"}})
    told: list[str] = []

    async def errors(_m, _a):
        return "errors list"

    async def tell(text: str) -> str:
        told.append(text)
        return "Sent to Alex."

    router.commands["errors"] = errors
    router.commands["night"] = admin_only(errors)
    router.commands["app"] = errors
    router.role, router.admin_name, router.tell_admin = role, "Alex", tell
    return router, ch, told


async def test_admin_command_refused_with_offer_to_tell():
    router, ch, told = _router()
    await router.handle(_msg("/errors 24"))
    text, labels, _, _ = ch.actions[-1]
    assert text == "That one is for Alex. Want me to tell them?" and labels == [TELL_BUTTON]
    await ch.on_action(TELL_BUTTON)
    assert told and "/errors 24" in told[0] and ch.sent[-1].text == "Sent to Alex."
    await router.handle(_msg("/night"))  # feature command marked with admin_only
    await router.handle(_msg("yes"))  # a typed yes works too
    assert len(told) == 2 and "/night" in told[1]
    await router.handle(_msg("/app pair sam"))  # pairing for another instance
    assert ch.actions[-1][0].startswith("That one is for Alex")
    await router.handle(_msg("/app devices"))  # own phones: allowed
    assert ch.sent[-1].text == "errors list"


async def test_admin_arg_check_ignores_command_case():
    router, ch, _ = _router()
    for text in ("/App pair sam", "/APP PAIR sam"):
        await router.handle(_msg(text))
        assert ch.actions[-1][0].startswith("That one is for Alex")
        assert not ch.sent or ch.sent[-1].text != "errors list"


async def test_admin_runs_admin_commands_and_help_hides_them_for_users():
    router, ch, _ = _router("admin")
    await router.handle(_msg("/errors"))
    assert ch.sent[-1].text == "errors list" and not ch.actions
    assert "night" in router.visible_commands()
    user, uch, _ = _router()
    assert {"errors", "night", "credits"}.isdisjoint(
        user.visible_commands()
    ) and "app" in user.visible_commands()
    await user.handle(_msg("/help"))
    help_ = uch.sent[-1].text
    assert "/errors" not in help_ and "/rules" not in help_ and "/credits" not in help_
    assert "/doctor" in help_ and "/tasks" in help_


async def test_user_model_list():
    router, ch, _ = _router()
    router.user_models = ["haiku"]
    await router.handle(_msg("/model sonnet"))
    assert "you can pick: haiku, default" in ch.sent[-1].text
    await router.handle(_msg("/model haiku"))
    assert ch.sent[-1].text == "Model set to claude-haiku-5-5."
    await router.handle(_msg("/model"))
    assert "sonnet" not in ch.sent[-1].text


async def test_user_doctor_shows_own_checks_only():
    class Doc:
        async def run_now(self):
            return [Check("Google Calendar", False, "token expired"), Check("Disk", False, "full")]

    assert is_system_check("Disk") and is_system_check("MCP a/b") and not is_system_check("Google Calendar")
    own = await doctor_command(Doc(), own_only=True)(None, "")
    assert "Google Calendar" in own and "Disk" not in own
    assert "Disk" in await doctor_command(Doc())(None, "")


# --- phase 2: dashboard guard ----------------------------------------------------------------------


def _dash(tmp_path: Path, role: str) -> DashboardContext:
    db = tmp_path / "state.db"
    settings = Settings(data_dir=tmp_path)
    settings.instance.role = role  # type: ignore[assignment]
    return DashboardContext(
        settings=settings,
        usage_store=UsageStore(db),
        job_store=JobStore(db),
        registry={},
        todo_store=TodoStore(db),
        session_store=SessionStore(db),
        health=LogBuffer(),
        token=TOKEN,
        started_at=datetime.now().astimezone(),
    )


def test_dashboard_admin_panels_403_for_users(tmp_path):
    ctx = _dash(tmp_path, "user")
    ctx.instances = _no_rows
    with TestClient(create_app(ctx)) as c:
        c.get("/login", params={"token": TOKEN})
        for p in ("plan", "credits", "usage", "claudecode", "errors"):
            assert c.get(f"/panel/{p}").status_code == 403
        assert c.get("/panel/todos").status_code == 200
        assert c.get("/instances").status_code == 403
        html = c.get("/").text
        assert 'hx-get="/panel/todos"' in html and "/panel/claudecode" not in html
        assert "#h-errors" not in html and 'href="/instances"' not in html


def test_dashboard_admin_sees_instances(tmp_path):
    ctx = _dash(tmp_path, "admin")
    ctx.instances = _no_rows
    ctx.restart_instance = lambda name: f"Restarting {name}"
    with TestClient(create_app(ctx)) as c:
        c.get("/login", params={"token": TOKEN})
        assert c.get("/panel/errors").status_code == 200
        assert 'href="/instances"' in c.get("/").text
        assert c.get("/instances").status_code == 200
        r = c.post("/instances/sam/restart", headers={"HX-Request": "true"})
        assert r.status_code == 200 and "Restarting sam" in r.text


async def _no_rows() -> list[dict]:
    return []


# --- phase 2: approvals ----------------------------------------------------------------------------


async def test_user_instance_denies_system_tools(tmp_path):
    (tmp_path / "a").mkdir()
    spec = AgentSpec(name="a", path=tmp_path / "a", rules=[Rule(tool="Bash", action="allow")])
    store = JobStore(tmp_path / "state.db")
    m = JobManager({"a": spec}, store, DelegationLimits(), None, None)
    m.role, m.admin_name = "user", "Alex"
    job = store.create("a", "t", "d", "1")
    asked: list[str] = []

    async def approve(tool_name, tool_input):
        asked.append(tool_name)
        return "allow"

    cut = m._build_options(job, spec, RunHooks(ask_user=None, request_approval=approve)).can_use_tool
    deny = await cut("Bash", {"command": "ls"}, None)  # even an allow rule: users never get a shell
    assert isinstance(deny, PermissionResultDeny) and "ask Alex to enable" in deny.message
    assert isinstance(await cut("mcp__github__create_pr", {}, None), PermissionResultDeny)
    assert isinstance(await cut("WebFetch", {}, None), PermissionResultAllow) and asked == ["WebFetch"]
    m.user_enabled_tools = ["mcp__github__*"]
    assert isinstance(await cut("mcp__github__create_pr", {}, None), PermissionResultAllow)
    m.role = "admin"
    assert isinstance(await cut("Bash", {"command": "ls"}, None), PermissionResultAllow)
    assert user_denied("NotebookEdit") and not user_denied("mcp__calendar__list_events")


# --- phase 3: routing ------------------------------------------------------------------------------


class Posts:
    def __init__(self) -> None:
        self.posts: list[dict] = []

    async def __call__(self, text, actions=None, **kw):
        self.posts.append({"text": text, "actions": actions or {}, **kw})
        return [str(len(self.posts))]


def _notify(role: str) -> tuple[Notify, FakeChannel]:
    ch = FakeChannel("app")
    notify = Notify({"app": ch}, "app", lambda: {"app": "main"})
    notify.role = role
    return notify, ch


async def test_system_notice_goes_to_admin_through_messages_db(tmp_path):
    db = tmp_path / "shared" / "messages" / "messages.db"
    members = {"alex": "Alex", "sam": "Sam"}
    admin_posts = Posts()
    sam = MessageService(MessageStore(db), "sam", members, Posts(), admin="alex")
    alex = MessageService(MessageStore(db), "alex", members, admin_posts, admin="alex")
    restarted: list[str] = []

    async def restart(name: str) -> str:
        restarted.append(name)
        return f"Restarting {name}"

    async def details(name: str) -> str:
        return f"{name}: errors 6"

    alex.restart, alex.details = restart, details
    notify, ch = _notify("user")
    notify.system_sink = sam.send_system
    note = "⚠️ calendar_g: token expired (×6) · error #3"
    await notify.send(note, audience="system", user_text=user_text(note, "Alex"))
    assert [m.text for m in ch.sent] == ["Calendar is not working right now. Alex has been told."]
    await notify.send("✗ Disk full", audience="system")  # no user_text: the user sees nothing
    assert len(ch.sent) == 1
    await sam.poll_once()
    assert sam.store.receipts("sam") == ([], [])  # no "delivered to Alex" lines for system notices
    await alex.poll_once()
    first = admin_posts.posts[0]
    assert first["card"].title == "Sam's Jarvis: calendar_g: token expired (×6) · error #3"
    assert set(first["actions"]) == {"Restart", "Details"}
    await first["actions"]["Restart"]()
    assert restarted == ["sam"] and admin_posts.posts[-1]["text"] == "Restarting sam"
    assert "Disk full" in admin_posts.posts[1]["text"]
    assert alex.latest()["message"] is None and alex.recent_text() == "No messages yet."
    await alex.poll_once()
    assert len(admin_posts.posts) == 3  # delivered once


async def test_admin_delivers_system_notices_locally():
    notify, ch = _notify("admin")
    await notify.send("⚠️ core: boom", audience="system", user_text="Jarvis is being fixed.")
    assert [m.text for m in ch.sent] == ["⚠️ core: boom"]
    user, uch = _notify("user")  # user instance without a messages share point: nothing leaks to the user
    await user.send("⚠️ disk: almost full", audience="system")
    assert uch.sent == []


def test_user_text_only_for_features_the_user_uses():
    assert user_text("⚠️ health: sync failed (×2) · error #1", "Alex") == (
        "Health data is not working right now. Alex has been told."
    )
    assert user_text("⚠️ core: agent crashed (×1) · error #2", "Alex").startswith("Jarvis is being fixed.")
    assert user_text("⚠️ backup: disk (×1) · error #4", "Alex") == ""
    assert user_text("plain line", "") == ""


async def test_budget_cap_note_goes_to_admin(tmp_path):
    from personal_claude_assistant.wiring.roles import wire_roles

    class App:
        pass

    db = tmp_path / "messages.db"
    members = {"alex": "Alex", "sam": "Sam"}
    app = App()
    app.settings = Settings()
    inst = app.settings.instance
    inst.role, inst.admin_instance, inst.admin_name, inst.person, inst.managed = (
        "user", "alex", "Alex", "Sam", True,
    )  # fmt: skip
    app.router, _, _ = _router()
    app.messages = MessageService(MessageStore(db), "sam", members, Posts(), admin="alex")
    app.notify, _ = _notify("user")
    app.agent = FakeAgent()
    wire_roles(app)
    assert app.notify.system_sink is not None and app.router.user_models == ["haiku", "sonnet"]
    await app.agent.on_budget_reached(2.5, 2.0)
    assert "Sam reached today's budget cap" in app.messages.store.recent("alex")[0].text
    assert "Sent to Alex" in await app.router.tell_admin("please")


# --- R26: ops summary ------------------------------------------------------------------------------


def test_ops_summary_counts_only(tmp_path):
    db = tmp_path / "state.db"
    errors = ErrorStore(db)
    secret = "SECRET chat text about health"
    errors.record("calendar_g", "fp1", secret, "Traceback: " + secret)
    usage = UsageStore(db)
    usage.record("jarvis", "k", "m", {"input_tokens": 1, "output_tokens": 1}, 0.75)
    jobs = JobStore(db)
    jobs.update(jobs.create("a", secret, "d", "1").id, status="running")
    devices = DeviceStore(tmp_path / "app.db")
    code, _ = devices.new_code("u")
    _, dev = devices.redeem(code, "Sam's private phone")
    devices.set_app_version(dev.id, "1.8")
    started = datetime.now().astimezone() - timedelta(hours=2)
    summary = ops.make_summary(
        name="sam", role="user", version="0.42", started_at=started, errors=errors, usage_store=usage,
        budget_cap=3.0, jobs=jobs, devices=devices,
    )()  # fmt: skip
    assert set(summary) <= ops.SUMMARY_KEYS
    assert summary["errors_24h"] == 1 and summary["budget_spent_usd"] == 0.75 and summary["jobs_active"] == 1
    assert summary["app_versions"] == ["1.8"] and summary["uptime_s"] >= 7200
    dumped = json.dumps(summary)
    assert "SECRET" not in dumped and "private phone" not in dumped and "calendar" not in dumped

    ctx = _dash(tmp_path / "d", "user")
    ctx.ops_summary = lambda: summary
    with TestClient(create_app(ctx)) as c:
        assert c.get("/ops/summary").status_code == 401
        r = c.get("/ops/summary", headers={"Authorization": f"Bearer {TOKEN}"})
        assert r.status_code == 200 and r.json() == summary
    devices.close()


async def test_overview_and_restart(tmp_path):
    root = tmp_path / "root"
    registry.save([Instance("alex", 8787), Instance("sam", 8788, enabled=False)], root, admin="alex")
    rows = await ops.overview("alex", lambda: {"name": "alex", "version": "1", "uptime_s": 90000}, root)
    assert [(r["name"], r["role"], r["up"]) for r in rows] == [
        ("alex", "admin", True),
        ("sam", "user", False),
    ]
    text = ops.format_overview(rows)
    assert "alex (admin) · 1 · up 1 d" in text and "sam (user): disabled" in text
    calls: list[list[str]] = []
    assert "Restarting sam" in ops.spawn_restart("sam", root, popen=lambda a, **kw: calls.append(a))
    assert calls[0][-2:] == ["restart", "sam"] and str(root) in calls[0]
    assert ops.spawn_restart("nobody", root, popen=lambda a, **kw: None).startswith("Unknown")


def test_restart_helper_is_detached_per_os(tmp_path):
    assert ops.detach_kwargs("darwin") == {"start_new_session": True} == ops.detach_kwargs("linux")
    win = ops.detach_kwargs("win32")
    # no console, own process group, outside the service's job (Task Scheduler ends the whole job)
    assert win == {"creationflags": 0x00000008 | 0x00000200 | 0x01000000}
    root = tmp_path / "root"
    registry.save([Instance("alex", 8787)], root, admin="alex")
    seen: list[dict] = []
    assert "Restarting alex" in ops.spawn_restart("alex", root, popen=lambda a, **kw: seen.append(kw))
    assert seen[0].items() >= ops.detach_kwargs().items()

    def refused(args, **kw):  # e.g. Windows: the job does not allow a process to leave it
        raise PermissionError("access denied")

    assert "restart failed to start" in ops.spawn_restart("alex", root, popen=refused)
