"""Admin console P2 "control" and the Mac app: overrides overlay (merge at load, restart needed), the
per-instance /ops/control handler, role change shared with the CLI, typed confirmation, audit of every
mutation (CLI included), the new console screens, local pairing and the .app bundle. Fakes only."""

from __future__ import annotations

import json
import os
import plistlib
import stat
from datetime import datetime

import httpx
import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

from personal_claude_assistant.admin_console import desktop, macapp, views
from personal_claude_assistant.admin_console.audit import AuditLog
from personal_claude_assistant.admin_console.control import Controller
from personal_claude_assistant.admin_console.service import ConsoleService
from personal_claude_assistant.admin_console.web import register
from personal_claude_assistant.config import AdminConsoleConfig, Settings, load_settings
from personal_claude_assistant.core.sessions import SessionStore
from personal_claude_assistant.dashboard.app import create_app
from personal_claude_assistant.dashboard.context import DashboardContext
from personal_claude_assistant.dashboard.health import LogBuffer
from personal_claude_assistant.delegation.store import JobStore
from personal_claude_assistant.instances import cli, control, overrides, registry
from personal_claude_assistant.instances.registry import Instance
from personal_claude_assistant.todos.store import TodoStore
from personal_claude_assistant.usage.events import UsageStore

LOCAL = ("127.0.0.1", 50000)
TAILNET = ("100.101.102.103", 50000)
DASH = "dash-tok"
SECRET = "SECRET-sam-calendar-account"


# --- overrides overlay -------------------------------------------------------------------------------


def test_overrides_allow_list_and_roundtrip(tmp_path):
    assert overrides.check("kitchen.enabled", False) is False
    assert overrides.check("plugins.weather.enabled", True) is True
    assert overrides.check("agent.user_models", [" haiku", "haiku", "sonnet"]) == ["haiku", "sonnet"]
    assert (
        overrides.check("agent.daily_budget_usd", 2) == 2.0
        and overrides.check("agent.daily_budget_usd", None) is None
    )
    for key, value in [
        ("dashboard.enabled", False),
        ("admin_console.enabled", False),
        ("kitchen.enabled", "no"),
        ("dashboard.port", 1),
        ("agent.model", "opus"),
        ("delegation.max_concurrent", 99),
        ("delegation.user_enabled_tools", ["rm -rf /"]),
        ("agent.daily_budget_usd", True),
    ]:
        with pytest.raises(ValueError):
            overrides.check(key, value)
    vals = overrides.set_values(tmp_path, {"kitchen.enabled": False, "delegation.max_concurrent": 1})
    assert overrides.load(tmp_path) == vals == {"kitchen.enabled": False, "delegation.max_concurrent": 1}
    assert (tmp_path / overrides.FILE_NAME).read_text().startswith("# Written by the Jarvis admin console")
    assert overrides.set_values(tmp_path, {}, remove=("kitchen.enabled", "delegation.max_concurrent")) == {}
    assert not (tmp_path / overrides.FILE_NAME).exists()
    (tmp_path / overrides.FILE_NAME).write_text("dashboard.host: 0.0.0.0\nkitchen.enabled: false\n")
    assert overrides.load(tmp_path) == {"kitchen.enabled": False}  # a hand-edited bad key is dropped
    merged = overrides.merge({"kitchen": {"db": "k.db"}}, {"kitchen.enabled": False, "agent.user_models": []})
    assert merged == {"kitchen": {"db": "k.db", "enabled": False}, "agent": {"user_models": []}}


def test_load_settings_merges_overlay_and_flags_restart(tmp_path):
    (tmp_path / "config.yaml").write_text("kitchen:\n  enabled: true\ndelegation:\n  max_concurrent: 3\n")
    s = load_settings(tmp_path / "config.yaml")
    assert s.kitchen.enabled and s.instance.overrides_loaded == "" and not control.restart_needed(s)
    overrides.set_values(tmp_path, {"kitchen.enabled": False, "delegation.max_concurrent": 1})
    assert control.restart_needed(s)  # the running process still has the old values
    s2 = load_settings(tmp_path / "config.yaml")
    assert not s2.kitchen.enabled and s2.delegation.max_concurrent == 1
    assert s2.instance.overrides_loaded and not control.restart_needed(s2)
    state = control.control_state(s2)
    assert state["overrides"] == {"delegation.max_concurrent": 1, "kitchen.enabled": False}
    assert state["perms"]["max_concurrent"] == 1 and "haiku" in state["perms"]["models"]


# --- per-instance handler + client ---------------------------------------------------------------------


class FakeConnections:
    def __init__(self):
        self.paused: set[str] = set()
        self.gone: list[str] = []

    def known(self, svc):
        return svc in ("calendar", "health")

    def pause(self, svc):
        self.paused.add(svc)
        return {"state": "paused"}

    def resume(self, svc):
        self.paused.discard(svc)
        return {"state": "on"}

    async def disconnect(self, svc):
        self.gone.append(svc)
        return [f"{svc} data"]

    def status_of(self, svc):
        return {"state": "off" if svc in self.gone else "on"}


