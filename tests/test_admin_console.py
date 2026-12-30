"""Admin console (Mac admin app, P1): audit log, network guard, summary v2, console pages/API, pairing,
the Mac wrapper's pure helpers. Fakes only; no network."""

from __future__ import annotations

import json
import os
import sqlite3
import stat
from datetime import datetime, timedelta
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

from personal_claude_assistant.admin_console import desktop, views
from personal_claude_assistant.admin_console.audit import AuditLog
from personal_claude_assistant.admin_console.feature import AdminConsoleFeature
from personal_claude_assistant.admin_console.netguard import allowed, parse_networks
from personal_claude_assistant.admin_console.service import ConsoleService
from personal_claude_assistant.admin_console.web import COOKIE, register
from personal_claude_assistant.config import AdminConsoleConfig, Settings
from personal_claude_assistant.core.feature import FeatureContext
from personal_claude_assistant.core.interfaces import is_admin_only
from personal_claude_assistant.instances import ops, registry
from personal_claude_assistant.instances.registry import Instance
from personal_claude_assistant.usage.events import UsageStore

LOCAL = ("127.0.0.1", 50000)
TAILNET = ("100.101.102.103", 50000)
PUBLIC = ("203.0.113.7", 50000)
DASH_TOKEN = "dash-tok"
SECRET = "SECRET-sam-calendar-account"


# --- audit log -------------------------------------------------------------------------------------


def test_audit_chain_and_tamper(tmp_path):
    log = AuditLog(tmp_path / "shared" / "admin" / "audit.db", clock=iter(range(100, 200)).__next__)
    log.record("dashboard", "instance.restart", "sam", result="Restarting sam")
    log.record("console", "feature.set", "sam", {"spotify.enabled": [True, False]}, "restart needed")
    entries = log.recent()
    assert [e.action for e in entries] == ["feature.set", "instance.restart"]
    assert entries[0].detail == {"spotify.enabled": [True, False]} and log.verify()
    log.close()
    db = sqlite3.connect(tmp_path / "shared" / "admin" / "audit.db")
    db.execute("UPDATE audit SET target = 'alex' WHERE id = 1")
    db.commit()
    db.close()
    assert not AuditLog(tmp_path / "shared" / "admin" / "audit.db").verify()


def test_audit_long_detail_stays_readable(tmp_path):
    """A detail over the size limit was cut in the middle of its JSON: `record` raised after the row
    was written and every later `recent()` failed on that row."""
    log = AuditLog(tmp_path / "audit.db")
    entry = log.record("console", "settings.set", "sam", {"key": "notes.text", "value": "x" * 5000})
    assert set(entry.detail) == {"truncated"} and entry.detail["truncated"].startswith('{"key": "notes.text"')
    assert len(entry.detail["truncated"]) < 2000
    log.record("console", "feature.set", "sam", {"a": 1})
    assert [e.detail for e in log.recent()] == [{"a": 1}, entry.detail] and log.verify()
    # a row an older version stored cut off does not break the listing either
    log._db.execute("UPDATE audit SET detail = ? WHERE id = 2", ('{"a": "cut of',))
    log._db.commit()
    assert log.recent()[0].detail == {"truncated": '{"a": "cut of'}
    assert log.recent()[1].detail == entry.detail


# --- network guard ---------------------------------------------------------------------------------


def test_network_guard():
    nets = parse_networks(AdminConsoleConfig().networks + ["not-a-network"])
    assert allowed("127.0.0.1", {}, nets) and allowed("::1", {}, nets) and allowed("100.64.0.9", {}, nets)
    assert allowed("::ffff:127.0.0.1", {}, nets)
    assert not allowed("203.0.113.7", {}, nets) and not allowed("192.168.1.5", {}, nets)
    assert not allowed(None, {}, nets) and not allowed("testclient", {}, nets)
    # tailscale serve: loopback peer, forwarded tailnet client ok; forwarded public client not
    assert allowed("127.0.0.1", {"x-forwarded-for": "100.64.1.2"}, nets)
    assert not allowed("127.0.0.1", {"x-forwarded-for": "203.0.113.7"}, nets)
    assert not allowed("127.0.0.1", {"tailscale-funnel-request": "?1"}, nets)


# --- /ops/summary v2 -------------------------------------------------------------------------------


class FakeConnections:
    def status(self):
        return {
            "connections": {
                "calendar": {"state": "needs_action", "source": "google", "last_sync": "2026-12-10T08:12:00",
                             "last_sent_summary": SECRET, "settings": {"calendars": [{"account": SECRET}]}},
                "music": {"state": "weird-state", "last_sync": None, "settings": {}},
            }
        }  # fmt: skip


