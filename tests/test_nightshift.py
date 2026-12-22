"""Night shift: triggers, permission args, limit parsing/wait/resume, morning stop, report card, merge."""

from __future__ import annotations

import asyncio
import json
import subprocess
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from fakes import DtClock as Clock

from personal_claude_assistant.config import NightShiftConfig
from personal_claude_assistant.core.interfaces import IncomingMessage
from personal_claude_assistant.nightshift import gitops
from personal_claude_assistant.nightshift.cli import CliResult, cli_args, parse_limit
from personal_claude_assistant.nightshift.service import NightShift

LOCAL = datetime(2026, 12, 10, 12, 0).astimezone().tzinfo


def at(day: int, hh: int, mm: int = 0) -> datetime:
    return datetime(2026, 12, day, hh, mm, tzinfo=LOCAL)


def sh(cwd: Path, *args: str) -> str:
    return subprocess.run(args, cwd=cwd, check=True, capture_output=True, text=True).stdout


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    r = tmp_path / "repo"
    r.mkdir()
    sh(r, "git", "init", "-q", "-b", "main")
    sh(r, "git", "config", "user.email", "t@example.invalid")
    sh(r, "git", "config", "user.name", "t")
    (r / "a.txt").write_text("a\n")
    sh(r, "git", "add", "-A")
    sh(r, "git", "commit", "-qm", "init")
    return r


class FakeRunner:
    """Scripted CLI: each entry is a CliResult or a callable(worktree) -> CliResult (may commit)."""

    def __init__(self, script: list, clock: Clock | None = None) -> None:
        self.script, self.calls, self.clock = list(script), [], clock

    async def run(self, args, cwd, prompt, stop, grace, timeout):
        self.calls.append({"args": args, "cwd": cwd, "prompt": prompt, "at": self.clock and self.clock.now})
        step = self.script.pop(0) if self.script else CliResult(0, json.dumps({"result": "ok"}))
        return step(cwd) if callable(step) else step


class FakeLock:
    def __init__(self, free: bool = True) -> None:
        self.free, self.held = free, False

    def acquire(self) -> bool:
        self.held = self.free
        return self.free

    def release(self) -> None:
        self.held = False


def commit_file(name: str, msg: str):
    def step(wt: Path) -> CliResult:
        (wt / name).write_text(name)
        (wt / "NIGHT_REPORT.md").write_text("## Open questions\n- keep foo?\n")
        sh(wt, "git", "add", name)
        sh(wt, "git", "commit", "-qm", msg)
        return CliResult(0, json.dumps({"result": "done"}))

    return step


def make(repo, tmp_path, runner, clock, **cfg) -> tuple[NightShift, list]:
    posts: list = []

    async def post(text, actions, card):
        posts.append((text, actions, card))

    c = NightShiftConfig(
        enabled=True,
        worktrees_dir=tmp_path / "wts",
        test_command=["true"],
        poll_seconds=60,
        **cfg,
    )
    ns = NightShift(
        c,
        repo,
        tmp_path / "data",
        tmp_path / "logs",
        post,
        runner=runner,
        lock=FakeLock(),
        now_fn=clock,
        sleep=clock.sleep,
        diff_url="https://dash.example",
    )
    return ns, posts


async def finish(ns: NightShift) -> None:
    assert ns._task is not None
    await asyncio.wait_for(ns._task, 10)


# -- args ---------------------------------------------------------------------------------------
def test_cli_args_permissions():
    a = cli_args("claude-fable-5-2", 40)
    assert a[:4] == ["-p", "--model", "claude-fable-5-2", "--output-format"]
    assert a[a.index("--max-turns") + 1] == "40"
    assert a[a.index("--permission-mode") + 1] == "acceptEdits"
    allowed = a[a.index("--allowedTools") + 1 : a.index("--disallowedTools")]
    denied = a[a.index("--disallowedTools") + 1 :]
    assert "Bash(git add:*)" in allowed and "Bash(uv run pytest:*)" in allowed
    assert not any("push" in t for t in allowed)
    for t in ("Bash(git push:*)", "Bash(rm:*)", "Bash(curl:*)", "WebFetch"):
        assert t in denied


# -- limit parsing ------------------------------------------------------------------------------
NOW = at(10, 23, 0)


def test_parse_limit_clock_time():
    r = CliResult(1, json.dumps({"is_error": True, "result": "5-hour limit reached. Resets at 3am"}))
    hit = parse_limit(r, NOW)
    assert hit and hit.reset == at(11, 3)


