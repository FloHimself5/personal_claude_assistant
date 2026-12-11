"""Autonomy kinds for ops: disk tidy (A36, tell + 24 h trash), security updates out of schedule (A35, ask)."""

from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path

import pytest
from fakes import Clock, FakeNotify
from test_update_canary import LOCK_NEW, LOCK_OLD, Exec, make, repo, sh  # noqa: F401  (repo is a fixture)

from personal_claude_assistant.backup import tidy as td
from personal_claude_assistant.backup.watch import DiskWatch
from personal_claude_assistant.core import actions as act
from personal_claude_assistant.core import autonomy as au
from personal_claude_assistant.core.autonomy import ActionKind, Policy, register_kind
from personal_claude_assistant.core.autonomy_service import Autonomy, set_autonomy
from personal_claude_assistant.core.donelog import DoneLog
from personal_claude_assistant.update_canary import advisory, gitops
from personal_claude_assistant.update_canary.service import KIND as SEC_KIND

DAY = 86400


@pytest.fixture
def auto():
    clock = Clock()
    act.set_registry(act.ActionRegistry(clock=clock))
    notify = FakeNotify()
    svc = Autonomy(Policy(), DoneLog(clock=clock), notify)
    svc.notify_, svc.clock = notify, clock
    set_autonomy(svc)
    yield svc
    set_autonomy(None)
    act.set_registry(None)
    au.unregister_kind(td.KIND)
    au.unregister_kind(SEC_KIND)


def age(p: Path, days: float, now: float) -> None:
    t = now - days * DAY
    os.utime(p, (t, t))


# ---- A36 disk tidy ------------------------------------------------------------------------------


def tidy_env(tmp_path: Path):
    now = 1_800_000_000.0
    data = tmp_path / "data"
    logs, cache = tmp_path / "logs", data / "tts" / "cache"
    for d in (logs, cache):
        d.mkdir(parents=True)
    old_log, new_log = logs / "app.log.1", logs / "app.log.2"
    old_log.write_bytes(b"x" * 5000)
    new_log.write_bytes(b"y" * 100)
    old_mp3, new_mp3 = cache / "a.ogg", cache / "b.ogg"
    old_mp3.write_bytes(b"z" * 3000)
    new_mp3.write_bytes(b"z")
    part = data / "downloads" / "movie.mkv.part"
    part.parent.mkdir()
    part.write_bytes(b"p" * 2000)
    user = data / "downloads" / "keep.pdf"
    user.write_bytes(b"u" * 9000)
    db = data / "state.db"
    db.write_bytes(b"d" * 500)
    for p in (new_log, new_mp3):
        age(p, 0, now)
    for p in (old_log, old_mp3, part, user, db):
        age(p, 30, now)  # old, but only some are safe
    bk = tmp_path / "bk" / "2026-01-01"
    bk.mkdir(parents=True)
    (bk / "f").write_bytes(b"b" * 1000)
    t = td.DiskTidy(
        data,
        log_files=lambda: sorted(logs.iterdir()),
        tts_cache=cache,
        cache_days=14,
        log_days=14,
        old_backups=lambda: [bk],
        clock=lambda: now,
    )
    return (
        t,
        {
            "old_log": old_log,
            "new_log": new_log,
            "old_mp3": old_mp3,
            "part": part,
            "user": user,
            "db": db,
            "bk": bk,
            "new_mp3": new_mp3,
        },
        now,
    )


def test_candidates_only_clearly_safe(tmp_path):
    t, f, _ = tidy_env(tmp_path)
    got = {Path(c["path"]).name: c["why"] for c in t.candidates()}
    assert got == {
        "app.log.1": "rotated log",
        "a.ogg": "voice cache",
        "movie.mkv.part": "partial download",
        "2026-01-01": "old backup",
    }
    assert f["user"].exists() and f["db"].exists()  # user data and databases are never offered