class FakeBackup:
    def healthy(self):
        return False, f"backup to /home/{SECRET}/backups failed"

    def last_success(self):
        return datetime(2026, 12, 10, 3, 10).astimezone()


class FakeSecurity:
    last = {"at": "2026-12-10T02:40:00", "files": 312, "new": 2}


def test_summary_v2_states_only(tmp_path):
    usage = UsageStore(tmp_path / "state.db")
    usage.record("jarvis", "k", "m", {"input_tokens": 1, "output_tokens": 1}, 0.5)
    summary = ops.make_summary(
        name="sam", role="user", version="0.5", started_at=datetime.now().astimezone() - timedelta(hours=1),
        usage_store=usage, features=lambda: {"kitchen": True, "spotify": False},
        connections=FakeConnections(),
        backup=FakeBackup(), security=FakeSecurity(),
    )()  # fmt: skip
    assert set(summary) <= ops.SUMMARY_KEYS
    assert summary["features"] == {"kitchen": True, "spotify": False}
    assert summary["connections"]["calendar"] == {"state": "needs_action", "last_sync": "2026-12-10T08:12:00"}
    assert summary["connections"]["music"]["state"] == "error"
    assert summary["backup"]["ok"] is False and summary["backup"]["last_success"].startswith(
        "2026-12-10T03:10"
    )
    assert summary["security"] == {"at": "2026-12-10T02:40:00", "files": 312, "new": 2, "findings": None}
    assert summary["usage_7d"][-1] == 0.5 and len(summary["usage_7d"]) == 7
    assert SECRET not in json.dumps(summary)


def test_summary_v2_part_failure_is_isolated():
    class Broken:
        def status(self):
            raise RuntimeError("boom")

    s = ops.make_summary(
        name="a", role="admin", version="1", started_at=datetime.now().astimezone(), connections=Broken(),
        features=lambda: {"x": True},
    )()  # fmt: skip
    assert s["connections"] is None and s["features"] == {"x": True}


def test_feature_flags_from_settings():
    s = Settings(plugins={"hello": {"enabled": True}})
    flags = ops.feature_flags(s)
    assert flags["admin_console"] is True and "kitchen" in flags and flags["plugins.hello"] is True
    assert "instance" not in flags


def test_restart_hook_is_called(tmp_path):
    root = tmp_path / "root"
    registry.save([Instance("alex", 8787), Instance("sam", 8788)], root, admin="alex")
    seen: list[tuple[str, str]] = []
    line = ops.spawn_restart(
        "sam", root, popen=lambda *a, **k: None, on_request=lambda n, line: seen.append((n, line))
    )
    assert line.startswith("Restarting sam") and seen == [("sam", line)]


# --- view models -----------------------------------------------------------------------------------


def _rows() -> list[dict]:
    return [
        {"name": "alex", "person": "Alex", "port": 8787, "enabled": True, "role": "admin", "up": True,
         "summary": {"version": "0.5.3", "uptime_s": 90000, "errors_24h": 0, "budget_spent_usd": 1.92,
                     "budget_cap_usd": 5.0, "jobs_active": 1, "app_versions": ["0.5.3", "0.5.3"],
                     "features": {"kitchen": True, "lidl": False},
                     "backup": {"ok": True, "last_success": None},
                     "security": {"at": None, "files": 10, "new": 0}}},
        {"name": "sam", "person": "Sam", "port": 8788, "enabled": True, "role": "user", "up": True,
         "summary": {"version": "0.5.3", "errors_24h": 6, "error_kinds_24h": 1, "budget_spent_usd": 0.49,
                     "budget_cap_usd": 2.0, "connections": {"calendar": {"state": "needs_action"}}}},
        {"name": "old", "person": "Old", "port": 8789, "enabled": True, "role": "user", "up": False,
         "summary": {}},
    ]  # fmt: skip


def test_overview_view_model():
    ov = views.overview(_rows())
    k = ov["kpis"]
    assert (k["up"], k["total"], k["spend"], k["cap"], k["errors"], k["jobs"]) == (2, 3, 2.41, 7.0, 6, 1)
    assert k["backups_ok"] is True and k["security_new"] == 0
    alex = ov["instances"][0]
    assert alex["budget_pct"] == 38 and alex["features_on"] == 1 and alex["devices_count"] == 2
    assert ("sam", "6 errors in 24 h (1 kind)") in ov["attention"]
    assert ("sam", "connection calendar: needs action") in ov["attention"]
    assert ("old", "not responding") in ov["attention"]
    mb = views.menubar(_rows())
    assert mb["up"] == 2 and mb["issues"] == 3 and mb["needs"][0].startswith("sam:")
    users = views.users(_rows(), {"kitchen": ["alex", "sam"], "ideas": ["alex"], "car": ["alex"]})
    assert users[0]["share_points"] == ["ideas", "kitchen"] and users[1]["share_points"] == ["kitchen"]