def test_parse_limit_pm_and_minutes_and_in():
    assert parse_limit(CliResult(1, "", "usage limit reached, resets 11:30 PM"), at(10, 20)).reset == at(
        10, 23, 30
    )
    assert parse_limit(CliResult(1, "Usage limit reached. It resets in 2 hours 10 minutes"), NOW).reset == (
        NOW + timedelta(hours=2, minutes=10)
    )


def test_parse_limit_epoch_and_json_field():
    ts = int(at(11, 2).timestamp())
    assert parse_limit(CliResult(1, f"Claude AI usage limit reached|{ts}"), NOW).reset == at(11, 2)
    j = json.dumps({"is_error": True, "result": "rate limit", "rate_limit": {"resets_at": ts}})
    assert parse_limit(CliResult(0, j), NOW).reset == at(11, 2)


def test_parse_limit_unknown_reset_and_no_limit():
    hit = parse_limit(CliResult(1, "", "You have hit your limit"), NOW)
    assert hit and hit.reset is None
    assert parse_limit(CliResult(0, json.dumps({"result": "talked about the usage limit"})), NOW) is None
    assert parse_limit(CliResult(1, "", "some crash"), NOW) is None


# -- start triggers -----------------------------------------------------------------------------
async def test_starts_at_quiet_hours_start_and_not_before(repo, tmp_path):
    clock = Clock(at(10, 21, 0))
    runner = FakeRunner([commit_file("x.py", "add x")], clock)
    ns, posts = make(repo, tmp_path, runner, clock, max_sessions=1)
    await ns.tick()
    assert not ns.running
    clock.now = at(10, 22, 30)
    await ns.tick()
    assert ns.running
    await finish(ns)
    assert runner.calls[0]["cwd"] == tmp_path / "wts" / "2026-12-10"
    assert "Focus this session" in runner.calls[0]["prompt"] and "Never push" in runner.calls[0]["prompt"]
    assert "--max-turns" in runner.calls[0]["args"]
    await ns.tick()  # done for tonight: no second start
    assert not ns.running


async def test_good_night_and_command_start_early_and_off_skips(repo, tmp_path):
    clock = Clock(at(10, 21, 0))
    ns, _ = make(repo, tmp_path, FakeRunner([]), clock, max_sessions=1)
    await ns.on_incoming(IncomingMessage("d", "c", "u", "Good night, Jarvis"))
    await ns.tick()
    assert ns.running
    await finish(ns)

    clock.now = at(11, 21, 0)
    assert "No night shift" in await ns.command(None, "off")
    await ns.on_incoming(IncomingMessage("d", "c", "u", "gute nacht"))
    clock.now = at(11, 22, 40)
    await ns.tick()
    assert not ns.running  # skipped tonight
    await ns.command(None, "")
    assert ns.running
    ns.request_stop()
    await finish(ns)


async def test_lock_held_elsewhere_does_not_run(repo, tmp_path):
    clock = Clock(at(10, 23, 0))
    runner = FakeRunner([])
    ns, _ = make(repo, tmp_path, runner, clock)
    ns.lock = FakeLock(free=False)
    await ns.tick()
    await finish(ns)
    assert runner.calls == [] and "lock" in ns.detail


async def test_no_start_inside_reserve(repo, tmp_path):
    clock = Clock(at(11, 6, 45))
    ns, _ = make(repo, tmp_path, FakeRunner([]), clock)
    await ns.tick()
    assert not ns.running


# -- limit wait + resume ------------------------------------------------------------------------
async def test_limit_wait_until_reset_plus_two_minutes_then_resume(repo, tmp_path):
    clock = Clock(at(10, 22, 30))
    limit = CliResult(1, json.dumps({"is_error": True, "result": "usage limit reached, resets at 1am"}))
    runner = FakeRunner([limit, commit_file("y.py", "add y")], clock)
    ns, posts = make(repo, tmp_path, runner, clock, max_sessions=1)
    await ns.tick()
    await finish(ns)
    assert len(runner.calls) == 2
    assert runner.calls[1]["at"] >= at(11, 1, 2)
    assert runner.calls[1]["at"] < at(11, 1, 5)
    assert any("1 commit" in p[0] for p in posts)


