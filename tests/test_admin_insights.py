"""Admin console P3: notification counter, summary insights/jobs/backup parts, Insights / Agents & jobs /
Security & backups / Audit log screens, the /admin/events stream, the Mac popover helpers. Fakes only."""

from __future__ import annotations

import json
from contextlib import contextmanager
from datetime import datetime, timedelta
from types import SimpleNamespace

import httpx
from fakes import FakeChannel
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

from personal_claude_assistant.admin_console import desktop, views
from personal_claude_assistant.admin_console.audit import AuditLog
from personal_claude_assistant.admin_console.service import ConsoleService
from personal_claude_assistant.admin_console.web import event_stream, live_marks, register
from personal_claude_assistant.backup.service import BackupService
from personal_claude_assistant.config import AdminConsoleConfig, BackupConfig, Settings
from personal_claude_assistant.core.interfaces import Notice
from personal_claude_assistant.core.notice_count import NoticeCounter
from personal_claude_assistant.core.notify import Notify
from personal_claude_assistant.delegation.store import JobStore
from personal_claude_assistant.instances import ops
from personal_claude_assistant.usage.events import UsageStore

LOCAL = ("127.0.0.1", 50000)
PUBLIC = ("203.0.113.7", 50000)
SECRET = "SECRET-task-text-for-the-coder"
NOW = datetime(2026, 12, 11, 12, 0).astimezone()


# --- notification counter --------------------------------------------------------------------------


def test_notice_counter_counts_by_day_kind_tier(tmp_path):
    clock = iter([NOW - timedelta(days=1)] + [NOW] * 10).__next__
    c = NoticeCounter(tmp_path / "notices.db", clock=clock)
    c.add("report", "whenever", "held")
    c.add("safety", "act_now")
    c.add("made-up kind", "loud")
    d = c.daily(7)
    assert len(d["sent"]) == 7 and d["sent"][-1] == 2 and d["held"][-2] == 1
    assert d["by_kind"] == {"report": 1, "safety": 1, "other": 1}
    assert d["by_tier"] == {"whenever": 1, "act_now": 1, "other": 1}


async def test_notify_counts_sent_and_held(tmp_path):
    ch = FakeChannel("discord")
    n = Notify({"discord": ch}, "discord", lambda: {"discord": "c1"}, direct=frozenset({"discord"}))
    n.counter = NoticeCounter(tmp_path / "notices.db")

    class Gate:
        def consider(self, text, notice, card, has_actions):
            return notice.kind == "nudge"

    n.gate = Gate()
    await n.send("hello", kind="report")
    await n.send("later", kind="nudge")
    d = n.counter.daily(1)
    assert d["sent"] == [1] and d["held"] == [1] and d["by_kind"] == {"report": 1, "nudge": 1}

    class Broken:
        def add(self, *a):
            raise OSError("disk full")

    n.counter = Broken()
    assert await n.send("still goes out", kind="report") == ["1"]  # a count never blocks a message
    assert isinstance(Notice(kind="report"), Notice)


# --- summary parts -----------------------------------------------------------------------------------


def test_summary_insights_jobs_backup(tmp_path):
    usage = UsageStore(tmp_path / "state.db")
    usage.record("jarvis", "k", "m", {}, 0.5)
    usage.record("agent", "job1", "m", {}, 0.25, agent="coder")
    jobs = JobStore(tmp_path / "state.db")
    j1 = jobs.create("coder", SECRET, "app", "chat-1")
    jobs.update(j1.id, status="running", summary=SECRET, error=SECRET)
    j2 = jobs.create("research", SECRET, "app", "chat-1")
    jobs.update(j2.id, status="done", cost_usd=0.123, turns=4, report=SECRET, recovery="resumed")
    j3 = jobs.create("research", SECRET, "app", "chat-1")
    jobs.update(j3.id, status="interrupted", recovery=SECRET)  # unknown label: never passed on
    counter = NoticeCounter(tmp_path / "notices.db")
    counter.add("report", "whenever")
    backup = BackupService(BackupConfig(), [], tmp_path / "b", tmp_path / "backup_state.json", tmp_path)
    backup.state.update(last_success=NOW.isoformat(), restore={"at": NOW.isoformat(), "ok": False,
                        "detail": f"{SECRET}.db: malformed"})  # fmt: skip
    backup.disk = lambda: {"free_gb": 3.21, "min_gb": 5.0, "low": True}
    s = ops.make_summary(
        name="sam", role="user", version="0.6", started_at=datetime.now().astimezone(),
        usage_store=usage, jobs=jobs, notices=counter, backup=backup,
    )()  # fmt: skip
    assert set(s) <= ops.SUMMARY_KEYS and SECRET not in json.dumps(s)
    ins = s["insights"]
    assert len(ins["days"]) == 30 and ins["spend"][-1] == 0.75 and ins["runs"][-1] == 2
    assert ins["agent_runs"][-1] == 1 and ins["notices_sent"][-1] == 1
    assert ins["notices_by_kind"] == {"report": 1}
    assert s["jobs"]["running"] == 1 and s["jobs"]["queued"] == 0
    assert {r["agent"] for r in s["jobs"]["recent"]} == {"coder", "research"}
    assert set(s["jobs"]["recent"][0]) == set(ops.JOB_FIELDS)
    assert {r["recovery"] for r in s["jobs"]["recent"]} == {None, "resumed"}
    assert s["backup"]["restore"]["ok"] is False and "detail" not in s["backup"]["restore"]
    assert s["backup"]["disk"] == {"free_gb": 3.2, "min_gb": 5.0, "low": True}


