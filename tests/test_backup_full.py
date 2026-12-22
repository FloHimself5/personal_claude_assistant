"""Backup on a new machine, copies that open anywhere, workspace and config files, alerts while it fails."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from fakes import DtClock as Clock

from personal_claude_assistant.backup.feature import BackupFeature
from personal_claude_assistant.backup.service import BackupService
from personal_claude_assistant.config import BackupConfig


def make_db(p: Path) -> None:
    con = sqlite3.connect(p)
    con.execute("CREATE TABLE t (x)")
    con.execute("INSERT INTO t VALUES (1)")
    con.commit()
    con.close()


@pytest.fixture
def env(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    make_db(data / "state.db")
    clock = Clock(datetime(2026, 3, 10, 3, 0).astimezone())
    svc = BackupService(
        BackupConfig(), [("data", data)], tmp_path / "bk", data / "backup_state.json", data, clock=clock
    )
    return svc, clock, data


def test_first_backup_creates_missing_parents_private_and_leaves_existing_modes(env, tmp_path):
    svc, _c, _d = env
    home = tmp_path / "home"
    home.mkdir()
    home.chmod(0o755)
    svc.dest = home / "Jarvis" / "backups" / "one"
    assert "backup ok" in svc.run_sync()
    assert home.stat().st_mode & 0o777 == 0o755
    for p in (home / "Jarvis", home / "Jarvis" / "backups", svc.dest):
        assert p.stat().st_mode & 0o777 == 0o700


def test_wal_database_is_restored_and_read(env, tmp_path):
    """Live stores use WAL. The copy must be one plain file: opening it must not need side files."""
    svc, _c, data = env
    live = sqlite3.connect(data / "app.db")
    live.execute("PRAGMA journal_mode=WAL")
    live.execute("CREATE TABLE t (x)")
    live.execute("INSERT INTO t VALUES (41)")
    live.commit()  # still open and not checkpointed, like in the running service
    day = svc.backup()
    copy = day / "data" / "app.db"
    assert copy.read_bytes()[18:20] == b"\x01\x01"  # 2 = WAL: needs side files to be opened
    copy.parent.chmod(0o500)  # nothing can be created next to it
    try:
        assert svc.restore_test(day)["ok"]
    finally:
        copy.parent.chmod(0o700)
    live.close()
    restored = tmp_path / "restored" / "app.db"
    restored.parent.mkdir()
    restored.write_bytes(copy.read_bytes())
    con = sqlite3.connect(restored)
    assert con.execute("SELECT x FROM t").fetchall() == [(41,)]
    con.execute("INSERT INTO t VALUES (42)")
    con.close()


def test_restore_test_reads_older_copies_that_are_still_marked_as_wal(env):
    svc, _c, _d = env
    day = svc.backup()
    con = sqlite3.connect(day / "data" / "state.db")
    con.execute("PRAGMA journal_mode=WAL")
    con.close()
    (day / "data").chmod(0o500)
    try:
        assert svc.restore_test(day)["ok"]
    finally:
        (day / "data").chmod(0o700)


@pytest.fixture
def full(env, tmp_path):
    svc, _clock, _data = env
    ws = tmp_path / "workspace"
    files = {
        "memory/MEMORY.md": "remember the milk",
        "plans/list.txt": "a",
        ".env": "A=1",
        "api_token.txt": "x",
        "key.txt": "AGE-SECRET-KEY-1ABC",
        ".mcp.json": '{"url": "http://x", "password": "hunter2hunter2"}',
        "proj/package.json": "{}",
        "proj/build/out.js": "x",
        "proj/node_modules/a/index.js": "x",
        "proj/.venv/x.py": "x",
        "build/house plans.md": "keep",
        "wt/.git": "gitdir: /elsewhere",
        "wt/code.py": "x",
        "cloned/.git/config": '[remote "origin"]',
        "cloned/readme.md": "x",
        "only-here/.git/config": "[core]",
    }
    for rel, text in files.items():
        (ws / rel).parent.mkdir(parents=True, exist_ok=True)
        (ws / rel).write_text(text)
    (ws / "ideas.md").symlink_to(tmp_path / "shared-ideas.md")
    (ws / "big.bin").write_bytes(b"0" * 9000)
    make_db(ws / "notes.db")
    (ws / "thumbs.db").write_bytes(b"not sqlite")
    cfg = tmp_path / "config.yaml"
    cfg.write_text("name: Test\nmax_tokens: 5\napp_password: abcd1234efgh\nmail: me@example.com\n")
    agents = tmp_path / "agents.yaml"
    agents.write_text("agents: {}\n")
    svc.workspace, svc.config_files = ws, [cfg, agents, tmp_path / "missing.yaml"]
    return svc


def test_backup_has_workspace_and_config_without_secrets_and_leftovers(full):
    day = full.backup()
    ws = day / "workspace"
    assert {p.relative_to(ws).as_posix() for p in ws.rglob("*") if p.is_file()} == {
        "memory/MEMORY.md",
        "plans/list.txt",
        ".mcp.json",
        "proj/package.json",
        "build/house plans.md",
        "cloned/readme.md",
        "only-here/.git/config",
        "big.bin",
        "notes.db",
        "thumbs.db",
    }
    assert (ws / "memory/MEMORY.md").read_text() == "remember the milk"
    assert (ws / "memory/MEMORY.md").stat().st_mode & 0o777 == 0o600
    assert "hunter2" not in (ws / ".mcp.json").read_text()
    text = (day / "config/config.yaml").read_text()
    assert "abcd1234" not in text and "max_tokens: 5" in text and "me@example.com" in text
    assert (day / "config/agents.yaml").read_text() == "agents: {}\n"
    note = json.loads((day / "BACKUP.json").read_text())
    assert set(note["masked"]) == {"config/config.yaml", "workspace/.mcp.json"}
    assert "ideas.md" in note["links"]
    why = {s["path"]: s["why"] for s in note["skipped"]}
    assert why[".env"] == why["key.txt"] == why["api_token.txt"] == "holds a secret"
    assert why["wt/"] == why["proj/node_modules/"] == why["cloned/.git/"] == "can be regenerated"
    assert full.restore_test(day)["ok"]  # thumbs.db is no database and no damage


def test_size_guard_keeps_the_small_files_and_reports_the_rest(full):
    full.cfg = BackupConfig(workspace_max_file_mb=8500 / 1024**2)
    assert "backup ok" in full.run_sync()
    day = Path(full.state["folder"])
    assert not (day / "workspace/big.bin").exists() and (day / "workspace/memory/MEMORY.md").exists()
    assert {"path": "big.bin", "why": "too big", "bytes": 9000} in full.report.skipped
    assert "Left out:" in full.status()
    full.cfg = BackupConfig(workspace_max_total_mb=5000 / 1024**2)
    day = full.backup()
    assert any(s["why"] == "workspace limit reached" for s in full.report.skipped)
    assert (day / "workspace/memory/MEMORY.md").exists()


class FakeNotify:
    def __init__(self):
        self.sent = []

    async def send(self, text, actions=None, **kw):
        self.sent.append((text, kw))


def feature_for(svc, role="admin"):
    ns = SimpleNamespace
    f = BackupFeature()
    f.svc = svc
    settings = ns(instance=ns(role=role), notifications=ns(language="en"))
    f.ctx = ns(notify=FakeNotify(), settings=settings)
    return f


async def test_failing_backup_alerts_once_by_day_reminds_and_stays_in_the_inbox(env, monkeypatch):
    monkeypatch.delenv("JARVIS_HOME", raising=False)
    svc, clock, data = env
    f = feature_for(svc)
    svc.run_sync()
    assert f.inbox_items() == [] and not await f.alert_if_due()
    (data / "bad.db").write_bytes(b"not a database" * 100)
    prints = set()
    for _night in range(7):
        clock.now = clock.now.replace(hour=3) + timedelta(days=1)
        svc.run_sync()
        assert not await f.alert_if_due()  # nobody is woken up at 3
        clock.now = clock.now.replace(hour=9)
        await f.alert_if_due()
        await f.alert_if_due()
        (item,) = f.inbox_items()
        assert item["urgency"] == "high" and "since 2026-03-11" in item["body"]
        prints.add(item["fp"])
    assert len(f.ctx.notify.sent) == 3  # day 1, 4 and 7
    text, kw = f.ctx.notify.sent[0]
    assert "Backups have not worked since 2026-03-11" in text and "DatabaseError" in text
    assert kw["audience"] == "system" and kw["importance"] == "alert"
    assert len(prints) == 7  # dismissed today, back tomorrow
    (data / "bad.db").unlink()
    svc.run_sync()
    assert f.inbox_items() == [] and not await f.alert_if_due()


async def test_no_backup_for_days_is_a_problem_even_without_an_error(env, monkeypatch):
    monkeypatch.delenv("JARVIS_HOME", raising=False)
    svc, clock, _d = env
    f = feature_for(svc)
    assert svc.problem() is None  # new instance, first night still to come
    svc.run_sync()
    clock.now += timedelta(hours=54)
    assert await f.alert_if_due() and len(f.inbox_items()) == 1


def test_admin_sees_the_failing_backup_of_another_instance_users_do_not(env, tmp_path, monkeypatch):
    svc, _c, _d = env
    root = tmp_path / "instances"
    for name in ("boss", "alice", "alice.pre-migrate-1"):
        (root / name / "data").mkdir(parents=True)
        (root / name / "data" / "backup_state.json").write_text(
            json.dumps({"failing": True, "error": "OSError: x", "failing_since": "2026-03-01T03:00:00"})
        )
    monkeypatch.setenv("JARVIS_HOME", str(root / "boss"))
    (item,) = feature_for(svc).inbox_items()
    assert item["id"] == "backup:problem:alice" and "alice" in item["title"]
    assert feature_for(svc, role="user").inbox_items() == []


def test_a_failed_restore_test_is_repeated_until_it_passes(env, monkeypatch):
    svc, clock, _d = env
    bad = {"at": clock().isoformat(), "ok": False, "detail": "x.db: bad"}
    with monkeypatch.context() as m:
        m.setattr(svc, "restore_test", lambda folder=None: bad)
        svc.run_sync()
        clock.now += timedelta(days=1)
        svc.run_sync()
        assert svc.problem() is not None
    clock.now += timedelta(days=1)
    svc.run_sync()
    assert svc.problem() is None and svc.morning_info() == "Backup: working again"