async def test_limit_without_reset_retries_every_30_minutes(repo, tmp_path):
    clock = Clock(at(10, 23, 0))
    limit = CliResult(1, "", "usage limit reached")
    runner = FakeRunner([limit, limit, commit_file("z.py", "add z")], clock)
    ns, _ = make(repo, tmp_path, runner, clock, max_sessions=1)
    await ns.tick()
    await finish(ns)
    assert runner.calls[2]["at"] - runner.calls[0]["at"] >= timedelta(minutes=60)


async def test_limit_reset_after_deadline_ends_the_night(repo, tmp_path):
    clock = Clock(at(11, 5, 0))
    runner = FakeRunner([CliResult(1, "", "usage limit reached, resets at 7am")], clock)
    ns, posts = make(repo, tmp_path, runner, clock)
    await ns.tick()
    await finish(ns)
    assert len(runner.calls) == 1
    assert "nothing to show" in posts[0][0]


async def test_reserve_morning_stops_new_sessions(repo, tmp_path):
    clock = Clock(at(11, 5, 50))
    runner = FakeRunner([commit_file("a1.py", "one")] * 1, clock)
    ns, _ = make(repo, tmp_path, runner, clock, reserve_morning_minutes=60)
    orig = runner.run

    async def run(*a, **k):
        r = await orig(*a, **k)
        clock.now = at(11, 6, 40)  # session ends 50 minutes before the end
        return r

    runner.run = run
    await ns.tick()
    await finish(ns)
    assert len(runner.calls) == 1


# -- stop on first morning message --------------------------------------------------------------
async def test_first_morning_message_stops_but_night_chat_does_not(repo, tmp_path):
    clock = Clock(at(10, 23, 0))
    seen = {}
    started = asyncio.Event()

    class Slow(FakeRunner):
        async def run(self, args, cwd, prompt, stop, grace, timeout):
            self.calls.append(1)
            started.set()
            await asyncio.wait_for(stop.wait(), 5)
            seen["stopped"] = True
            return CliResult(130, "", "", interrupted=True)

    ns, posts = make(repo, tmp_path, Slow([]), clock)
    await ns.tick()
    await asyncio.wait_for(started.wait(), 5)
    await ns.on_incoming(IncomingMessage("d", "c", "u", "hi at night"))  # 23:00: ignored
    assert not ns._stop_req.is_set()
    clock.now = at(11, 6, 10)
    await ns.on_incoming(IncomingMessage("d", "c", "u", "good morning"))
    await finish(ns)
    assert seen["stopped"] and ns.state == "idle"
    assert "nothing to show" in posts[-1][0]


async def test_yields_when_owner_needs_the_only_slot(repo, tmp_path):
    clock = Clock(at(10, 23, 0))
    started = asyncio.Event()

    class Slots:
        def __init__(self):
            self.free = 1

        def try_acquire(self):
            if not self.free:
                return None
            self.free -= 1
            return SimpleNamespace(release=lambda: setattr(self, "free", self.free + 1))

    class Waiting(FakeRunner):
        async def run(self, args, cwd, prompt, stop, grace, timeout):
            self.calls.append(1)
            if len(self.calls) == 1:
                started.set()
                await asyncio.wait_for(stop.wait(), 5)
                return CliResult(130, "", "", interrupted=True)
            ns.request_stop()
            return CliResult(0, "{}")

    ns, _ = make(repo, tmp_path, Waiting([]), clock)
    ns.slots = Slots()
    await ns.tick()
    await asyncio.wait_for(started.wait(), 5)
    await ns.on_incoming(IncomingMessage("d", "c", "u", "turn please"))
    await finish(ns)
    assert len(ns.runner.calls) == 2  # yielded, paused, then resumed


# -- report card, merge, discard ----------------------------------------------------------------
async def run_one_night(repo, tmp_path):
    clock = Clock(at(10, 23, 0))
    ns, posts = make(repo, tmp_path, FakeRunner([commit_file("n.py", "add n")], clock), clock, max_sessions=1)
    await ns.tick()
    await finish(ns)
    return ns, posts


async def test_report_card_contents(repo, tmp_path):
    ns, posts = await run_one_night(repo, tmp_path)
    text, actions, card = posts[0]
    assert card.title.endswith("night/2026-12-10") and card.chip == "tests green"
    assert any("add n" in line for s in card.sections for line in s.lines)
    assert any("keep foo?" in line for s in card.sections for line in s.lines)
    assert [b.label for b in card.buttons] == ["Show diff", "Merge", "Discard"]
    assert card.buttons[0].url == "https://dash.example/nightshift"
    assert set(actions) == {"merge", "discard"}
    assert "NIGHT_REPORT.md" not in sh(repo, "git", "ls-tree", "-r", "--name-only", "night/2026-12-10")