def test_backup_disk_against_limit(tmp_path):
    b = BackupService(BackupConfig(disk_min_gb=5), [], tmp_path / "b", tmp_path / "s.json", tmp_path)
    low = b.disk(usage=lambda p: SimpleNamespace(free=2 * 1024**3))
    assert low == {"free_gb": 2.0, "min_gb": 5.0, "low": True}
    assert b.disk(usage=lambda p: SimpleNamespace(free=50 * 1024**3))["low"] is False

    def broken(p):
        raise OSError

    assert b.disk(usage=broken) is None


# --- view models ---------------------------------------------------------------------------------------


def _days(n=30):
    return [(NOW.date() - timedelta(days=i)).isoformat() for i in range(n - 1, -1, -1)]


def _rows() -> list[dict]:
    ins = {
        "days": _days(),
        "spend": [0.0] * 29 + [1.5],
        "runs": [1] * 30,
        "agent_runs": [0] * 29 + [2],
        "notices_sent": [1] * 30,
        "notices_held": [0] * 30,
        "notices_by_kind": {"report": 20, "safety": 10},
    }
    return [
        {"name": "alex", "role": "admin", "enabled": True, "up": True,
         "summary": {"budget_spent_usd": 1.5, "insights": ins,
                     "jobs": {"queued": 1, "running": 1, "waiting": 0,
                              "recent": [{"id": "j1", "agent": "coder", "status": "running", "task": SECRET,
                                          "cost_usd": 0.1, "turns": 2}]},
                     "backup": {"ok": True, "last_success": NOW.isoformat(),
                                "restore": {"at": NOW.isoformat(), "ok": True},
                                "disk": {"free_gb": 2.0, "min_gb": 5.0, "low": True}},
                     "security": {"at": NOW.isoformat(), "files": 40, "new": 1, "findings": 3}}},
        {"name": "sam", "role": "user", "enabled": True, "up": False, "summary": {}},
    ]  # fmt: skip


def test_insights_agents_security_views():
    ins = views.insights(_rows(), 7)
    alex = ins["instances"][0]
    assert ins["days"] == 7 and alex["spend"] == 1.5 and alex["runs"] == 7 and alex["agent_runs"] == 2
    assert alex["sent"] == 7 and alex["by_kind"][0] == ("report", 20)
    assert ins["instances"][1]["has_data"] is False
    assert len(ins["spend"]["bars"]) == 7 and ins["spend"]["bars"][-1]["tip"].endswith("$1.50")
    assert views.insights(_rows(), 30)["notices"]["total"] == 30
    ag = views.agents(_rows())
    assert (ag[0]["queued"], ag[0]["running"]) == (1, 1) and "task" not in ag[0]["recent"][0]
    assert ag[1]["known"] is False
    sx = views.security(_rows())
    assert sx[0]["disk"]["low"] and sx[0]["restore"]["ok"] and sx[1]["scan"] is None
    assert "low disk space (2.0 GB free)" in views.issues(_rows()[0])


def test_audit_view_filters(tmp_path):
    log = AuditLog(tmp_path / "audit.db")
    log.record("console:Mac", "console.feature", "sam", {"kitchen.enabled": False}, "restart needed")
    log.record("dashboard", "console.revoke", "Browser", result="1 device(s) revoked")
    log.record("cli", "instance.restart", "alex", result="Restarting alex")
    entries = log.recent()
    assert [e["target"] for e in views.audit(entries, actor="console")["entries"]] == ["sam"]
    assert [e["target"] for e in views.audit(entries, action="instance.")["entries"]] == ["alex"]
    assert [e["target"] for e in views.audit(entries, q="kitchen")["entries"]] == ["sam"]
    assert views.audit(entries)["actors"] == ["cli", "console", "dashboard"]