async def test_instance_handler(tmp_path):
    s = Settings(data_dir=tmp_path)
    s.base_dir = tmp_path
    conns = FakeConnections()
    handle = control.make_handler(s, conns)
    out = await handle("overrides", {"set": {"kitchen.enabled": False}})
    assert out["overrides"] == {"kitchen.enabled": False} and out["restart_needed"] is True
    with pytest.raises(control.ControlError):
        await handle("overrides", {"set": {"dashboard.host": "0.0.0.0"}})
    assert (await handle("connection", {"service": "calendar", "op": "pause"}))["state"] == "paused"
    assert (await handle("connection", {"service": "calendar", "op": "resume"}))["state"] == "on"
    assert (await handle("connection", {"service": "health", "op": "disconnect"}))["deleted"] == 1
    for bad in ({"service": "nope", "op": "pause"}, {"service": "calendar", "op": "wipe"}):
        with pytest.raises(control.ControlError):
            await handle("connection", bad)
    with pytest.raises(control.ControlError):
        await control.make_handler(s, None)("connection", {"service": "calendar", "op": "pause"})
    with pytest.raises(control.ControlError):
        await handle("shell", {})


def _dash(tmp_path) -> DashboardContext:
    db = tmp_path / "state.db"
    return DashboardContext(
        settings=Settings(data_dir=tmp_path), usage_store=UsageStore(db), job_store=JobStore(db), registry={},
        todo_store=TodoStore(db), session_store=SessionStore(db), health=LogBuffer(), token=DASH,
        started_at=datetime.now().astimezone(),
    )  # fmt: skip


def test_ops_control_route_bearer_only(tmp_path):
    ctx = _dash(tmp_path)
    seen = []

    async def handler(action, body):
        seen.append((action, body))
        if action == "bad":
            raise control.ControlError("nope")
        return {"ok": True}

    with TestClient(create_app(ctx)) as c:
        auth = {"Authorization": f"Bearer {DASH}"}
        assert c.post("/ops/control/overrides", json={}, headers=auth).status_code == 404  # not wired
        ctx.ops_control = handler
        c.get("/login", params={"token": DASH})  # a browser session must not be enough
        assert c.post("/ops/control/overrides", json={}).status_code == 401
        assert (
            c.post("/ops/control/overrides", json={}, headers={"Authorization": "Bearer x"}).status_code
            == 401
        )
        assert c.post("/ops/control/overrides", json={"set": {}}, headers=auth).json() == {"ok": True}
        r = c.post("/ops/control/bad", json={}, headers=auth)
        assert r.status_code == 400 and r.json()["detail"] == "nope"
        assert c.post("/ops/control/x", content=b"[1]", headers=auth).status_code == 400
    assert seen == [("overrides", {"set": {}}), ("bad", {})]


def test_send_client(tmp_path):
    (tmp_path / "instances" / "sam" / "data").mkdir(parents=True)
    (tmp_path / "instances" / "sam" / "data" / "dashboard_token").write_text("sam-tok")
    inst = Instance(name="sam", port=8788)

    class Resp:
        def __init__(self, body):
            self.body = body

        def read(self):
            return self.body

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def opener(req, timeout=None):
        assert req.full_url == "http://127.0.0.1:8788/ops/control/overrides"
        assert req.get_header("Authorization") == "Bearer sam-tok"
        assert json.loads(req.data) == {"set": {"kitchen.enabled": False}}
        return Resp(b'{"ok": true}')

    assert control.send(inst, "overrides", {"set": {"kitchen.enabled": False}}, tmp_path, opener=opener) == {
        "ok": True}  # fmt: skip

    def down(req, timeout=None):
        raise OSError("refused")

    with pytest.raises(control.Unreachable):
        control.send(inst, "overrides", {}, tmp_path, opener=down)


# --- role change shared with the CLI; CLI audit ---------------------------------------------------------


def test_set_role_and_cli_audit(tmp_path, capsys):
    registry.save([Instance("alex", 8787, role="admin"), Instance("sam", 8788, role="user")], tmp_path,
                  admin="alex")  # fmt: skip
    assert control.set_role("sam", "admin", tmp_path) == [
        "alex: admin -> user",
        "sam: role admin; admin: sam",
    ]
    assert registry.role_of("alex", tmp_path) == "user" and registry.load_admin(tmp_path) == "sam"
    with pytest.raises(LookupError):
        control.set_role("nobody", "user", tmp_path)
    with pytest.raises(ValueError):
        control.set_role("sam", "root", tmp_path)
    assert cli.main(["--root", str(tmp_path), "role", "alex", "admin"]) == 0
    log = AuditLog(tmp_path / "shared" / "admin" / "audit.db")
    e = log.recent()[0]
    assert (e.actor, e.action, e.target, e.detail) == ("cli", "instance.role", "alex", {"role": "admin"})
    assert log.verify()
    log.close()