async def test_merge_fast_forward_no_push(repo, tmp_path):
    ns, posts = await run_one_night(repo, tmp_path)
    await posts[0][1]["merge"]()  # a durable button (core/actions.py): the answer is posted
    msg = posts[-1][0]
    assert "fast-forward" in msg
    assert (repo / "n.py").exists()
    assert gitops.branches(repo) == []
    assert not (tmp_path / "wts" / "2026-12-10").exists()


async def test_merge_refused_when_tests_fail_or_repo_dirty(repo, tmp_path):
    ns, posts = await run_one_night(repo, tmp_path)
    ns.cfg.test_command = ["false"]
    assert "tests fail" in await ns.merge()
    ns.cfg.test_command = ["true"]
    (repo / "a.txt").write_text("dirty")
    assert "uncommitted" in await ns.merge()
    assert gitops.branches(repo) == ["night/2026-12-10"]


async def test_chat_lines_hide_the_home_folder_and_addresses(repo, tmp_path):
    import sys
    from pathlib import Path

    ns, posts = await run_one_night(repo, tmp_path)
    home = str(Path.home())
    script = f"import sys; print(r'{home}/proj/t.py:3: failed for pat@mail.example'); sys.exit(1)"
    ns.cfg.test_command = [sys.executable, "-c", script]
    msg = await ns.merge()
    assert "tests fail" in msg and "~/proj/t.py:3: failed for <email>" in msg
    assert home not in msg and posts[-1][0] == msg and home not in posts[-1][2].title


async def test_merge_commit_when_main_moved(repo, tmp_path):
    ns, _ = await run_one_night(repo, tmp_path)
    (repo / "m.txt").write_text("m")
    sh(repo, "git", "add", "-A")
    sh(repo, "git", "commit", "-qm", "main moved")
    assert "merge commit" in await ns.merge()
    assert (repo / "n.py").exists() and (repo / "m.txt").exists()


async def test_discard_removes_branch_and_worktree(repo, tmp_path):
    ns, posts = await run_one_night(repo, tmp_path)
    await posts[0][1]["discard"]()
    assert "Discarded" in posts[-1][0]
    assert gitops.branches(repo) == [] and not (tmp_path / "wts" / "2026-12-10").exists()
    assert (repo / "n.py").exists() is False


async def test_prune_asks_for_old_unmerged_and_drops_merged(repo, tmp_path):
    for d in range(1, 10):
        sh(repo, "git", "branch", f"night/2026-12-{d:02d}")  # merged (== main)
    sh(repo, "git", "checkout", "-q", "-b", "night/2026-11-01")
    (repo / "u.txt").write_text("u")
    sh(repo, "git", "add", "-A")
    sh(repo, "git", "commit", "-qm", "unmerged")
    sh(repo, "git", "checkout", "-q", "main")
    clock = Clock(at(10, 23, 0))
    ns, posts = make(repo, tmp_path, FakeRunner([]), clock)
    await ns._prune()
    left = gitops.branches(repo)
    assert "night/2026-11-01" in left and len(left) == 8  # 7 newest merged + the asked one
    assert "night/2026-11-01" in posts[0][0]
    await posts[0][1]["prune"]()
    assert "night/2026-11-01" not in gitops.branches(repo)


async def test_status_and_commands(repo, tmp_path):
    clock = Clock(at(10, 12, 0))
    ns, _ = make(repo, tmp_path, FakeRunner([]), clock)
    assert "idle" in await ns.command(None, "status")
    assert "Usage" in await ns.command(None, "bogus")
    assert "not running" in await ns.command(None, "stop")


async def test_status_says_what_the_last_shift_did_and_starts_nothing(repo, tmp_path):
    ns, _posts = await run_one_night(repo, tmp_path)
    calls = len(ns.runner.calls)
    text = await ns.command(None, "status")
    assert "latest branch: night/2026-12-10" in text and "add n" in text
    assert not ns.running and len(ns.runner.calls) == calls


def test_open_questions_parser():
    r = "## Done\n- a\n## Open questions\n- one?\n* two?\n## Next\n- x\n"
    assert gitops.open_questions(r) == ["one?", "two?"]


