"""scripts/board.py: items, questions, views, parallel writes and the Claude Code hooks. The hook input has
the shape recorded from a real session (Claude Code 2.1)."""

import importlib.util
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(f"{name}_script", SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


board = _load("board")


@pytest.fixture
def path(tmp_path, monkeypatch):
    for name in ("JARVIS_BOARD", "JARVIS_BOARD_PROJECT", "JARVIS_BOARD_REMOTE", "CLAUDE_PROJECT_DIR"):
        monkeypatch.delenv(name, raising=False)
    return tmp_path / "private" / "board.json"


@pytest.fixture
def cli(path, capsys):
    def call(*args: str, code: int = 0) -> str:
        assert board.main(["--file", str(path), *args]) == code
        out = capsys.readouterr()
        return (out.err if code else out.out).strip()

    return call


@pytest.fixture
def hook(path, tmp_path):
    def call(event: str, **fields) -> str:
        d = {"session_id": "s1", "cwd": str(tmp_path), "hook_event_name": event, **fields}
        return board.handle_hook(path, json.dumps(d), project=str(tmp_path))

    return call


def launch(
    hook, aid="a1", what="#1 research: say hello", tool="t1", kind="general-purpose", order="start-first"
):
    ti = {"description": what, "prompt": "x", "subagent_type": kind, "run_in_background": True}
    hook("PreToolUse", tool_name="Agent", tool_input=ti, tool_use_id=tool)
    calls = [
        lambda: hook("SubagentStart", agent_id=aid, agent_type=kind),
        lambda: hook(
            "PostToolUse",
            tool_name="Agent",
            tool_input=ti,
            tool_use_id=tool,
            tool_response={"isAsync": True, "status": "async_launched", "agentId": aid, "description": what},
        ),
    ]
    for c in calls if order == "start-first" else reversed(calls):
        c()


def task(aid, what="x"):
    return {
        "id": aid,
        "type": "subagent",
        "status": "running",
        "description": what,
        "agent_type": "general-purpose",
    }


# --- items and questions


def test_item_life(cli, path):
    assert cli("add", "Photo per recipe") == "#1 [next] Photo per recipe"
    cli("set", "#1", "running", "--who", "builder")
    assert "how far" in cli("set", "1", "done", code=1)
    assert "how far" in cli("close", "1", code=1)
    assert board.load(path)["items"][0]["status"] == "running"
    out = cli("close", "1", "--reach", "merged", "--result", "abc123")
    assert "merged, not live yet" in out and "abc123" in out
    assert "Photo per recipe" in cli("list", "--all") and cli("list") == "Nothing there."
    assert "DONE TODAY (1)" in cli("show")
    assert "error: no item 9" in cli("set", "9", "next", code=1)


def test_questions_stay_until_answered(cli):
    cli("add", "Backup")
    assert cli("ask", "Which folder?", "--item", "1", "--urgent") == "Q1 ! Which folder?"
    view = cli("show")
    assert "NEEDS YOU (1)" in view and "! Q1 Which folder?" in view and "about #1" in view
    cli("answer", "Q1", "the second one")
    assert "NEEDS YOU (0)" in cli("show")
    assert "answer: the second one" in cli("show", "Q1")
    cli("ask", "Obsolete?")
    assert "withdrawn" in cli("close", "Q2")


def test_import_only_into_empty_board(cli, path, tmp_path):
    src = tmp_path / "in.json"
    data = {
        "items": [
            {"id": 7, "title": "A", "status": "parked"},
            {"title": "B", "status": "done", "reach": "server", "done_on": "2026-01-02"},
        ],
        "questions": [{"id": 3, "text": "Q?", "item": 7}, {"text": "Colour?", "answer": "blue"}],
    }
    src.write_text(json.dumps(data))
    assert cli("import", str(src)) == "imported 2 items and 2 questions"
    assert [i["id"] for i in board.load(path)["items"]] == [7, 8]
    b = board.load(path)
    assert b["items"][1]["done_at"] == "2026-01-02T12:00:00"
    assert [q["id"] for q in board.open_questions(b)] == [3] and "Q4 Colour? -> blue" in cli("list", "--all")
    assert "already has entries" in cli("import", str(src), code=1)


@pytest.mark.parametrize(
    "data",
    [
        [],
        {"items": ["x"]},
        {"items": [{"title": "A", "status": "nope"}]},
        {"items": [{"title": "A", "status": "done"}]},
        {"items": [{"title": "A", "colour": "red"}]},
        {"items": [{"id": 1, "title": "A"}, {"id": 1, "title": "B"}]},
        {"questions": [{"text": "Q?", "item": 5}]},
    ],
)
def test_bad_import_writes_nothing(cli, path, tmp_path, data):
    src = tmp_path / "in.json"
    src.write_text(json.dumps(data))
    assert "error:" in cli("import", str(src), code=1)
    assert not path.exists()


def test_broken_board_is_reported_not_overwritten(cli, path):
    path.parent.mkdir()
    path.write_text("{half")
    assert "not valid JSON" in cli("add", "x", code=1)
    assert path.read_text() == "{half"


def test_parallel_writes_lose_nothing(path):
    cmd = [sys.executable, str(SCRIPTS / "board.py"), "--file", str(path), "add"]
    jobs = [subprocess.Popen([*cmd, f"job {n}"], stdout=subprocess.DEVNULL) for n in range(16)]
    assert [j.wait(timeout=60) for j in jobs] == [0] * 16
    items = board.load(path)["items"]
    assert sorted(i["id"] for i in items) == list(range(1, 17))
    assert {i["title"] for i in items} == {f"job {n}" for n in range(16)}


# --- places


def test_default_board_of_a_worktree_is_in_the_main_checkout(tmp_path, monkeypatch):
    main = tmp_path / "repo"
    (main / ".git" / "worktrees" / "w").mkdir(parents=True)
    tree = tmp_path / "elsewhere" / "w"
    tree.mkdir(parents=True)
    (tree / ".git").write_text(f"gitdir: {main}/.git/worktrees/w\n")
    assert board.main_checkout(tree) == main and board.main_checkout(main) == main
    monkeypatch.setenv("JARVIS_BOARD", str(tmp_path / "b.json"))
    assert board.board_path() == tmp_path / "b.json"
    assert board.board_path("/x/c.json") == Path("/x/c.json")
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    assert board.in_project({"cwd": str(tree)}, str(main))
    assert not board.in_project({"cwd": str(tmp_path)}, str(main))


# --- views


def fill(b, n=20):
    for k in range(n):
        for status in ("next", "running", "waiting", "check", "idea"):
            board.new_item(b, f"{status} {k} " + "long words " * 15, status=status, who="somebody " * 9)
        board.new_item(b, f"finished {k}", status="done", reach="server", result="path/" * 30)
        board.new_question(b, f"question {k} " + "why " * 40)


def test_views_fit():
    b = board.empty()
    fill(b)
    for width, height in ((100, 30), (60, 20), (300, 200)):
        lines = board.render(b, width, height).splitlines()
        assert len(lines) <= min(height, 30) and max(map(len, lines)) <= min(width, 100)
        for head in ("RUNNING (20)", "NEEDS YOU (60)", "NEXT (20)", "DONE TODAY (20)"):
            assert head in lines
    summary = board.summary_md(b).splitlines()
    assert len(summary) <= 20 and max(map(len, summary)) <= 160
    assert len(board.render(board.empty()).splitlines()) <= 30


def test_done_today_forgets_yesterday(monkeypatch):
    b = board.empty()
    board.new_item(b, "Shipped", status="done", reach="phone")
    assert "Shipped" in board.render(b) and "on the phone" in board.render(b)
    later = time.time() + 2 * 86400
    monkeypatch.setattr(board, "now", lambda: later)
    assert "Shipped" not in board.render(b)


def test_control_characters_are_removed():
    b = board.empty()
    board.new_item(b, "red \x1b[31malert\nnext line")
    assert "\x1b" not in board.render(b) and b["items"][0]["title"] == "red [31malert next line"


def test_export_replaces_only_its_own_file(cli, tmp_path):
    cli("add", "Thing")
    page = tmp_path / "BOARD.md"
    page.write_text("# My notes\n")
    assert "--force" in cli("export", "--out", str(page), code=1)
    assert page.read_text() == "# My notes\n"
    cli("export", "--out", str(page), "--force")
    cli("export", "--out", str(page))
    assert "- #1 Thing" in page.read_text()


def test_push_only_to_a_named_target():
    calls = []

    def run(cmd, **_):
        calls.append((cmd, Path(cmd[-2]).read_text()))
        return SimpleNamespace(returncode=0, stderr="")

    b = board.empty()
    board.new_item(b, "Thing")
    for bad in (None, "", "no-colon", "-oProxyCommand=x:y", "host:a b"):
        with pytest.raises(board.BoardError):
            board.push(b, bad, run)
    assert not calls
    board.push(b, "me@box:plans/helpers.md", run)
    assert calls[0][0][0] == "scp" and calls[0][0][-1] == "me@box:plans/helpers.md" and "Thing" in calls[0][1]


# --- hooks


@pytest.mark.parametrize("order", ["start-first", "result-first"])
def test_background_agent_runs_until_it_stops(cli, hook, path, order):
    cli("add", "Say hello")
    launch(hook, order=order)
    hook("Stop", stop_hook_active=False, last_assistant_message="launched", background_tasks=[task("a1")])
    b = board.load(path)
    assert b["agents"]["a1"]["state"] == "running" and b["items"][0]["status"] == "running"
    assert board.counts(path) == (1, 0)
    assert "#1 Say hello" in cli("show") and "agent: research: say hello" in cli("show")
    # at this moment Claude Code still lists the agent itself as running
    hook("SubagentStop", agent_id="a1", agent_type="general-purpose", background_tasks=[task("a1")])
    assert board.counts(path) == (0, 0)
    assert "report is in" in cli("show")
    hook("Stop", background_tasks=[])
    assert board.load(path)["agents"]["a1"]["state"] == "finished"
    cli("close", "1", "--reach", "none")
    assert "report is in" not in cli("show")


def test_late_launch_result_does_not_revive_a_fast_agent(cli, hook, path):
    cli("add", "Say hello")
    hook("SubagentStart", agent_id="a1", agent_type="general-purpose")
    hook("SubagentStop", agent_id="a1", agent_type="general-purpose")
    launched = {"status": "async_launched", "agentId": "a1"}
    hook("PostToolUse", tool_name="Agent", tool_input={"description": "#1 fix: x"}, tool_response=launched)
    a = board.load(path)["agents"]["a1"]
    assert a["state"] == "finished" and a["what"] == "#1 fix: x"


def test_foreground_agent_has_its_name_while_running(cli, hook, path):
    cli("add", "Other")
    ti = {"description": "check the photos", "subagent_type": "Explore"}
    hook("PreToolUse", tool_name="Agent", tool_input=ti, tool_use_id="t9")
    hook("SubagentStart", agent_id="f1", agent_type="Explore")
    assert "check the photos" in cli("show")
    hook("SubagentStop", agent_id="f1", agent_type="Explore")
    done = {"status": "completed", "agentId": "f1"}
    hook("PostToolUse", tool_name="Agent", tool_input=ti, tool_use_id="t9", tool_response=done)
    assert "check the photos" not in cli("show")  # lookups are not worth a line afterwards
    assert board.load(path)["pending"] == []


def test_agents_launched_together_get_their_own_names(cli, hook, path):
    cli("add", "Other")
    for tool, what in (("t1", "first"), ("t2", "second")):
        hook("PreToolUse", tool_name="Agent", tool_input={"description": what}, tool_use_id=tool)
    hook("SubagentStart", agent_id="b", agent_type="general-purpose")
    hook("SubagentStart", agent_id="a", agent_type="general-purpose")
    for tool, what, aid in (("t1", "first", "a"), ("t2", "second", "b")):
        result = {"status": "async_launched", "agentId": aid}
        hook("PostToolUse", tool_name="Agent", tool_input={"description": what}, tool_use_id=tool,
             tool_response=result)  # fmt: skip
    agents = board.load(path)["agents"]
    assert (agents["a"]["what"], agents["b"]["what"]) == ("first", "second")


def test_agent_does_not_hide_what_waits_for_the_owner(cli, hook):
    cli("add", "Read the plan", "--status", "waiting")
    launch(hook, what="#1 research: background")
    view = cli("show")
    assert "NEEDS YOU (1)" in view and "RUNNING (1)" in view


def test_reply_end_notices_killed_and_unknown_agents(cli, hook, path):
    cli("add", "Other")
    launch(hook, aid="killed", what="one")
    hook("Stop")  # no list in the input: nothing is concluded from that
    assert board.counts(path) == (1, 0)
    assert (
        hook("Stop", background_tasks=[task("older", "launched before"), {"type": "shell", "id": "x"}]) == ""
    )
    agents = board.load(path)["agents"]
    assert agents["killed"]["state"] == "stopped" and agents["older"]["what"] == "launched before"
    assert "x" not in agents
    cli("set", "1", "running", "--agent", "older")
    assert "RUNNING (1)" in cli("show") and "agent: launched before" in cli("show")
    assert "no agent" in cli("set", "1", "--agent", "nobody", code=1)


def test_other_sessions_and_clear_leave_agents_alone(cli, hook, path):
    cli("add", "Other")
    launch(hook)
    hook("Stop", session_id="s2", background_tasks=[])
    hook("SessionEnd", session_id="s2", reason="other")
    hook("SessionEnd", reason="clear")
    assert board.counts(path) == (1, 0)
    hook("Stop", session_id="after-clear", background_tasks=[task("a1")])
    hook("SessionEnd", session_id="after-clear", reason="prompt_input_exit")
    assert board.load(path)["agents"]["a1"]["state"] == "stopped"


def test_resumed_agent_runs_again_and_silent_agent_expires(cli, hook, path, monkeypatch):
    cli("add", "Say hello")
    launch(hook)
    hook("SubagentStop", agent_id="a1", agent_type="general-purpose")
    hook("SubagentStart", agent_id="a1", agent_type="general-purpose")
    assert board.counts(path) == (1, 0)
    later = time.time() + board.STALE_S + 60
    monkeypatch.setattr(board, "now", lambda: later)
    assert board.counts(path) == (0, 0) and "no sign of the agent" in cli("show")


def test_session_start_prints_board_only_for_this_project(cli, hook, path, tmp_path):
    cli("ask", "Release now?")
    out = hook("SessionStart", source="startup")
    assert "Q1 Release now?" in out and len(out.splitlines()) <= 31
    other = json.dumps({"hook_event_name": "SessionStart", "cwd": str(tmp_path)})
    assert board.handle_hook(path, other, project=str(tmp_path / "another")) == ""


def test_hooks_do_nothing_without_a_board(hook, path):
    launch(hook)
    assert hook("SessionStart") == "" and not path.parent.exists()


@pytest.mark.parametrize(
    "raw",
    [b"", b"no json", b"[1]", b"\xff\xfe", b'{"hook_event_name": "Brandnew"}',
     b'{"hook_event_name": "SubagentStart"}',
     b'{"hook_event_name": "Stop", "background_tasks": [{"id": []}, 5]}',
     b'{"hook_event_name": "PostToolUse", "tool_name": "Agent", "tool_input": 7, "tool_response": "text"}',
     b'{"hook_event_name": "Stop", "background_tasks": [{"type": "subagent", "id": []}]}'],
)  # fmt: skip
def test_strange_input_never_breaks_a_session(cli, path, tmp_path, raw):
    cli("add", "Keep me")
    before = path.read_text()
    env = {**os.environ, "CLAUDE_PROJECT_DIR": str(tmp_path)}
    cmd = [sys.executable, str(SCRIPTS / "board.py"), "--file", str(path), "hook", "--project", str(tmp_path)]
    r = subprocess.run(cmd, input=raw, env=env, capture_output=True, timeout=20)
    assert (r.returncode, r.stdout, r.stderr) == (0, b"", b"")
    assert path.read_text() == before


def test_hook_gives_up_when_the_board_is_locked(cli, path, tmp_path):
    import fcntl

    cli("add", "Keep me")
    raw = json.dumps(
        {"hook_event_name": "SubagentStart", "agent_id": "a", "agent_type": "x", "cwd": str(tmp_path)}
    )
    cmd = [sys.executable, str(SCRIPTS / "board.py"), "--file", str(path), "hook", "--project", str(tmp_path)]
    with open(path.parent / f".{path.name}.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        r = subprocess.run(cmd, input=raw.encode(), capture_output=True, timeout=20)
    assert (r.returncode, r.stdout, r.stderr) == (0, b"", b"")
    assert (path.parent / "board-hooks.log").read_text().strip()


# --- status line and dev inbox


def test_statusline_prefers_the_board(cli, hook, path, tmp_path, monkeypatch):
    statusline = _load("statusline")
    old = tmp_path / "helpers.md"
    old.write_text("- 🟡 one\n- 🟡 two\n")
    monkeypatch.setenv("JARVIS_BOARD", str(path))
    assert statusline._board_part() is None
    monkeypatch.setenv("JARVIS_HELPER_BOARD", str(old))
    assert statusline._board_part() == "helpers 2"
    cli("ask", "Release now?")
    launch(hook)
    assert statusline._board_part() == "agents 1 · questions 1"
    path.write_text("{half")
    assert statusline._board_part() == "board ?"


def test_dev_inbox_remote_runs_the_same_command_there(monkeypatch, capsys):
    dev_inbox = _load("dev_inbox")
    calls = []
    monkeypatch.setattr(
        dev_inbox.subprocess, "run", lambda cmd: calls.append(cmd) or SimpleNamespace(returncode=0)
    )
    args = ["status", "ab12", "done", "--answer", "it's live; rm x"]
    assert dev_inbox.main(["--remote", "me@box:~/jarvis", *args]) == 0
    assert calls[0][0] == "ssh" and calls[0][-2] == "me@box"
    assert calls[0][-1].startswith("cd jarvis && ")
    assert calls[0][-1].endswith("""scripts/dev_inbox.py status ab12 done --answer 'it'"'"'s live; rm x'""")
    assert dev_inbox.main(["--remote=-oProxyCommand=x:y", "list"]) == 1 and len(calls) == 1
    assert "HOST:REPO" in capsys.readouterr().err