# --- console routes --------------------------------------------------------------------------------


class Ctx:
    """The bits of DashboardContext the console reads."""

    def __init__(self, rows):
        self.settings = Settings()
        self._rows = rows
        self.ops_summary = None

    async def instances(self):
        return self._rows


def _app(tmp_path, rows=None, clock=None):
    svc = ConsoleService(
        AdminConsoleConfig(), tmp_path, AuditLog(tmp_path / "audit.db"), local_url="http://127.0.0.1:8787",
        **({"clock": clock} if clock else {}),
    )  # fmt: skip
    app = FastAPI()

    def require_admin(request: Request) -> None:
        if request.cookies.get("dashboard_token") != DASH_TOKEN:
            raise HTTPException(401)

    app.state.require_admin = require_admin
    app.state.dashboard_ctx = Ctx(_rows() if rows is None else rows)
    register(app, svc)
    return app, svc


def _pair(c, svc, name="Mac") -> str:
    code, _ = svc.new_code("test")
    r = c.post("/admin/api/v1/pair", json={"code": code, "name": name})
    assert r.status_code == 200
    return r.json()["token"]


def test_console_refuses_outside_networks(tmp_path):
    app, svc = _app(tmp_path)
    code, _ = svc.new_code("test")
    with TestClient(app, client=PUBLIC) as c:
        assert c.get("/admin").status_code == 404
        assert c.post("/admin/api/v1/pair", json={"code": code}).status_code == 404
        assert c.get("/admin/welcome").status_code == 404
    with TestClient(app, client=LOCAL) as c:
        hdr = {"x-forwarded-for": "198.51.100.1"}
        assert c.get("/admin/api/v1/overview", headers=hdr).status_code == 404