# -- brief2: the result folds into the morning briefing ----------------------------------------------
async def test_morning_info_and_folded_card(repo, tmp_path):
    clock = Clock(at(10, 23, 0))
    ns, posts = make(repo, tmp_path, FakeRunner([commit_file("n.py", "add n")], clock), clock, max_sessions=1)
    ns.fold_card = lambda: True
    await ns.tick()
    await finish(ns)
    assert posts == []  # no own morning card: it lives in "While you slept"
    clock.now = at(11, 8, 0)
    info = ns.morning_info()
    assert info["commits"] == 1 and info["tests_ok"] is True and info["branch"] == "night/2026-12-10"
    assert any("keep foo?" in q for q in info["questions"])
    clock.now = at(13, 8, 0)
    assert ns.morning_info() is None  # only last night's


async def test_failing_tests_keep_their_own_card_even_when_folding(repo, tmp_path):
    clock = Clock(at(10, 23, 0))
    ns, posts = make(repo, tmp_path, FakeRunner([commit_file("n.py", "add n")], clock), clock, max_sessions=1)
    ns.cfg.test_command = ["false"]
    ns.fold_card = lambda: True
    await ns.tick()
    await finish(ns)
    assert len(posts) == 1 and posts[0][2].chip == "tests FAILING"
    assert ns.morning_info()["tests_ok"] is False


# -- resume after restart / max turns -------------------------------------------------------------
async def test_shutdown_keeps_the_night_open_and_restart_resumes_it(repo, tmp_path):
    clock = Clock(at(10, 23, 0))
    holder: dict = {}

    def shutdown_during_session(cwd):
        holder["ns"]._shutdown = True
        holder["ns"].request_stop()
        return commit_file("a.py", "add a")(cwd)

    runner = FakeRunner([shutdown_during_session], clock)
    ns, posts = make(repo, tmp_path, runner, clock, max_sessions=2)
    holder["ns"] = ns
    await ns.tick()
    await finish(ns)
    assert "done" not in ns._saved and not posts
    assert ns._resume_state("2026-12-10")["sessions"] == 1

    clock.now = at(11, 3, 0)  # service is back, still inside the night
    runner2 = FakeRunner([commit_file("b.py", "add b")], clock)
    ns2, _ = make(repo, tmp_path, runner2, clock, max_sessions=2)
    await ns2.tick()
    assert ns2.running
    await finish(ns2)
    assert len(runner2.calls) == 1 and "Session 2." in runner2.calls[0]["prompt"]
    assert ns2._saved.get("done") == "2026-12-10"
    assert "resume" not in ns2._saved


async def test_restart_waits_for_pending_limit_reset(repo, tmp_path):
    clock = Clock(at(11, 3, 0))
    ns0, _ = make(repo, tmp_path, FakeRunner([]), clock)
    gitops.prepare_worktree(repo, ns0.worktree("2026-12-10"), "night/2026-12-10", "main")
    ns0._save(
        resume=json.dumps({"key": "2026-12-10", "sessions": 1, "limit_until": at(11, 3, 40).isoformat()})
    )
    runner = FakeRunner([commit_file("c.py", "add c")], clock)
    ns, _ = make(repo, tmp_path, runner, clock, max_sessions=2)
    await ns.tick()
    await finish(ns)
    assert len(runner.calls) == 1
    assert runner.calls[0]["at"] >= at(11, 3, 40)


async def test_stop_and_off_are_not_resumed(repo, tmp_path):
    clock = Clock(at(10, 23, 0))
    ns, _ = make(repo, tmp_path, FakeRunner([]), clock)
    ns._save(resume=json.dumps({"key": "2026-12-10", "sessions": 1, "limit_until": ""}))
    await ns.command(SimpleNamespace(text=""), "off")
    await ns.tick()
    assert not ns.running  # skipped tonight
    ns2, _ = make(repo, tmp_path / "other", FakeRunner([]), clock, max_sessions=1)
    await ns2.tick()
    ns2.request_stop()  # /night stop: the night finishes and is done
    await finish(ns2)
    assert ns2._saved.get("done") == "2026-12-10" and "resume" not in ns2._saved
    await ns2.tick()
    assert not ns2.running


async def test_no_duplicate_loop(repo, tmp_path):
    clock = Clock(at(10, 23, 0))
    gate = asyncio.Event()

    async def slow(*a):
        await gate.wait()

    ns, _ = make(repo, tmp_path, FakeRunner([]), clock, max_sessions=1)
    ns._sleep = slow
    await ns.tick()
    first = ns._task
    await ns.tick()
    assert ns._task is first
    gate.set()
    ns.request_stop()
    await finish(ns)