# --- console controller ----------------------------------------------------------------------------------


def _rows(control_part=None):
    ctl = control_part or {
        "restart_needed": False, "overrides": {},
        "perms": {"models": ["haiku", "sonnet"], "user_models": ["haiku"], "user_enabled_tools": [],
                  "daily_budget_usd": 2.0, "max_concurrent": 2}}  # fmt: skip
    return [
        {"name": "alex", "person": "Alex", "port": 8787, "enabled": True, "role": "admin", "up": True,
         "summary": {"features": {"kitchen": True, "dashboard": True}, "control": ctl,
                     "connections": {"calendar": {"state": "on", "last_sync": "2026-12-11T08:00:00+01:00"}}}},
        {"name": "sam", "person": "Sam", "port": 8788, "enabled": True, "role": "user", "up": True,
         "summary": {"features": {"kitchen": False}, "control": {**ctl, "restart_needed": True,
                     "overrides": {"kitchen.enabled": True, "agent.user_models": ["haiku"]}},
                     "connections": {"calendar": {"state": "paused", "last_sync": None}}}},
    ]  # fmt: skip


class Rig:
    def __init__(self, tmp_path, send_fails=False):
        self.root = tmp_path / "root"
        registry.save([Instance("alex", 8787, role="admin"), Instance("sam", 8788, role="user")], self.root,
                      admin="alex")  # fmt: skip
        self.svc = ConsoleService(AdminConsoleConfig(), tmp_path, AuditLog(tmp_path / "audit.db"))
        self.sent, self.roles, self.restarts, self.told = [], [], [], []
        self.svc.notify_user = lambda name, text: self.told.append((name, text))
        self.send_fails = send_fails

        def send(inst, action, body, root=None):
            if self.send_fails:
                raise control.Unreachable(f"{inst.name} is not reachable")
            self.sent.append((inst.name, action, body))
            return {"ok": True, "state": "paused" if body.get("op") == "pause" else "on"}

        def set_role(name, role, root=None):
            self.roles.append((name, role))
            return [f"{name}: role {role}"]

        def restart(name, root=None):
            self.restarts.append(name)
            return f"Restarting {name}…"

        async def rows():
            return _rows()

        self.ctl = Controller(self.svc, rows, self.root, send=send, set_role=set_role, restart=restart)

    def actions(self):
        return [(e.actor, e.action, e.target, e.result) for e in reversed(self.svc.audit.recent())]


async def test_controller_feature_perm_and_audit(tmp_path):
    rig = Rig(tmp_path)
    out = await rig.ctl.run("console:Mac", "feature", "sam", {"feature": "kitchen", "on": "false"})
    assert out.ok and rig.sent == [("sam", "overrides", {"set": {"kitchen.enabled": False}})]
    assert rig.told == [("sam", "Your admin turned kitchen off for your Jarvis (from the next restart).")]
    assert not (
        await rig.ctl.run("console:Mac", "feature", "sam", {"feature": "dashboard", "on": "false"})
    ).ok
    assert not (await rig.ctl.run("console:Mac", "feature", "sam", {"feature": "unknown_x", "on": "1"})).ok
    out = await rig.ctl.run(
        "console:Mac", "perm", "sam", {"key": "agent.user_models", "value": "haiku, sonnet"}
    )
    assert out.ok and rig.sent[-1][2] == {"set": {"agent.user_models": ["haiku", "sonnet"]}}
    out = await rig.ctl.run("console:Mac", "perm", "sam", {"key": "agent.daily_budget_usd", "value": ""})
    assert out.ok and rig.sent[-1][2] == {"set": {"agent.daily_budget_usd": None}}
    assert not (await rig.ctl.run("console:Mac", "perm", "sam", {"key": "agent.model", "value": "opus"})).ok
    assert (await rig.ctl.run("console:Mac", "reset", "sam", {"key": "kitchen.enabled"})).ok
    assert rig.sent[-1][2] == {"remove": ["kitchen.enabled"]}
    assert not (await rig.ctl.run("console:Mac", "feature", "nobody", {"feature": "kitchen", "on": "1"})).ok
    acts = rig.actions()
    assert acts[0] == ("console:Mac", "console.feature", "sam", "sam: kitchen off; restart needed")
    assert any(a[3].startswith("failed:") for a in acts) and rig.svc.audit.verify()


async def test_controller_overlay_written_locally_when_instance_down(tmp_path):
    rig = Rig(tmp_path, send_fails=True)
    (rig.root / "instances" / "sam").mkdir(parents=True)
    assert (await rig.ctl.run("console:Mac", "feature", "sam", {"feature": "kitchen", "on": "true"})).ok
    assert overrides.load(rig.root / "instances" / "sam") == {"kitchen.enabled": True}
    out = await rig.ctl.run("console:Mac", "pause", "sam", {"service": "calendar"})
    assert not out.ok and "not reachable" in out.line  # a pause needs the running instance