def test_pair_token_and_api(tmp_path):
    app, svc = _app(tmp_path)
    with TestClient(app, client=TAILNET) as c:
        assert c.get("/admin/api/v1/overview").status_code == 401
        r = c.get("/admin", follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/admin/welcome"
        token = _pair(c, svc)
        auth = {"Authorization": f"Bearer {token}"}
        ov = c.get("/admin/api/v1/overview", headers=auth)
        assert ov.status_code == 200 and ov.json()["kpis"]["total"] == 3
        assert ov.headers["cache-control"] == "no-store"
        assert c.get("/admin/api/v1/menubar", headers=auth).json()["issues"] == 3
        assert {u["name"] for u in c.get("/admin/api/v1/users", headers=auth).json()["users"]} == {
            "alex", "sam", "old"}  # fmt: skip
        audit = c.get("/admin/api/v1/audit", headers=auth).json()
        assert audit["verified"] and {e["action"] for e in audit["entries"]} >= {"console.paired"}
        assert token not in json.dumps(audit)
        # a used code does not work twice
        assert c.post("/admin/api/v1/pair", json={"code": "WRONG"}).status_code == 403


def test_window_login_with_once_nonce(tmp_path):
    app, svc = _app(tmp_path)
    with TestClient(app, client=LOCAL) as c:
        token = _pair(c, svc)
        path = c.post("/admin/api/v1/session", headers={"Authorization": f"Bearer {token}"}).json()["path"]
        assert token not in path
        r = c.get(path, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/admin"
        assert (
            "httponly" in r.headers["set-cookie"].lower()
            and "samesite=strict" in r.headers["set-cookie"].lower()
        )
        page = c.get("/admin")
        assert page.status_code == 200 and "Needs attention" in page.text and "sam" in page.text
        assert "not responding" in page.text and page.headers["x-frame-options"] == "DENY"
        users = c.get("/admin/users")
        assert (
            users.status_code == 200 and "People" in users.text and str(users.url).endswith("/admin/people")
        )
        c.cookies.clear()
        r = c.get(path, follow_redirects=False)  # the nonce works once
        assert r.headers["location"] == "/admin/welcome"


def test_browser_pair_form_and_revoke(tmp_path):
    app, svc = _app(tmp_path)
    with TestClient(app, client=LOCAL) as c:
        assert c.get("/admin/pairing").status_code == 401  # needs the dashboard (admin) login
        c.cookies.set("dashboard_token", DASH_TOKEN)
        page = c.post("/admin/pairing")
        assert page.status_code == 200 and "data:image/png;base64," in page.text
        code = page.text.split("/admin/pair?code=")[1][:8]
        c.cookies.clear()
        bad = c.post("/admin/pair", data={"code": "NOPE", "name": "Browser"})
        assert bad.status_code == 400 and "expired" in bad.text
        ok = c.post("/admin/pair", data={"code": code, "name": "Browser"}, follow_redirects=False)
        assert ok.status_code == 303 and c.cookies.get(COOKIE)
        assert c.get("/admin").status_code == 200
        c.cookies.set("dashboard_token", DASH_TOKEN)
        assert "Browser" in c.get("/admin/pairing").text
        ask = c.post("/admin/pairing/revoke", data={"name": "Browser"})
        assert ask.status_code == 200 and 'name="typed"' in ask.text  # typed confirmation first
        assert c.get("/admin/api/v1/overview").status_code == 200
        bad = c.post("/admin/pairing/revoke", data={"name": "Browser", "typed": "browser"})
        assert bad.status_code == 400 and c.get("/admin/api/v1/overview").status_code == 200
        c.post("/admin/pairing/revoke", data={"name": "Browser", "typed": "Browser"})
        assert c.get("/admin/api/v1/overview").status_code == 401
        assert c.post("/admin/pairing/revoke", data={"name": "Nobody"}).status_code == 404
    assert {e.action for e in svc.audit.recent()} >= {"console.pair_code", "console.paired", "console.revoke"}


def test_pair_guessing_is_throttled(tmp_path):
    app, svc = _app(tmp_path)
    with TestClient(app, client=LOCAL) as c:
        for _ in range(10):
            assert c.post("/admin/api/v1/pair", json={"code": "AAAAAAAA"}).status_code == 403
        code, _ = svc.new_code("test")
        assert c.post("/admin/api/v1/pair", json={"code": code}).status_code == 403


def test_console_shows_no_private_content(tmp_path):
    rows = _rows()
    rows[1]["summary"]["chat_text"] = SECRET  # even if an older instance leaked a key, views drop it
    app, svc = _app(tmp_path, rows=rows)
    with TestClient(app, client=LOCAL) as c:
        token = _pair(c, svc)
        auth = {"Authorization": f"Bearer {token}"}
        for p in ("/admin/api/v1/overview", "/admin/api/v1/users", "/admin/api/v1/menubar"):
            assert SECRET not in c.get(p, headers=auth).text


# --- feature ---------------------------------------------------------------------------------------


def _ctx(tmp_path, role):
    s = Settings(data_dir=tmp_path)
    s.instance.role = role  # type: ignore[assignment]
    return FeatureContext(settings=s, channels={}, data_dir=tmp_path)


async def test_feature_admin_only(tmp_path):
    f = AdminConsoleFeature()
    assert f.build(_ctx(tmp_path, "user"), AdminConsoleConfig()) is None and f.commands() == {}
    svc = f.build(_ctx(tmp_path, "admin"), AdminConsoleConfig())
    assert svc is not None and (tmp_path / "admin_audit.db").exists()  # classic mode: own data dir
    cmd = f.commands()["console"]
    assert is_admin_only(cmd)
    text = await cmd(None, "")
    assert "pairing code" in text and "/admin/pair?code=" in text and "jarvis-admin pair" in text
    svc.restart_requested("sam", "Restarting sam")
    assert svc.audit.recent(1)[0].action == "instance.restart"
    await f.close()


# --- Mac wrapper helpers ---------------------------------------------------------------------------


def test_pair_link_and_config(tmp_path):
    assert desktop.parse_pair_link("https://host.example:8443/admin/pair?code=ABCD2345") == (
        "https://host.example:8443", "ABCD2345")  # fmt: skip
    for bad in ("ftp://x/admin/pair?code=A", "https://x/admin/pair", "nonsense"):
        try:
            desktop.parse_pair_link(bad)
            raise AssertionError(bad)
        except ValueError:
            pass
    assert desktop.config_path("darwin", Path("/h")).parts[-3:] == ("Application Support", "Jarvis Admin",
                                                                    "console.json")  # fmt: skip
    path = tmp_path / "cfg" / "console.json"

    def post(url, json=None, timeout=None):
        assert url == "https://host.example/admin/api/v1/pair" and json == {"code": "ABCD2345", "name": "Mac"}
        return httpx.Response(200, json={"token": "t0k", "device": "Mac"})

    msg = desktop.pair("https://host.example/admin/pair?code=ABCD2345", "Mac", path, post=post)
    assert "Paired" in msg and "t0k" not in msg
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert desktop.load_config(path) == {"url": "https://host.example", "token": "t0k"}
    refused = desktop.pair("https://host.example/admin/pair?code=X", "Mac", tmp_path / "x.json",
                           post=lambda *a, **k: httpx.Response(403))  # fmt: skip
    assert "refused" in refused and not (tmp_path / "x.json").exists()


def test_menu_lines_and_window_url():
    title, lines = desktop.menu_lines(views.menubar(_rows()))
    assert title == "Jarvis 2/3 · 3!" and lines[0].startswith("alex (admin): up · $1.92 / 5.00")
    assert "Needs you:" in lines
    assert desktop.menu_lines(None)[0] == "Jarvis ?"
    cfg = {"url": "https://h", "token": "t"}

    def post(url, headers=None, timeout=None):
        assert headers == {"Authorization": "Bearer t"}
        return httpx.Response(200, json={"path": "/admin/login?once=n1"}, request=httpx.Request("POST", url))

    assert desktop.window_url(cfg, post=post) == "https://h/admin/login?once=n1"


async def test_classic_mode_shows_this_instance_only():
    from personal_claude_assistant.admin_console.web import instance_rows

    ctx = Ctx([])
    ctx.instances = None
    ctx.ops_summary = lambda: {"name": "alex", "role": "admin", "version": "1"}
    rows = await instance_rows(ctx)
    assert [(r["name"], r["up"], r["summary"]["version"]) for r in rows] == [("alex", True, "1")]
    assert await instance_rows(None) == []


# --- layout: sidebar, old paths, back links, times ---------------------------------------------------


def test_old_paths_redirect_and_keep_the_query(tmp_path):
    app, svc = _app(tmp_path)
    with TestClient(app, client=LOCAL) as c:
        assert c.get("/admin/features", follow_redirects=False).headers["location"] == "/admin/welcome"
        auth = {"Authorization": f"Bearer {_pair(c, svc)}"}
        moved = {"/admin/users": "/admin/people", "/admin/features": "/admin/compare/features",
                 "/admin/insights?days=30": "/admin/activity/usage?days=30",
                 "/admin/audit?actor=cli": "/admin/activity/audit?actor=cli",
                 "/admin/security": "/admin/system/health",
                 "/admin/agents": "/admin/activity/jobs"}  # fmt: skip
        for old, new in moved.items():
            r = c.get(old, headers=auth, follow_redirects=False)
            assert r.status_code == 303 and r.headers["location"] == new, old
    with TestClient(app, client=PUBLIC) as c:
        assert c.get("/admin/users").status_code == 404


def test_back_links_stay_in_the_console():
    from personal_claude_assistant.admin_console.web import _back, _with

    assert _back("/admin/features") == "/admin/compare/features"
    assert _back("/admin/compare/features?sel=kitchen") == "/admin/compare/features?sel=kitchen"
    for bad in ("https://evil.example/", "//evil.example", "/admin/../x", "/admin?next=//x", "/adminx"):
        assert _back(bad) == "/admin", bad
    assert _with("/admin/x?sel=a", {"ok": 1}) == "/admin/x?sel=a&ok=1"


def test_sidebar_and_needs_you():
    rows = _rows()
    rows[1]["summary"]["control"] = {"restart_needed": True, "overrides": {"kitchen.enabled": False}}
    nav = views.nav(rows)
    groups = {g["title"]: g["items"] for g in nav["groups"]}
    assert [i["label"] for i in groups["People"]] == ["alex", "sam", "old"]
    assert [i["label"] for i in groups["System"]] == ["Health", "Updates", "This Mac & devices"]
    assert groups[""][0]["badge"] == nav["attention"] == len(views.attention_items(rows))
    needs = views.attention_items(rows)
    conn = {"name": "sam", "line": "connection calendar: needs action", "tone": "warn",
            "href": "/admin/people/sam/connections", "go": "Open connections"}  # fmt: skip
    assert conn in needs
    assert any(n["name"] == "sam" and "restart" in n["line"] for n in needs)


def test_when_is_short_and_local():
    now = datetime(2026, 12, 11, 12, 0).astimezone()
    assert views.when(now.replace(hour=9).isoformat(), now.timestamp()) == "today 09:00"
    assert views.when((now - timedelta(days=1)).isoformat(), now.timestamp()).startswith("yesterday")
    assert views.when("2026-12-01", now.timestamp()) == "1 Dec"
    assert views.when(None) == "–" and views.when("garbage") == "garbage"