# --- routes ------------------------------------------------------------------------------------------


class Ctx:
    def __init__(self, rows):
        self.settings = Settings()
        self.rows = rows
        self.ops_summary = None

    async def instances(self):
        return self.rows


def _app(tmp_path, rows=None):
    svc = ConsoleService(AdminConsoleConfig(), tmp_path, AuditLog(tmp_path / "audit.db"))
    app = FastAPI()

    def require_admin(request: Request) -> None:
        raise HTTPException(401)

    app.state.require_admin = require_admin
    app.state.dashboard_ctx = Ctx(_rows() if rows is None else rows)
    register(app, svc)
    return app, svc


def _token(c, svc) -> str:
    code, _ = svc.new_code("test")
    return c.post("/admin/api/v1/pair", json={"code": code, "name": "Mac"}).json()["token"]


P3_PAGES = ("/admin/insights", "/admin/insights?days=30", "/admin/agents", "/admin/security", "/admin/audit")
P3_API = ("/admin/api/v1/insights", "/admin/api/v1/agents", "/admin/api/v1/security", "/admin/audit.csv")


def test_p3_routes_guarded_and_private(tmp_path):
    app, svc = _app(tmp_path)
    with TestClient(app, client=PUBLIC) as c:
        for p in (*P3_PAGES, *P3_API, "/admin/events"):
            assert c.get(p).status_code == 404, p
    with TestClient(app, client=LOCAL) as c:
        for p in (*P3_API, "/admin/events"):
            assert c.get(p).status_code == 401, p
        for p in P3_PAGES:
            assert c.get(p, follow_redirects=False).status_code == 303, p
        auth = {"Authorization": f"Bearer {_token(c, svc)}"}
        for p in (*P3_PAGES, *P3_API):
            r = c.get(p, headers=auth)
            assert r.status_code == 200 and SECRET not in r.text, p
        assert "<svg" in c.get("/admin/insights", headers=auth).text
        assert "coder" in c.get("/admin/agents", headers=auth).text
        assert "3.2 GB" not in c.get("/admin/security", headers=auth).text  # rows: 2.0 GB
        assert "2.0 GB free" in c.get("/admin/security", headers=auth).text
        audit = c.get("/admin/audit?actor=pairing", headers=auth).text
        assert "hash chain verified" in audit and "console.paired" in audit
        assert c.get("/admin/api/v1/audit?action=console.pair_code", headers=auth).json()["entries"][0][
            "action"] == "console.pair_code"  # fmt: skip
        assert "console.paired" in c.get("/admin/audit.csv", headers=auth).text
        assert 'EventSource("/admin/events")' in c.get("/admin", headers=auth).text


def test_audit_csv_neutralises_formulas(tmp_path):
    app, svc = _app(tmp_path)
    svc.audit.record("console:Mac", "console.feature", "=HYPERLINK(1)", result="+1")
    with TestClient(app, client=LOCAL) as c:
        auth = {"Authorization": f"Bearer {_token(c, svc)}"}
        text = c.get("/admin/audit.csv", headers=auth).text
        assert "'=HYPERLINK(1)" in text and "'+1" in text


def test_audit_screen_shows_broken_chain(tmp_path):
    import sqlite3

    app, svc = _app(tmp_path)
    with TestClient(app, client=LOCAL) as c:
        auth = {"Authorization": f"Bearer {_token(c, svc)}"}
        db = sqlite3.connect(tmp_path / "audit.db")
        db.execute("UPDATE audit SET target = 'x' WHERE id = 1")
        db.commit()
        db.close()
        assert "hash chain broken" in c.get("/admin/audit", headers=auth).text


async def test_event_stream_sends_changes_only():
    marks = iter(
        [
            {"overview": "a", "audit": "1"},
            {"overview": "a", "audit": "1"},
            {"overview": "b", "audit": "1"},
            {"overview": "b", "audit": "2"},
            {"overview": "b", "audit": "2"},
        ]
    )

    async def next_marks():
        return next(marks)

    async def connected():
        return False

    out = [x async for x in event_stream(next_marks, connected, tick=0, max_ticks=4)]
    events = [x for x in out if x.startswith("event:")]
    assert events == ["event: overview\ndata: changed\n\n", "event: audit\ndata: changed\n\n"]
    assert out[0].startswith("retry:")

    async def gone():
        return True

    marks = iter([{"overview": "a"}] * 3)
    assert [x async for x in event_stream(next_marks, gone, tick=0, max_ticks=3)] == ["retry: 5000\n\n"]