async def test_controller_typed_confirmation(tmp_path):
    rig = Rig(tmp_path)
    first = await rig.ctl.run("console:Mac", "role", "sam", {"role": "admin"})
    assert not first.ok and first.confirm["phrase"] == "sam" and rig.roles == []
    wrong = await rig.ctl.run("console:Mac", "role", "sam", {"role": "admin"}, first.confirm["nonce"], "Sam")
    assert not wrong.ok and rig.roles == []
    again = await rig.ctl.run("console:Mac", "role", "sam", {"role": "admin"})
    # a nonce for one value can't confirm another
    other = await rig.ctl.run("console:Mac", "role", "sam", {"role": "user"}, again.confirm["nonce"], "sam")
    assert not other.ok
    again = await rig.ctl.run("console:Mac", "role", "sam", {"role": "admin"})
    ok = await rig.ctl.run("console:Mac", "role", "sam", {"role": "admin"}, again.confirm["nonce"], "sam")
    assert ok.ok and rig.roles == [("sam", "admin")]
    reused = await rig.ctl.run("console:Mac", "role", "sam", {"role": "admin"}, again.confirm["nonce"], "sam")
    assert not reused.ok  # once only
    c = (await rig.ctl.run("console:Mac", "restart", "sam")).confirm
    assert (
        await rig.ctl.run("console:Mac", "restart", "sam", {}, c["nonce"], "sam")
    ).ok and rig.restarts == ["sam"]
    c = (await rig.ctl.run("console:Mac", "disconnect", "sam", {"service": "calendar"})).confirm
    assert (
        await rig.ctl.run("console:Mac", "disconnect", "sam", {"service": "calendar"}, c["nonce"], "sam")
    ).ok
    assert rig.sent[-1] == ("sam", "connection", {"service": "calendar", "op": "disconnect"})
    assert (await rig.ctl.run("console:Mac", "pause", "sam", {"service": "calendar"})).ok  # not destructive
    acts = [a[1:] for a in rig.actions()]
    assert ("console.role", "sam", "refused: not confirmed") in acts
    assert {"console.role", "console.restart", "console.disconnect", "console.pause"} <= {a[0] for a in acts}
    assert ("sam", "Your admin paused the calendar connection.") in rig.told


async def test_controller_revokes_console_device(tmp_path):
    rig = Rig(tmp_path)
    code, _ = rig.svc.new_code("test")
    token, _dev = rig.svc.redeem(code, "Old Mac")
    assert not (await rig.ctl.run("console:Mac", "revoke", "Nobody")).ok
    c = (await rig.ctl.run("console:Mac", "revoke", "Old Mac")).confirm
    assert (await rig.ctl.run("console:Mac", "revoke", "Old Mac", {}, c["nonce"], "Old Mac")).ok
    assert rig.svc.authenticate(token) is None
    assert [a for a in rig.actions() if a[1] == "console.revoke"][-1][0] == "console:Mac"


# --- console screens + JSON ------------------------------------------------------------------------------


class Ctx:
    def __init__(self, rows):
        self.settings = Settings()
        self._rows = rows
        self.ops_summary = None
        self.token = DASH

    async def instances(self):
        return self._rows


def _app(tmp_path):
    rig = Rig(tmp_path)
    app = FastAPI()

    def require_admin(request: Request) -> None:
        raise HTTPException(401)

    app.state.require_admin = require_admin
    rows = _rows()
    rows[1]["summary"]["chat_text"] = SECRET
    app.state.dashboard_ctx = Ctx(rows)
    register(app, rig.svc, controller=rig.ctl)
    return app, rig


def _signed_in(c, svc) -> str:
    code, _ = svc.new_code("test")
    token = c.post("/admin/api/v1/pair", json={"code": code, "name": "Mac"}).json()["token"]
    path = c.post("/admin/api/v1/session", headers={"Authorization": f"Bearer {token}"}).json()["path"]
    c.get(path)
    return token


SCREENS = (
    "/admin", "/admin/people", "/admin/people/sam", "/admin/people/sam/features",
    "/admin/people/sam/permissions", "/admin/people/sam/connections", "/admin/people/alex/phone",
    "/admin/compare/features", "/admin/compare/permissions", "/admin/compare/connections",
    "/admin/activity/jobs", "/admin/activity/usage", "/admin/activity/audit",
    "/admin/system/health", "/admin/system/updates", "/admin/system/devices",
)  # fmt: skip


