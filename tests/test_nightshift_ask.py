"""Night shift ask mode: weekly evening question, weekday gate, yes/no/no answer, unmerged skip, cap."""

from __future__ import annotations

import pytest
from fakes import DtClock as Clock
from test_nightshift import FakeRunner, at, commit_file, finish, make, sh
from test_nightshift import repo as _repo

from personal_claude_assistant.config import NightShiftConfig
from personal_claude_assistant.core.interfaces import IncomingMessage
from personal_claude_assistant.nightshift.service import ASK_ID

repo = pytest.fixture(_repo.__wrapped__ if hasattr(_repo, "__wrapped__") else _repo)

# 2026-12-13 is a Sunday


async def test_config_defaults_and_cap():
    c = NightShiftConfig()
    assert c.mode == "auto" and c.session_cap == 12
    assert NightShiftConfig(mode="ask").session_cap == 4
    assert NightShiftConfig(mode="ask", max_sessions=2).session_cap == 2
    assert NightShiftConfig(ask_weekday=["Sat", "SUN"]).ask_weekday == ["sat", "sun"]


async def test_weekday_gate_and_ask_once(repo, tmp_path):
    clock = Clock(at(12, 20, 30))  # Saturday
    ns, posts = make(repo, tmp_path, FakeRunner([]), clock, mode="ask")
    await ns.tick()
    assert not posts
    clock.now = at(13, 19, 0)  # Sunday before ask_time
    await ns.tick()
    assert not posts
    clock.now = at(13, 20, 5)
    await ns.tick()
    await ns.tick()
    assert len(posts) == 1 and posts[0][1]  # durable yes/no buttons
    assert [i["id"] for i in ns.inbox_items()] == [ASK_ID]
    clock.now = at(14, 20, 5)  # Monday: not again
    await ns.tick()
    assert len(posts) == 1


async def test_yes_before_start_runs_at_start_with_cap(repo, tmp_path):
    clock = Clock(at(13, 20, 5))
    runner = FakeRunner([commit_file("a.py", "a"), commit_file("b.py", "b")], clock)
    ns, _ = make(repo, tmp_path, runner, clock, mode="ask")
    await ns.tick()
    assert await ns.inbox_answer(ASK_ID, {"kind": "approve"})
    assert not ns.running  # before 22:30
    assert ns.inbox_items() == []
    clock.now = at(13, 22, 30)
    await ns.tick()
    assert ns.running
    await finish(ns)
    assert 1 <= len(runner.calls) <= 4


async def test_yes_after_start_time_starts_at_once(repo, tmp_path):
    clock = Clock(at(13, 20, 5))
    ns, _ = make(repo, tmp_path, FakeRunner([commit_file("a.py", "a")]), clock, mode="ask", max_sessions=1)
    await ns.tick()
    clock.now = at(13, 22, 45)
    await ns.answer_ask(True)
    assert ns.running
    await finish(ns)


async def test_no_skips_and_unanswered_expires_without_repeat(repo, tmp_path):
    clock = Clock(at(13, 20, 5))
    ns, posts = make(repo, tmp_path, FakeRunner([]), clock, mode="ask")
    await ns.tick()
    await ns.answer_ask(False)
    clock.now = at(13, 22, 40)
    await ns.tick()
    assert not ns.running and len(posts) == 1

    clock = Clock(at(20, 20, 5))  # next Sunday: asked, never answered
    ns2, posts2 = make(repo, tmp_path / "b", FakeRunner([]), clock, mode="ask")
    await ns2.tick()
    clock.now = at(20, 22, 40)
    await ns2.tick()
    assert not ns2.running and ns2.inbox_items() == []
    assert await ns2.answer_ask(True) == ""  # too late
    clock.now = at(21, 22, 40)  # Monday night: no ask, no shift
    await ns2.tick()
    assert not ns2.running and len(posts2) == 1


async def test_unmerged_branch_skips_question(repo, tmp_path):
    sh(repo, "git", "checkout", "-q", "-b", "night/2026-12-09")
    (repo / "n.txt").write_text("n")
    sh(repo, "git", "add", "-A")
    sh(repo, "git", "commit", "-qm", "night work")
    sh(repo, "git", "checkout", "-q", "main")
    clock = Clock(at(13, 20, 5))
    ns, posts = make(repo, tmp_path, FakeRunner([]), clock, mode="ask")
    await ns.tick()
    assert len(posts) == 1 and not posts[0][1]  # one plain notice, no buttons
    assert ns.inbox_items() == []
    await ns.tick()
    assert len(posts) == 1


async def test_night_command_ignores_mode_and_weekday(repo, tmp_path):
    clock = Clock(at(10, 21, 0))  # Thursday
    ns, _ = make(repo, tmp_path, FakeRunner([commit_file("a.py", "a")]), clock, mode="ask", max_sessions=1)
    await ns.on_incoming(IncomingMessage("d", "c", "u", "good night"))
    await ns.tick()
    assert not ns.running  # a plain "good night" needs the yes in ask mode
    await ns.command(None, "")
    assert ns.running
    await finish(ns)


async def test_restart_does_not_ask_again_and_keeps_answer(repo, tmp_path):
    clock = Clock(at(13, 20, 5))
    ns, posts = make(repo, tmp_path, FakeRunner([]), clock, mode="ask")
    await ns.tick()
    assert len(posts) == 1
    ns2, posts2 = make(repo, tmp_path, FakeRunner([]), clock, mode="ask")  # same data dir
    await ns2.tick()
    assert not posts2 and ns2.inbox_items()
    await ns2.answer_ask(True)
    ns3, _ = make(repo, tmp_path, FakeRunner([commit_file("a.py", "a")]), clock, mode="ask", max_sessions=1)
    clock.now = at(13, 22, 31)
    await ns3.tick()
    assert ns3.running
    await finish(ns3)


async def test_mode_off_never_starts_by_itself(repo, tmp_path):
    clock = Clock(at(13, 23, 0))
    ns, posts = make(repo, tmp_path, FakeRunner([]), clock, mode="off")
    await ns.tick()
    assert not ns.running and not posts