def test_live_marks_ignore_uptime():
    rows = _rows()
    first = live_marks(rows)
    rows[0]["summary"]["uptime_s"] = 999
    assert live_marks(rows) == first
    rows[0]["summary"]["jobs"]["running"] = 2
    assert live_marks(rows) != first


# --- Mac popover helpers --------------------------------------------------------------------------------


def test_popover_model():
    m = desktop.popover_model(views.menubar(_rows()))
    assert m["reachable"] and m["headline"] == "1 of 2 up · $1.50 today"
    assert m["instances"][0] == {
        "name": "alex",
        "role": "admin",
        "status": "up",
        "spend": "$1.50",
        "restart_needed": False,
    }
    assert any("sam: not responding" == n for n in m["needs"])
    off = desktop.popover_model(None)
    assert off["reachable"] is False and off["title"] == "Jarvis ?"


def test_sse_events_and_watch():
    lines = ["retry: 5000", "", ": ping", "", "event: overview", "data: changed", "", "event: audit",
             "data: changed", ""]  # fmt: skip
    assert list(desktop.sse_events(lines)) == ["overview", "audit"]
    import threading

    stop = threading.Event()
    calls: list[str] = []
    seen: dict = {}

    @contextmanager
    def stream(method, url, headers=None, timeout=None):
        seen.update(url=url, headers=headers)
        if len(calls) > 2:
            stop.set()
            raise httpx.ConnectError("gone")
        yield SimpleNamespace(status_code=200, iter_lines=lambda: iter(lines))

    desktop.watch({"url": "https://h", "token": "t"}, lambda: calls.append("x"), stop, stream=stream,
                  retry_s=0)  # fmt: skip
    assert seen == {"url": "https://h/admin/events", "headers": {"Authorization": "Bearer t"}}
    assert len(calls) >= 3  # first load, the overview event, the fallback refresh


def test_popover_sections_jobs_and_backup_all():
    rows = _rows()
    rows[0]["summary"]["budget_cap_usd"] = 5.0
    mb = views.menubar(rows)
    assert mb["jobs_active"] == 2 and mb["jobs"] == [{"instance": "alex", "id": "j1", "agent": "coder",
                                                      "status": "running"}]  # fmt: skip
    assert SECRET not in json.dumps(mb)
    m = desktop.popover_model(mb)
    assert m["jobs"] == [{"line": "alex · coder", "status": "running"}] and m["jobs_active"] == 2
    assert m["bars"] == {"alex": 30, "sam": None} and m["pct"] == 30 and m["spend"] == "$1.50"
    assert m["status"] == f"{len(m['needs'])} need{'s' if len(m['needs']) == 1 else ''} you"
    assert m["tone"] == "warn" and m["up_names"] == ["alex"] and m["restarts"] == []
    mb["instances"][1]["restart_needed"] = True
    assert desktop.popover_model(mb)["restarts"] == ["sam"]
    assert desktop.popover_model({"instances": [], "needs": []})["status"] == "All good"
    off = desktop.popover_model(None)
    assert off["status"] == "Not reachable" and off["jobs"] == [] and off["tone"] == "bad"

    sent = []

    def post(url, headers=None, json=None, timeout=None):
        sent.append((url, json))
        if json["target"] == "sam":
            raise httpx.ConnectError("gone")
        return httpx.Response(200, json={"line": "alex: backup ok"}, request=httpx.Request("POST", url))

    lines = desktop.backup_all({"url": "https://h", "token": "t"}, ["alex", "sam"], post=post)
    assert lines == ["alex: backup ok", "sam: backup not started (ConnectError)"]
    assert sent[0] == ("https://h/admin/api/v1/control", {"action": "backup", "target": "alex"})


def test_jobs_table_one_list_with_person_filter():
    from personal_claude_assistant.admin_console import people

    jt = people.jobs_table(_rows())
    assert [(j["instance"], j["agent"]) for j in jt["jobs"]] == [("alex", "coder")] and "task" not in jt[
        "jobs"
    ][0]
    assert jt["totals"] == {"running": 1, "waiting": 0, "queued": 1} and jt["unknown"] == ["sam"]
    assert people.jobs_table(_rows(), "sam")["jobs"] == []
