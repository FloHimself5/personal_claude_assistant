"""Security check: each scan, no value in output, ignore, dedup, fix flag, schedule, wiring."""

from __future__ import annotations

import os
import subprocess
from datetime import datetime
from pathlib import Path

from personal_claude_assistant.config import SecurityCheckConfig
from personal_claude_assistant.core.features_registry import BUILTIN
from personal_claude_assistant.security import report
from personal_claude_assistant.security.feature import SecurityCheck
from personal_claude_assistant.security.scan import Scanner

GH = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4"  # built at runtime: no literal token in the repo
PW = "hunter2hunter2"


def scanner(tmp: Path, **kw) -> Scanner:
    data = tmp / "data"
    data.mkdir(exist_ok=True)
    ws = tmp / "ws"
    ws.mkdir(exist_ok=True)
    kw.setdefault("roots", [data, ws])
    roots = kw.pop("roots")
    return Scanner(roots, data_dir=data, executable_roots=[ws], **kw)


def kinds(res) -> set[str]:
    return {f.kind for f in res.findings}


def test_secrets_reported_without_value(tmp_path: Path):
    (tmp_path / "ws").mkdir()
    f = tmp_path / "ws" / "notes.txt"
    f.write_text(
        f"ok\ntoken = {GH}\npassword={PW}\n-----BEGIN RSA PRIVATE KEY-----\nurl=https://u:{PW}@host/x\n"
    )
    res = scanner(tmp_path).run()
    lines = {x.line for x in res.findings}
    assert {2, 3, 4, 5} <= lines
    blob = report.text(res.findings, res.files, []) + repr(report.card(res.findings, res.files, []))
    assert GH not in blob and PW not in blob
    assert all(x.severity == "high" for x in res.findings if x.kind.startswith("secret"))


def test_binary_big_and_old_files_skipped(tmp_path: Path):
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "b.bin").write_bytes(b"\0\0" + GH.encode())
    (ws / "big.txt").write_text(f"token={GH}\n" + "x" * 3000)
    old = ws / "old.txt"
    old.write_text(f"token={GH}")
    os.utime(old, (1, 1))
    res = scanner(tmp_path, max_bytes=2000).run()
    assert not res.findings


def test_secret_file_permissions_and_fix_flag(tmp_path: Path):
    data = tmp_path / "data"
    data.mkdir()
    env, db = tmp_path / "data" / ".env", data / "state.db"
    for p in (env, db):
        p.write_text(f"TOKEN={GH}")
        p.chmod(0o644)
    res = scanner(tmp_path).run()
    assert {Path(f.path).name for f in res.findings} == {".env", "state.db"}  # content of .env not flagged
    assert kinds(res) == {"secret file readable by group/others"}
    assert env.stat().st_mode & 0o077
    res = scanner(tmp_path, fix_permissions=True).run()
    assert not res.findings and len(res.fixed) == 2
    assert env.stat().st_mode & 0o777 == 0o600


def test_sqlite_side_files_in_the_data_folder_count_like_the_database(tmp_path: Path):
    data, ws = tmp_path / "data", tmp_path / "ws"
    data.mkdir()
    ws.mkdir()
    names = ("state.db-wal", "state.db-shm", "state.db-journal")
    for p in (*(data / n for n in names), ws / "notes.db-wal", data / "state.db-wal.md"):
        p.write_bytes(b"x")
        p.chmod(0o644)
    res = scanner(tmp_path).run()
    assert {Path(f.path).name for f in res.findings} == set(names)
    assert kinds(res) == {"secret file readable by group/others"}
    res = scanner(tmp_path, fix_permissions=True).run()
    assert not res.findings and len(res.fixed) == 3
    assert (data / "state.db-wal").stat().st_mode & 0o777 == 0o600


def test_bare_token_files_and_oauth_client_file_count_as_secret_files(tmp_path: Path):
    data = tmp_path / "data"
    data.mkdir()
    names = ("dashboard_token", "lidl_token", "client_secret.json")
    for n in (*names, "notes.json", "token_usage.txt"):
        (data / n).write_text("x")
        (data / n).chmod(0o644)
    res = scanner(tmp_path).run()
    assert {Path(f.path).name for f in res.findings} == set(names)
    assert kinds(res) == {"secret file readable by group/others"}
    res = scanner(tmp_path, fix_permissions=True).run()
    assert not res.findings and len(res.fixed) == 3


def test_world_writable_and_executable(tmp_path: Path):
    ws = tmp_path / "ws"
    ws.mkdir()
    a, d = ws / "a.txt", ws / "sub"
    a.write_text("x")
    a.chmod(0o666)
    d.mkdir()
    d.chmod(0o777)
    s = ws / "run.sh"
    s.write_text("#!/bin/sh")
    s.chmod(0o755)
    res = scanner(tmp_path).run()
    sev = {Path(f.path).name: f.severity for f in res.findings}
    assert sev == {"a.txt": "medium", "sub": "medium", "run.sh": "low"}


