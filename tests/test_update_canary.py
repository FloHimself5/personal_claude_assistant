"""Update canary: lock diff, green/red cards, Apply merges only clean, Skip cleans up, admin-only."""

from __future__ import annotations

import subprocess
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from personal_claude_assistant.config import UpdateCanaryConfig
from personal_claude_assistant.core.interfaces import is_admin_only
from personal_claude_assistant.debugger import git as g
from personal_claude_assistant.update_canary import gitops, lockdiff
from personal_claude_assistant.update_canary.feature import UpdateCanaryFeature
from personal_claude_assistant.update_canary.service import UpdateCanary

LOCK_OLD = '[[package]]\nname = "a"\nversion = "1.2.3"\n\n[[package]]\nname = "b"\nversion = "2.0.0"\n'
LOCK_NEW = '[[package]]\nname = "a"\nversion = "1.2.4"\n\n[[package]]\nname = "b"\nversion = "2.1.0"\n'
LOCAL = datetime(2026, 12, 13, 6, 0).astimezone().tzinfo  # a Sunday


def sh(cwd: Path, *a: str) -> str:
    return subprocess.run(a, cwd=cwd, check=True, capture_output=True, text=True).stdout


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    r = tmp_path / "repo"
    r.mkdir()
    sh(r, "git", "init", "-q", "-b", "main")
    sh(r, "git", "config", "user.email", "t@example.invalid")
    sh(r, "git", "config", "user.name", "t")
    (r / "uv.lock").write_text(LOCK_OLD)
    (r / "x.txt").write_text("x\n")
    sh(r, "git", "add", "-A")
    sh(r, "git", "commit", "-qm", "init")
    return r


class FakeLock:
    def __init__(self, free: bool = True) -> None:
        self.free = free

    def acquire(self) -> bool:
        return self.free

    def release(self) -> None:
        pass


class Exec:
    """Fake subprocess: `uv lock` rewrites uv.lock; tests fail when `fail` is set."""

    def __init__(self, fail: str = "", lock_text: str = LOCK_NEW) -> None:
        self.fail, self.lock_text, self.calls = fail, lock_text, []

    def __call__(self, args, cwd, timeout):
        self.calls.append((list(args), cwd))
        if args[:2] == ["uv", "lock"]:
            (cwd / "uv.lock").write_text(self.lock_text)
        if self.fail and self.fail in args:
            return g.Run(1, "FAILED tests/test_x.py::test_one - boom\nFAILED tests/test_y.py::test_two\n", "")
        return g.Run(0, "ok", "")


def make(repo: Path, tmp_path: Path, execf: Exec, now: datetime | None = None, **kw):
    posts: list = []

    async def post(text, actions, card):
        posts.append((text, actions, card))

    cfg = UpdateCanaryConfig(
        enabled=True, worktrees_dir=tmp_path / "wts", security_hours=kw.pop("security_hours", 0)
    )
    when = now or datetime(2026, 12, 13, 6, 5, tzinfo=LOCAL)
    svc = UpdateCanary(
        cfg, repo, tmp_path / "data", post, lock=FakeLock(), execf=execf, now_fn=lambda: when, **kw
    )
    return svc, posts


async def test_chat_lines_hide_the_home_folder(repo, tmp_path):
    svc, posts = make(repo, tmp_path, Exec())
    home = str(Path.home())
    said = await svc._reply(f"Not applied: fatal: cannot lock {home}/proj/.git/index (pat@mail.example)")
    assert said == "Not applied: fatal: cannot lock ~/proj/.git/index (<email>)"
    assert posts[-1][0] == said and posts[-1][2].title == said


def test_lockdiff_headline_and_failed():
    cs = lockdiff.changes(LOCK_OLD, LOCK_NEW)
    assert [c.line() for c in cs] == ["a 1.2.3 -> 1.2.4", "b 2.0.0 -> 2.1.0"]
    assert lockdiff.headline(cs, True) == "Updates: 2 packages (1 minor, 1 patch) · tests green"
    assert lockdiff.classify("1.0", "2.0") == "major"
    assert lockdiff.failed_tests("FAILED a::b - x\nFAILED a::b\nFAILED c::d") == ["a::b", "c::d"]


async def test_green_card_and_apply(repo, tmp_path):
    ex = Exec()
    svc, posts = make(repo, tmp_path, ex)
    assert await svc.check() == "green"
    _text, actions, card = posts[-1]
    assert card.title == "Updates: 2 packages (1 minor, 1 patch) · tests green"
    assert [b.label for b in card.buttons] == ["Apply", "Skip", "Show details"]
    assert any("a 1.2.3 -> 1.2.4" in ln for s in card.sections for ln in s.lines)
    assert svc.last["result"] == "green"
    assert all(c[1] != repo for c in ex.calls)  # never the live checkout
    branch = gitops.branch_for("2026-12-13")
    msg = await svc.apply(branch)
    assert "restart is needed" in msg
    assert (repo / "uv.lock").read_text() == LOCK_NEW
    assert gitops.branches(repo) == []
    assert not (tmp_path / "wts" / "2026-12-13").exists()


async def test_apply_after_nonconflicting_main_move_merges(repo, tmp_path):
    svc, _ = make(repo, tmp_path, Exec())
    await svc.check()
    (repo / "x.txt").write_text("moved\n")
    sh(repo, "git", "commit", "-qam", "move")
    msg = await svc.apply(gitops.branch_for("2026-12-13"))
    assert "merge commit" in msg and (repo / "uv.lock").read_text() == LOCK_NEW