async def test_tidy_tell_line_undo_and_purge(tmp_path, auto):
    t, f, now = tidy_env(tmp_path)
    register_kind(
        ActionKind(td.KIND, reversible=True, max_level="tell", default_level="tell", title="Tidy"),
        do=t.do,
        undo=t.undo,
    )
    payload, title = t.plan()
    assert "freed 10.7 KB" in title  # 5000 + 3000 + 2000 + 1000 bytes
    out = await auto.propose(td.KIND, payload, title=title)
    assert out.state == "done"
    assert not f["old_log"].exists() and not f["part"].exists() and not f["bk"].exists()
    assert f["user"].exists() and f["new_log"].exists() and f["new_mp3"].exists()
    text, actions, _ = auto.notify_.sent[-1]
    assert text == title and "Undo" in actions  # the tell line carries the freed space and an Undo
    # undo restores everything from the trash
    assert await auto.undo(out.id) == "undone"
    assert f["old_log"].read_bytes() == b"x" * 5000 and (f["bk"] / "f").exists() and f["part"].exists()
    assert not list((t.trash).iterdir())


def test_trash_purged_after_24h_only(tmp_path):
    t, f, now = tidy_env(tmp_path)
    payload, _ = t.plan()
    t.do(payload)
    assert not f["old_log"].exists()
    assert t.purge() == 0  # still inside the 24 h undo window
    t.clock = lambda: now + td.TRASH_TTL + 1
    assert t.purge() == 1
    assert not list(t.trash.iterdir())


def test_do_ignores_paths_the_scan_would_not_offer(tmp_path):
    t, f, _ = tidy_env(tmp_path)
    res = t.do({"items": [{"path": str(f["user"])}, {"path": str(f["db"])}, {"path": "/etc/hosts"}]})
    assert res["moved"] == 0 and f["user"].exists() and f["db"].exists()


async def test_disk_watch_low_space_triggers_hook(tmp_path):
    said, hooked = [], []

    async def say(text, kind):
        said.append(text)

    async def hook():
        hooked.append(1)

    w = DiskWatch(tmp_path, 5, say, usage=lambda p: 1024**3, on_low=hook)
    assert await w.check() and said and hooked == [1]
    assert not await w.check() and hooked == [1]  # alert is rate limited, so is the tidy


def test_expired_backups_follow_retention(tmp_path):
    from personal_claude_assistant.backup.service import BackupService
    from personal_claude_assistant.config import BackupConfig

    cfg = BackupConfig(keep_daily=2, keep_weekly=0)
    dest = tmp_path / "bk"
    for d in ("2026-01-01", "2026-01-02", "2026-01-03"):
        (dest / d).mkdir(parents=True)
    svc = BackupService(cfg, [], dest, tmp_path / "s.json", tmp_path)
    assert [d.isoformat() for d in svc.expired_days()] == ["2026-01-01"]
    assert (dest / "2026-01-01").exists()  # computing does not delete


# ---- A35 security update out of schedule ---------------------------------------------------------

OSV_VULN = {
    "id": "GHSA-test-1",
    "database_specific": {"severity": "HIGH"},
    "affected": [
        {
            "package": {"name": "a"},
            "ranges": [{"type": "ECOSYSTEM", "events": [{"introduced": "0"}, {"fixed": "1.2.4"}]}],
        }
    ],
}
LOCK_PKG = (
    '[[package]]\nname = "a"\nversion = "1.2.3"\nsource = { registry = "https://pypi.org/simple" }\n\n'
    '[[package]]\nname = "b"\nversion = "2.0.0"\nsource = { registry = "https://pypi.org/simple" }\n\n'
    '[[package]]\nname = "me"\nversion = "0.1"\nsource = { editable = "." }\n'
)


class Osv:
    def __init__(self, vulns):
        self.vulns, self.bodies = vulns, []

    async def __call__(self, body):
        self.bodies.append(body)
        return {"results": [{"vulns": self.vulns.get(q["package"]["name"], [])} for q in body["queries"]]}