def test_symlink_outside_roots(tmp_path: Path):
    ws = tmp_path / "ws"
    ws.mkdir()
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    (ws / "bad").symlink_to(outside)
    (ws / "good").symlink_to(ws / "x")
    res = scanner(tmp_path).run()
    assert [(Path(f.path).name, f.severity) for f in res.findings] == [("bad", "medium")]


def _git(repo: Path, *a: str) -> None:
    subprocess.run(["git", "-C", str(repo), *a], check=True, capture_output=True)


def test_repo_leaks(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    (repo / ".gitignore").write_text("secret.txt\n")
    (repo / "tracked.txt").write_text("hello zorblax\n")
    _git(repo, "add", ".")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x")
    (repo / "untracked.txt").write_text(f"api_key={GH}\nzorblax here\n")
    (repo / "secret.txt").write_text(f"api_key={GH}\n")  # ignored: fine
    s = Scanner([], data_dir=tmp_path, repo=repo, extra_patterns=["zorb[l]ax"])
    res = s.run()
    found = {(Path(f.path).name, f.line, f.kind) for f in res.findings}
    assert ("tracked.txt", 1, "repo leak: private pattern") in found
    assert any(n == "untracked.txt" and k.startswith("secret") for n, _, k in found)
    assert ("untracked.txt", 2, "repo leak: private pattern") in found
    assert not any(n == "secret.txt" for n, _, _ in found)
    assert "zorblax" not in report.text(res.findings, 1, [])


def test_ignore_globs(tmp_path: Path):
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "fixture.txt").write_text(f"token={GH}")
    (ws / "other.txt").write_text(f"token={GH}")
    res = scanner(tmp_path, ignore=["fixture.*"]).run()
    assert {Path(f.path).name for f in res.findings} == {"other.txt"}


def test_dedup_and_morning_info(tmp_path: Path):
    ws = tmp_path / "ws"
    ws.mkdir()
    f = ws / "n.txt"
    f.write_text(f"token={GH}")
    now = datetime(2026, 12, 10, 5, 0).astimezone()
    svc = SecurityCheck(
        SecurityCheckConfig(),
        lambda: scanner(tmp_path),
        tmp_path / "data" / "sec.json",
        None,
        clock=lambda: now,
    )
    _, new = svc.check()
    assert len(new) == 1 and svc.morning_info() is None
    _, new = svc.check()
    assert new == []  # same path, kind, hash: once
    assert svc.morning_info() == "Security check: clean (2 files)"
    f.write_text(f"token={GH}\n# changed")
    _, new = svc.check()
    assert len(new) == 1


async def test_run_once_posts_only_on_findings(tmp_path: Path):
    ws = tmp_path / "ws"
    ws.mkdir()
    posts = []

    async def post(text, actions, card):
        posts.append((text, card))

    svc = SecurityCheck(SecurityCheckConfig(), lambda: scanner(tmp_path), tmp_path / "s.json", post)
    assert await svc.run_once() == "clean" and not posts
    (ws / "n.txt").write_text(f"token={GH}")
    assert await svc.run_once() == "posted"
    assert posts and posts[0][1].sections[0].heading.startswith("High") and GH not in posts[0][0]
    assert await svc.run_once() == "clean" and len(posts) == 1


def test_schedule_and_registration(tmp_path: Path):
    cfg = SecurityCheckConfig()
    assert cfg.time == "04:30" and cfg.fix_permissions is False and cfg.window_hours == 24
    mk = lambda h, m: SecurityCheck(  # noqa: E731
        cfg, lambda: scanner(tmp_path), tmp_path / "s.json", None,
        clock=lambda: datetime(2026, 12, 10, h, m).astimezone(),
    )  # fmt: skip
    assert mk(4, 0).seconds_until() == 1800
    assert mk(5, 30).seconds_until() == 23 * 3600
    assert "security.feature:SecurityFeature" in BUILTIN


def test_mode_checks_are_skipped_on_windows(tmp_path: Path):
    """Windows has no mode bits (Python reports 0o666 for every file): no permission findings, no "fixes";
    the content scan still runs."""
    data, ws = tmp_path / "data", tmp_path / "ws"
    data.mkdir()
    ws.mkdir()
    env, note, sub = data / ".env", ws / "notes.txt", ws / "sub"
    env.write_text("x")
    env.chmod(0o666)
    note.write_text(f"token = {GH}\n")
    note.chmod(0o777)
    sub.mkdir()
    sub.chmod(0o777)
    res = scanner(tmp_path, fix_permissions=True, platform="win32").run()
    assert not res.fixed and env.stat().st_mode & 0o777 == 0o666
    assert [(Path(f.path).name, f.kind.split(":")[0]) for f in res.findings] == [
        ("notes.txt", "secret in file")
    ]