async def test_max_turns_is_a_normal_session_end(repo, tmp_path):
    clock = Clock(at(10, 23, 0))
    mt = CliResult(1, json.dumps({"type": "result", "subtype": "error_max_turns", "is_error": True}))
    runner = FakeRunner([mt, mt, mt, mt, commit_file("m.py", "add m")], clock)
    ns, _ = make(repo, tmp_path, runner, clock, max_sessions=5)
    await ns.tick()
    await finish(ns)
    assert len(runner.calls) == 5  # four max-turns ends did not count as failures (3 would stop the night)
    log = next((tmp_path / "logs").glob("nightshift-*.log")).read_text()
    assert "session failed" not in log and "turns" in log


async def test_night_log_and_session_transcripts_are_owner_only(repo, tmp_path):
    import sys

    if sys.platform == "win32":
        pytest.skip("Windows keeps access rules in ACLs")
    clock = Clock(at(10, 23, 0))
    logs = tmp_path / "logs"
    logs.mkdir()
    old = logs / "nightshift-2026-12-10-session1.txt"  # left world-readable by an older version
    old.write_text("old run")
    old.chmod(0o644)
    ns, _ = make(repo, tmp_path, FakeRunner([commit_file("m.py", "add m")], clock), clock, max_sessions=1)
    await ns.tick()
    await finish(ns)
    files = sorted(p.name for p in logs.iterdir())
    assert any(n.endswith(".log") for n in files) and any(n.endswith("session1.txt") for n in files)
    assert all(p.stat().st_mode & 0o077 == 0 for p in logs.iterdir()), files
    assert old.read_text() != "old run"  # the transcript replaces, the log appends


async def test_real_errors_still_fail(repo, tmp_path):
    clock = Clock(at(10, 23, 0))
    runner = FakeRunner([CliResult(1, "", "boom")] * 5, clock)
    ns, _ = make(repo, tmp_path, runner, clock, max_sessions=5)
    await ns.tick()
    await finish(ns)
    assert len(runner.calls) == 3


# --- the real subprocess runner, with a small Python script standing in for the CLI ----------------

_CHILD = """
import pathlib, sys, time
prompt = sys.stdin.read()
print("got " + prompt, flush=True)
if prompt == "wait":
    try:
        pathlib.Path(sys.argv[1]).write_text("up")
        time.sleep(30)
    except KeyboardInterrupt:
        print("summary", flush=True)
"""


async def _run_child(tmp_path: Path, prompt: str, stop: asyncio.Event) -> CliResult:
    import sys

    from personal_claude_assistant.nightshift.cli import SubprocessRunner

    runner = SubprocessRunner(cli=sys.executable)
    return await runner.run(
        ["-c", _CHILD, str(tmp_path / "ready")], tmp_path, prompt, stop, grace=10, timeout=20
    )


async def _stop_when_ready(tmp_path: Path, stop: asyncio.Event) -> None:
    while not (tmp_path / "ready").exists():
        await asyncio.sleep(0.01)
    stop.set()


async def test_subprocess_runner_passes_the_prompt_and_returns_the_output(tmp_path):
    res = await _run_child(tmp_path, "hello", asyncio.Event())
    assert (res.code, res.stdout.strip(), res.interrupted) == (0, "got hello", False)


async def test_subprocess_runner_interrupts_on_stop_and_keeps_the_summary(tmp_path):
    stop = asyncio.Event()
    res, _ = await asyncio.gather(_run_child(tmp_path, "wait", stop), _stop_when_ready(tmp_path, stop))
    assert res.interrupted
    assert res.stdout.split() == ["got", "wait", "summary"]  # SIGINT let the child finish its output


async def test_subprocess_runner_terminates_on_windows_where_sigint_cannot_be_sent(tmp_path, monkeypatch):
    from personal_claude_assistant.nightshift import cli as cli_mod

    stop = asyncio.Event()

    async def stop_as_windows() -> None:
        await _stop_when_ready(tmp_path, stop)
        monkeypatch.setattr(cli_mod.sys, "platform", "win32")

    res, _ = await asyncio.gather(_run_child(tmp_path, "wait", stop), stop_as_windows())
    assert res.interrupted
    assert res.stdout.split() == ["got", "wait"]  # ended by terminate(): no summary, but no hang either