async def test_advisory_finds_only_fixable_with_severity():
    nofix = {
        "id": "X",
        "affected": [{"package": {"name": "b"}, "ranges": [{"events": [{"introduced": "0"}]}]}],
    }
    osv = Osv({"a": [OSV_VULN], "b": [nofix]})
    found = await advisory.find(LOCK_PKG, osv)
    assert [(v.package, v.severity, v.fixed) for v in found] == [("a", "high", "1.2.4")]
    names = [q["package"]["name"] for q in osv.bodies[0]["queries"]]
    assert names == ["a", "b"]  # only registry packages; nothing but names + versions is sent


def _security_svc(repo, tmp_path, osv, ex=None):  # noqa: F811
    svc, posts = make(repo, tmp_path, ex or Exec(), osv=osv, security_hours=24)
    (repo / "uv.lock").write_text(
        LOCK_OLD.replace(
            'name = "a"\nversion = "1.2.3"', 'name = "a"\nversion = "1.2.3"\nsource = { registry = "x" }'
        )
    )
    sh(repo, "git", "commit", "-qam", "lock with sources")
    return svc, posts


async def test_security_runs_canary_now_and_asks(repo, tmp_path, auto):  # noqa: F811
    svc, posts = _security_svc(repo, tmp_path, Osv({"a": [OSV_VULN]}))

    async def apply_update(p):
        await svc.apply(str(p["branch"]))

    register_kind(
        ActionKind(SEC_KIND, reversible=False, max_level="ask", default_level="ask", title="Apply"),
        do=apply_update,
    )
    assert svc.advisory_due(datetime(2026, 12, 13, 6, 5).astimezone())
    assert await svc.advisory_check() == "green"
    assert posts == []  # the canary's own card is replaced by the single ask card
    text, actions, _ = auto.notify_.sent[-1]
    assert "a (high)" in text and "tests green" in text and set(actions) == {"Do it", "Skip"}
    assert gitops.branches(repo)  # tested in a worktree branch, nothing applied yet
    assert (repo / "uv.lock").read_text() != LOCK_NEW
    # a second look at the same advisory does nothing
    assert await svc.advisory_check() == "none"
    row = auto.log.recent(1)[0]
    assert await auto.approve(row["id"]) == "done"  # Do it = the canary's Apply
    assert (repo / "uv.lock").read_text() == LOCK_NEW


async def test_security_skip_keeps_and_red_falls_back_to_card(repo, tmp_path, auto):  # noqa: F811
    svc, posts = _security_svc(repo, tmp_path, Osv({"a": [OSV_VULN]}))
    register_kind(
        ActionKind(SEC_KIND, reversible=False, max_level="ask", default_level="ask", title="Apply"),
        do=lambda p: svc.apply(str(p["branch"])),
    )
    await svc.advisory_check()
    row = auto.log.recent(1)[0]
    assert await auto.deny(row["id"]) == "denied"
    assert gitops.branches(repo)  # skip keeps the tested branch


async def test_security_red_run_falls_back_to_the_normal_card(repo, tmp_path, auto):  # noqa: F811
    svc, posts = _security_svc(repo, tmp_path, Osv({"a": [OSV_VULN]}), Exec(fail="pytest"))
    register_kind(
        ActionKind(SEC_KIND, reversible=False, max_level="ask", default_level="ask", title="Apply"),
        do=lambda p: svc.apply(str(p["branch"])),
    )
    assert await svc.advisory_check() == "red"
    assert auto.notify_.sent == [] and posts  # no ask for a failing update


async def test_security_without_autonomy_posts_normal_card(repo, tmp_path):  # noqa: F811
    svc, posts = _security_svc(repo, tmp_path, Osv({"a": [OSV_VULN]}))
    assert await svc.advisory_check() == "green"
    assert [b.label for b in posts[-1][2].buttons][:2] == ["Apply", "Skip"]