def test_control_screens_render(tmp_path):
    app, rig = _app(tmp_path)
    with TestClient(app, client=LOCAL) as c:
        for p in SCREENS:
            assert c.get(p, follow_redirects=False).status_code == 303, p  # signed out
        _signed_in(c, rig.svc)
        fx = c.get("/admin/compare/features?sel=kitchen").text
        assert "Kitchen and shopping" in fx and "on after restart" in fx and "locked" in fx
        assert 'role="switch" aria-checked="true"' in fx and "admin override" in fx  # inspector
        assert "1 change waits for a restart" in fx and 'href="/admin/people/sam">Review and restart' in fx
        perms = c.get("/admin/compare/permissions").text
        assert "agent.user_models" in perms and "haiku" in perms and "/admin/people/sam/permissions" in perms
        cx = c.get("/admin/compare/connections?sel=calendar").text
        assert "paused" in cx and "Resume" in cx and "Disconnect" in cx
        sam = c.get("/admin/people/sam").text
        assert 'name="role"' in sam and "Change role" in sam and "Kitchen and shopping → <b>on</b>" in sam
        devices = c.get("/admin/system/devices").text
        assert "Console devices" in devices and "Revoke" in devices
        feats = c.get("/admin/people/sam/features").text
        assert 'aria-label="Kitchen and shopping for sam"' in feats and "Reset" in feats
        for p in SCREENS:
            r = c.get(p)
            assert r.status_code == 200 and SECRET not in r.text, p
        assert c.get("/admin/people/nobody").status_code == 404
        assert c.get("/admin/people/sam/nothing").status_code == 404


def test_form_flow_with_typed_confirmation(tmp_path):
    app, rig = _app(tmp_path)
    with TestClient(app, client=LOCAL) as c:
        _signed_in(c, rig.svc)
        r = c.post(
            "/admin/do",
            data={
                "action": "feature",
                "target": "sam",
                "feature": "kitchen",
                "on": "false",
                "back": "/admin/features",
            },
            follow_redirects=False,
        )
        assert r.status_code == 303 and r.headers["location"].startswith("/admin/compare/features?msg=")
        assert "kitchen+off" in r.headers["location"] and "ok=1" in r.headers["location"]
        page = c.post(
            "/admin/do", data={"action": "role", "target": "sam", "role": "admin", "back": "/admin/users"}
        )
        assert page.status_code == 200 and "Type <code>sam</code> to confirm" in page.text and rig.roles == []
        nonce = page.text.split('name="confirm" value="')[1].split('"')[0]
        r = c.post(
            "/admin/do",
            data={
                "action": "role",
                "target": "sam",
                "role": "admin",
                "confirm": nonce,
                "typed": "sam",
                "back": "https://evil.example/",
            },
            follow_redirects=False,
        )
        assert r.headers["location"].startswith("/admin?msg=") and rig.roles == [("sam", "admin")]


def test_control_json_api_and_guard(tmp_path):
    app, rig = _app(tmp_path)
    with TestClient(app, client=TAILNET) as c:
        token = _signed_in(c, rig.svc)
        c.cookies.clear()
        auth = {"Authorization": f"Bearer {token}"}
        assert c.post("/admin/api/v1/control", json={"action": "feature"}).status_code == 401
        fx = c.get("/admin/api/v1/features", headers=auth).json()
        assert [r["feature"] for r in fx["rows"]] == ["dashboard", "kitchen"] and fx["rows"][0]["locked"]
        perms = c.get("/admin/api/v1/permissions", headers=auth).json()["instances"]
        assert perms[1]["pending"] == {"agent.user_models": ["haiku"]} and perms[1]["restart_needed"]
        cx = c.get("/admin/api/v1/connections", headers=auth)
        assert cx.json()["rows"][0]["cells"][1]["state"] == "paused" and SECRET not in cx.text
        body = {"action": "restart", "target": "alex"}
        first = c.post("/admin/api/v1/control", json=body, headers=auth).json()
        assert first["ok"] is False and first["confirm"]["phrase"] == "alex"
        done = c.post(
            "/admin/api/v1/control",
            headers=auth,
            json={**body, "confirm": first["confirm"]["nonce"], "typed": "alex"},
        ).json()
        assert done["ok"] and rig.restarts == ["alex"]
    with TestClient(app, client=("203.0.113.7", 1)) as c:
        for p in ("/admin/features", "/admin/api/v1/features"):
            assert c.get(p).status_code == 404
        assert c.post("/admin/api/v1/control", json={}).status_code == 404
        assert c.post("/admin/do", data={}).status_code == 404


def test_views_matrices():
    fx = views.features(_rows())
    sam = fx["rows"][1]["cells"][1]
    assert fx["rows"][1]["feature"] == "kitchen" and (sam["on"], sam["pending"]) == (False, True)
    assert fx["instances"][1]["restart_needed"] and not fx["instances"][0]["restart_needed"]
    assert views.permissions([{"name": "x", "summary": {}}])[0]["perms"] is None  # older instance
    assert views.users(_rows(), {})[1]["restart_needed"] is True


# --- local pairing (Mac app without Terminal) ------------------------------------------------------------