async def test_apply_refuses_conflict(repo, tmp_path):
    svc, _ = make(repo, tmp_path, Exec())
    await svc.check()
    (repo / "uv.lock").write_text(LOCK_OLD.replace("1.2.3", "1.2.9"))
    sh(repo, "git", "commit", "-qam", "lock moved")
    msg = await svc.apply(gitops.branch_for("2026-12-13"))
    assert msg.startswith("Not applied")
    assert "1.2.9" in (repo / "uv.lock").read_text() and not g.is_dirty(repo)
    assert gitops.branches(repo)  # kept


async def test_red_run_card_only_skip_and_details(repo, tmp_path):
    svc, posts = make(repo, tmp_path, Exec(fail="pytest"))
    assert await svc.check() == "red"
    card = posts[-1][2]
    assert [b.label for b in card.buttons] == ["Skip", "Show details"]
    assert "tests FAILING" in card.title
    assert "tests/test_x.py::test_one" in " ".join(ln for s in card.sections for ln in s.lines)
    assert sh(repo, "git", "log", "--oneline", gitops.branch_for("2026-12-13")).count("\n") == 1  # no commit
    assert (await svc.apply(gitops.branch_for("2026-12-13"))).startswith("Nothing to apply")
    assert "a 1.2.3 -> 1.2.4" in (await svc.details("x"))


async def test_tool_output_is_masked_before_it_reaches_the_chat(repo, tmp_path):
    home = "/Users/" + "erika"

    class Leaky(Exec):
        def __call__(self, args, cwd, timeout):
            r = super().__call__(args, cwd, timeout)
            if "pytest" in args:
                failed = f"FAILED tests/test_x.py::test_one - {home}/x.py password=hunter22"
                out = f"rootdir: {home}/repo\n{failed}\n"
                return g.Run(1, out, f"warning in {home}/.cache/uv")
            return r

    svc, posts = make(repo, tmp_path, Leaky())
    assert await svc.check() == "red"
    details = await svc.details("x")
    shown = details + " ".join(
        str(p[0]) + " ".join(ln for s in p[2].sections for ln in s.lines) for p in posts
    )
    assert "erika" not in shown and "hunter22" not in shown
    assert "rootdir: ~/repo" in details and "tests/test_x.py::test_one" in shown


async def test_skip_cleans_up(repo, tmp_path):
    svc, _ = make(repo, tmp_path, Exec())
    await svc.check()
    await svc.skip(gitops.branch_for("2026-12-13"))
    assert gitops.branches(repo) == [] and not (tmp_path / "wts" / "2026-12-13").exists()
    assert (repo / "uv.lock").read_text() == LOCK_OLD


async def test_nothing_to_update_posts_no_card(repo, tmp_path):
    svc, posts = make(repo, tmp_path, Exec(lock_text=LOCK_OLD))
    assert await svc.check() == "none"
    assert posts == [] and svc.last["result"] == "none" and gitops.branches(repo) == []


async def test_runtime_cap_fails_run(repo, tmp_path):
    svc, posts = make(repo, tmp_path, Exec())
    svc.cfg.max_minutes = 5

    def capped(args, cwd, timeout):
        return g.Run(124, "", "runtime cap reached")

    svc.execf = capped
    assert await svc.check() == "error"


def test_schedule_and_busy(repo, tmp_path):
    svc, _ = make(repo, tmp_path, Exec())
    assert svc.due(datetime(2026, 12, 13, 6, 5, tzinfo=LOCAL))
    assert not svc.due(datetime(2026, 12, 13, 5, 0, tzinfo=LOCAL))
    assert not svc.due(datetime(2026, 12, 12, 6, 5, tzinfo=LOCAL))  # Saturday


async def test_tick_waits_for_night_shift_and_runs_once(repo, tmp_path):
    busy = {"v": True}
    svc, posts = make(repo, tmp_path, Exec(), busy=lambda: busy["v"])
    await svc.tick()
    assert svc._task is None
    busy["v"] = False
    await svc.tick()
    await svc._task
    assert len(posts) == 1
    await svc.tick()
    assert len(posts) == 1  # same day: not again


def test_stale_branches(repo):
    sh(repo, "git", "branch", "deps/2026-11-01")
    sh(repo, "git", "branch", "deps/2026-12-12")
    old = gitops.stale_branches(repo, datetime(2026, 12, 13).date(), 7)
    assert old == ["deps/2026-11-01"]


async def test_feature_admin_only_and_report_tier(tmp_path):
    sent = []

    class Notify:
        async def send(self, text, actions, **kw):
            sent.append(kw)

    def ctx(role):
        return SimpleNamespace(
            settings=SimpleNamespace(instance=SimpleNamespace(role=role, managed=False), base_dir=tmp_path),
            notify=Notify(), data_dir=tmp_path, get=lambda n: None,
        )  # fmt: skip

    cfg = UpdateCanaryConfig(enabled=True)
    assert UpdateCanaryFeature().build(ctx("user"), cfg) is None
    f = UpdateCanaryFeature()
    svc = f.build(ctx("admin"), cfg)
    assert is_admin_only(f.commands()["updates"])
    await svc.post("t", None, SimpleNamespace())
    assert sent[0]["audience"] == "system" and sent[0]["notice"].kind == "report"