def test_pair_local_route(tmp_path):
    app, rig = _app(tmp_path)
    good = {"Authorization": f"Bearer {DASH}"}
    with TestClient(app, client=LOCAL) as c:
        r = c.post("/admin/api/v1/pair/local", json={"name": "Mac app"}, headers=good)
        assert r.status_code == 200 and rig.svc.authenticate(r.json()["token"]).name == "Mac app"
        assert (
            c.post("/admin/api/v1/pair/local", json={}, headers={"Authorization": "Bearer no"}).status_code
            == 403
        )
        assert c.post("/admin/api/v1/pair/local", json={}).status_code == 403
        fwd = {**good, "x-forwarded-for": "127.0.0.1"}
        assert c.post("/admin/api/v1/pair/local", json={}, headers=fwd).status_code == 403
    with TestClient(app, client=TAILNET) as c:  # only on this machine
        assert c.post("/admin/api/v1/pair/local", json={}, headers=good).status_code == 403
    assert "console.paired" in {e.action for e in rig.svc.audit.recent()}


def test_local_admin_and_pair_local(tmp_path, monkeypatch):
    root = tmp_path / "root"
    monkeypatch.setenv("JARVIS_ROOT", str(root))
    assert desktop.local_admin() is None
    registry.save([Instance("alex", 8790, role="admin")], root, admin="alex")
    (root / "instances" / "alex" / "data").mkdir(parents=True)
    (root / "instances" / "alex" / "data" / "dashboard_token").write_text("dtok\n")
    assert desktop.local_admin() == ("http://127.0.0.1:8790", "dtok")
    path = tmp_path / "cfg" / "console.json"

    def post(url, headers=None, json=None, timeout=None):
        assert url == "http://127.0.0.1:8790/admin/api/v1/pair/local" and headers == {
            "Authorization": "Bearer dtok"
        }
        return httpx.Response(200, json={"token": "ctok", "device": "Mac app"})

    assert desktop.pair_local(path, post=post) == {"url": "http://127.0.0.1:8790", "token": "ctok"}
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    refused = desktop.pair_local(tmp_path / "x.json", post=lambda *a, **k: httpx.Response(404))
    assert refused is None and not (tmp_path / "x.json").exists()


def test_bridge_pairs_from_the_window(tmp_path, monkeypatch):
    path = tmp_path / "console.json"
    got = []

    def fake_pair(link, name, p):
        desktop.save_config(p, "https://h", "t0k")
        return "Paired"

    monkeypatch.setattr(desktop, "pair", fake_pair)
    bridge = desktop.Bridge(path, got.append)
    assert bridge.pair("https://h/admin/pair?code=X").startswith("Paired") and got == [
        {"url": "https://h", "token": "t0k"}
    ]
    bridge.unpair()
    assert not path.exists() and got[-1] == {}
    assert "pywebview.api.pair" in desktop.pair_page() and "t0k" not in desktop.pair_page()
    assert "&lt;x&gt;" in desktop.problem_page("http://<x>")


# --- the .app bundle ------------------------------------------------------------------------------------


def test_install_app_bundle(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    (repo / "assets" / "icons").mkdir(parents=True)
    (repo / "assets" / "icons" / "jarvis.icns").write_bytes(b"icns")
    dest = tmp_path / "Applications" / "Jarvis Admin.app"
    app = macapp.install(repo, uv="/opt/bin/uv", dest=dest, log=tmp_path / "logs" / "app.log")
    info = plistlib.loads((app / "Contents" / "Info.plist").read_bytes())
    assert info["CFBundleIdentifier"] == macapp.BUNDLE_ID and info["CFBundleExecutable"] == "jarvis-admin"
    assert info["CFBundleIconFile"] == "jarvis.icns" and not info.get("LSUIElement")  # Dock icon
    exe = app / "Contents" / "MacOS" / "jarvis-admin"
    text = exe.read_text()
    assert os.access(exe, os.X_OK) and text.startswith("#!/bin/sh")
    assert "/opt/bin/uv run --quiet --extra desktop" in text and 'exec "$PY" -m ' in text
    assert str(repo) in text and "token" not in text.lower()
    assert (app / "Contents" / "Resources" / "jarvis.icns").read_bytes() == b"icns"
    assert macapp.install(repo, uv="/opt/bin/uv", dest=dest) == dest  # reinstall replaces our own bundle
    foreign = tmp_path / "Other.app"
    (foreign / "Contents").mkdir(parents=True)
    with pytest.raises(FileExistsError):
        macapp.install(repo, uv="/opt/bin/uv", dest=foreign)
    monkeypatch.setattr(macapp.shutil, "which", lambda _name: None)
    with pytest.raises(FileNotFoundError):
        macapp.install(repo, dest=tmp_path / "x.app")


# --- restart buttons, status, self-restart ----------------------------------------------------------


def _confirm_restart(c, name, back):
    page = c.post("/admin/do", data={"action": "restart", "target": name, "back": back}).text
    nonce = page.split('name="confirm" value="')[1].split('"')[0]
    return c.post(
        "/admin/do",
        data={"action": "restart", "target": name, "back": back, "confirm": nonce, "typed": name},
        follow_redirects=False,
    )


def test_restart_buttons_on_pages_and_confirm_flow(tmp_path):
    app, rig = _app(tmp_path)
    with TestClient(app, client=LOCAL) as c:
        _signed_in(c, rig.svc)
        for p in ("/admin/compare/features", "/admin/compare/permissions", "/admin/compare/connections"):
            assert 'value="restart"' not in c.get(p).text  # compare screens link to the person instead
        sam = c.get("/admin/people/sam/features").text  # the one restart button: sam's apply bar
        assert sam.count('value="restart"') == 1 and "Restart sam to apply…" in sam
        assert 'name="back" value="/admin/people/sam/features"' in sam
        alex = c.get("/admin/people/alex").text  # nothing pending: a plain Restart… in the header
        assert alex.count('value="restart"') == 1 and "Restart…" in alex and "to apply" not in alex
        ov = c.get("/admin").text
        assert (
            ">Restart<" not in ov and "sam</b> · 1 change waits for a restart" in ov
        )  # needs-you, no button
        assert rig.restarts == []
        done = _confirm_restart(c, "sam", "/admin/features")  # an old back path lands on the new screen
        assert done.status_code == 303 and "restart=sam" in done.headers["location"]
        assert done.headers["location"].startswith("/admin/compare/features?")
        assert rig.restarts == ["sam"]
        assert "console.restart" in [a[1] for a in rig.actions()]
        assert "restart-status" in c.get("/admin").text  # the page follows the restart


def test_restart_confirm_page_for_menubar(tmp_path):
    app, rig = _app(tmp_path)
    with TestClient(app, client=LOCAL) as c:
        assert c.get("/admin/restart/sam", follow_redirects=False).status_code == 303
        _signed_in(c, rig.svc)
        r = c.get("/admin/restart/sam")
        assert "Confirm: restart sam" in r.text and rig.restarts == []  # nothing restarts on GET
        assert "<dialog" in r.text and "Needs attention" in r.text  # a sheet over sam's page
        bad = c.get("/admin/restart/nobody", follow_redirects=False)
        assert bad.status_code == 303 and "ok=0" in bad.headers["location"]


async def test_restart_status_clears_after_start(tmp_path):
    rig = Rig(tmp_path)
    now = [1000.0]
    rig.ctl.clock = lambda: now[0]
    assert (await rig.ctl.restart_status("sam"))["state"] == "idle"
    await rig.ctl.run(
        "console:Mac", "restart", "sam", {}, *(lambda c: (c["nonce"], "sam"))(rig.ctl.ask("restart", "sam"))
    )
    now[0] = 1005.0
    st = await rig.ctl.restart_status("sam")
    assert st["state"] == "restarting"  # rows still say restart_needed

    async def fresh():
        rows = _rows()
        rows[1]["summary"]["control"]["restart_needed"] = False
        rows[1]["summary"]["uptime_s"] = 3
        return rows

    rig.ctl.rows = fresh
    st = await rig.ctl.restart_status("sam")
    assert st["state"] == "back" and st["line"] == "sam is back · start check ok"
    assert (await rig.ctl.restart_status("sam"))["state"] == "idle"
    rig.ctl.restarts["sam"] = 0.0
    now[0] = 5000.0
    rig.ctl.rows = lambda: _async(_rows())
    assert (await rig.ctl.restart_status("sam"))["state"] == "failed"


async def _async(v):
    return v


async def test_restart_of_own_instance_is_deferred_after_the_response(tmp_path):
    import asyncio

    rig = Rig(tmp_path)
    rig.ctl.own, rig.ctl.self_delay = (lambda: "alex"), 0.05
    c = rig.ctl.ask("restart", "alex")
    out = await rig.ctl.run("console:Mac", "restart", "alex", {}, c["nonce"], "alex")
    assert out.ok and "reconnects" in out.line
    assert rig.restarts == []  # answered first, not yet restarted
    await asyncio.sleep(0.3)
    assert rig.restarts == ["alex"]
    c = rig.ctl.ask("restart", "sam")  # other instances go at once
    await rig.ctl.run("console:Mac", "restart", "sam", {}, c["nonce"], "sam")
    assert rig.restarts == ["alex", "sam"]


def test_popover_restart_entries_and_window_url_next():
    payload = views.menubar(_rows())
    payload["instances"][1]["restart_needed"] = True
    m = desktop.popover_model(payload)
    assert [i["name"] for i in m["instances"] if i["restart_needed"]] == ["sam"]
    assert desktop.restart_path("sam") == "/admin/restart/sam"

    def post(url, **kw):
        class R:
            def raise_for_status(self):
                pass

            def json(self):
                return {"path": "/admin/login?once=n1"}

        return R()

    url = desktop.window_url({"url": "https://h", "token": "t"}, post=post, to="/admin/restart/sam")
    assert url == "https://h/admin/login?once=n1&next=%2Fadmin%2Frestart%2Fsam"


# --- person pages: permissions form, options API, sheet ------------------------------------------------


def test_permissions_form_sends_only_changed_fields(tmp_path):
    app, rig = _app(tmp_path)
    with TestClient(app, client=LOCAL) as c:
        assert c.post("/admin/people/sam/permissions", data={}, follow_redirects=False).status_code == 303
        _signed_in(c, rig.svc)
        page = c.get("/admin/people/sam/permissions").text
        assert 'name="models" value="haiku" checked' in page and 'name="models" value="sonnet">' in page
        assert 'name="tools" value="Bash">' in page and "Shell commands" in page
        assert 'name="daily_budget_usd"' in page and 'value="2.0"' in page
        same = c.post("/admin/people/sam/permissions", follow_redirects=False,
                      data={"models": "haiku", "daily_budget_usd": "2", "max_concurrent": "2"})  # fmt: skip
        assert "Nothing+changed" in same.headers["location"] and rig.sent == []
        r = c.post("/admin/people/sam/permissions", follow_redirects=False,
                   data={"models": ["haiku", "sonnet"], "tools": ["Bash"], "custom_tools": "mcp__github__*",
                         "daily_budget_usd": "", "max_concurrent": "2"})  # fmt: skip
        assert r.status_code == 303 and r.headers["location"].startswith("/admin/people/sam/permissions?")
        assert "ok=1" in r.headers["location"]
        sets = [body["set"] for _n, action, body in rig.sent if action == "overrides"]
        assert sets == [{"agent.user_models": ["haiku", "sonnet"]},
                        {"delegation.user_enabled_tools": ["Bash", "mcp__github__*"]},
                        {"agent.daily_budget_usd": None}]  # fmt: skip
        assert [a[1] for a in rig.actions()].count("console.perm") == 3
        bad = c.post("/admin/people/sam/permissions", follow_redirects=False,
                     data={"models": "haiku", "daily_budget_usd": "lots", "max_concurrent": "2"})  # fmt: skip
        assert "ok=0" in bad.headers["location"] and "Daily+budget" in bad.headers["location"]
        assert c.post("/admin/people/nobody/permissions", data={}).status_code == 404


def test_permission_options_api(tmp_path):
    app, rig = _app(tmp_path)
    with TestClient(app, client=TAILNET) as c:
        token = _signed_in(c, rig.svc)
        c.cookies.clear()
        assert c.get("/admin/api/v1/permissions/options").status_code == 401
        body = c.get("/admin/api/v1/permissions/options", headers={"Authorization": f"Bearer {token}"}).json()
        assert "Bash" in body["tools"] and "mcp__*ssh*" in body["tools"]
        sam = body["instances"][1]
        assert (
            sam["name"] == "sam" and sam["models"] == ["haiku", "sonnet"] and sam["user_models"] == ["haiku"]
        )
        assert sam["daily_budget_usd"] == 2.0 and sam["pending"] == {"agent.user_models": "haiku"}
    with TestClient(app, client=("203.0.113.7", 1)) as c:
        assert c.get("/admin/api/v1/permissions/options").status_code == 404


def test_destructive_forms_open_a_sheet(tmp_path):
    app, rig = _app(tmp_path)
    with TestClient(app, client=LOCAL) as c:
        _signed_in(c, rig.svc)
        sam = c.get("/admin/people/sam/connections").text
        assert "data-sheet" in sam and "Disconnect…" in sam and ">Resume<" in sam and ">Pause<" not in sam
        r = c.post("/admin/do", headers={"X-Jarvis-Sheet": "1"},
                   data={"action": "disconnect", "target": "sam", "service": "calendar",
                         "back": "/admin/people/sam/connections"})  # fmt: skip
        assert (
            r.headers["x-sheet"] == "1"
            and "<html" not in r.text
            and "Type <code>sam</code> to confirm" in r.text
        )
        assert 'name="service" value="calendar"' in r.text and rig.sent == []
        nonce = r.text.split('name="confirm" value="')[1].split('"')[0]
        done = c.post("/admin/do", follow_redirects=False,
                      data={"action": "disconnect", "target": "sam", "service": "calendar", "confirm": nonce,
                            "typed": "sam", "back": "/admin/people/sam/connections"})  # fmt: skip
        assert done.headers["location"].startswith("/admin/people/sam/connections?msg=")
        assert rig.sent[-1] == ("sam", "connection", {"service": "calendar", "op": "disconnect"})
        undo = c.post("/admin/do", follow_redirects=False,
                      data={"action": "reset", "target": "sam", "key": "kitchen.enabled",
                            "back": "/admin/compare/features?sel=kitchen"})  # fmt: skip
        assert undo.headers["location"].startswith("/admin/compare/features?sel=kitchen&msg=")
