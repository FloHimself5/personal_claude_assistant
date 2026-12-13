import asyncio
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from claude_agent_sdk import PermissionResultAllow, PermissionResultDeny

from personal_claude_assistant.delegation.manager import (
    DROPPED_ERROR,
    RESUME_PROMPT,
    DelegationError,
    DelegationLimits,
    JobManager,
    RunHooks,
    RunOutcome,
    describe_error,
)
from personal_claude_assistant.delegation.registry import (
    AgentSpec,
    Rule,
    decide,
    format_rules,
    load_registry,
    resolve_mcp_servers,
)
from personal_claude_assistant.delegation.store import JobStore


def make_folder(tmp_path, name="proj"):
    d = tmp_path / name
    d.mkdir(exist_ok=True)
    return d


def test_registry_load_and_missing(tmp_path):
    assert load_registry(tmp_path / "nope.yaml") == {}
    d = make_folder(tmp_path)
    f = tmp_path / "agents.yaml"
    f.write_text(f"agents:\n  a:\n    path: {d}\n    description: x\n    mcp_servers: [s1]\n")
    reg = load_registry(f)
    assert reg["a"].name == "a" and reg["a"].path == d and reg["a"].skills == []
    assert reg["a"].rules == []
    f.write_text(f"agents:\n  a:\n    path: {d}/missing\n")
    with pytest.raises(ValueError):
        load_registry(f)


def test_default_claude_json_is_not_read_in_tests(tmp_path, monkeypatch):
    """conftest guard: the developer's own ~/.claude.json stays unread, whatever it holds."""
    from personal_claude_assistant.delegation import registry

    opened: list[Path] = []
    real_read = Path.read_text

    def read_text(self, *args, **kwargs):
        opened.append(self)
        return real_read(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", read_text)
    d = make_folder(tmp_path)
    assert resolve_mcp_servers(AgentSpec(name="a", path=d)) == {}
    assert registry._read_json(Path.home() / ".claude.json") == {}
    assert Path.home() / ".claude.json" not in opened and d / ".mcp.json" in opened
    given = tmp_path / "given.json"
    given.write_text(json.dumps({"projects": {str(d): {"mcpServers": {"loc": {"command": "b"}}}}}))
    assert set(resolve_mcp_servers(AgentSpec(name="a", path=d), given)) == {"loc"}  # a given path is read


def test_resolve_mcp_servers(tmp_path):
    d = make_folder(tmp_path)
    project = {"proj": {"command": "a"}, "both": {"command": "p"}}
    (d / ".mcp.json").write_text(json.dumps({"mcpServers": project}))
    local = {"loc": {"command": "b", "env": {"K": "v"}}, "both": {"command": "l"}}
    cj = tmp_path / "claude.json"
    cj.write_text(
        json.dumps(
            {
                "projects": {
                    str(d): {"mcpServers": local},
                    "/other": {"mcpServers": {"nope": {"command": "c"}}},
                }
            }
        )
    )
    spec = AgentSpec(name="a", path=d)
    servers = resolve_mcp_servers(spec, cj)
    assert set(servers) == {"proj", "loc", "both"}
    assert servers["both"]["command"] == "l"
    spec.mcp_servers = ["loc"]
    assert set(resolve_mcp_servers(spec, cj)) == {"loc"}
    spec.mcp_servers = []
    assert resolve_mcp_servers(spec, cj) == {}


def test_resolve_mcp_defensive(tmp_path):
    d = make_folder(tmp_path)
    bad = tmp_path / "bad.json"
    bad.write_text("{not json")
    assert resolve_mcp_servers(AgentSpec(name="a", path=d), bad) == {}
    assert resolve_mcp_servers(AgentSpec(name="a", path=d), tmp_path / "missing.json") == {}


def test_store_crud(tmp_path):
    st = JobStore(tmp_path / "state.db")
    j = st.create("a", "do it", "discord", "1", "2")
    assert len(j.id) == 6 and j.status == "queued" and j.thread_chat_id == "2"
    st.update(j.id, status="done", cost_usd=0.5, summary="ok")
    got = st.get(j.id)
    assert got.status == "done" and got.cost_usd == 0.5
    j2 = st.create("a", "t2", "discord", "1")
    assert [x.id for x in st.list()] == [j2.id, j.id]
    assert [x.id for x in st.list(active_only=True)] == [j2.id]
    assert len(st.list(limit=1)) == 1
    assert st.get("zzzzzz") is None
    with pytest.raises(ValueError):
        st.update(j.id, bogus=1)


def test_store_cost_since(tmp_path):
    st = JobStore(tmp_path / "state.db")
    j = st.create("a", "t", "d", "1")
    st.add_run(j.id, 1.0)
    st.add_run(j.id, 0.25)
    now = datetime.now(UTC)
    assert st.cost_since(now - timedelta(hours=1)) == 1.25
    assert st.cost_since(now + timedelta(hours=1)) == 0


class Events:
    def __init__(self):
        self.finished = []
        self.resumed = []
        self.interrupted = []
        self.answer = "yes"
        self.seen_status = None
        self.store = None

    async def ask_user(self, job, question, options=None):
        self.seen_status = self.store.get(job.id).status
        return self.answer

    async def request_approval(self, job, tool_name, tool_input):
        return "allow"

    async def on_finished(self, job):
        self.finished.append(job)

    async def on_resumed(self, job):
        self.resumed.append(job)

    async def on_interrupted(self, job):
        self.interrupted.append(job)


def build(tmp_path, runner, on_restart="ask", **limits):
    d = make_folder(tmp_path)
    reg = {"a": AgentSpec(name="a", path=d, on_restart=on_restart)}
    store = JobStore(tmp_path / "state.db")
    ev = Events()
    ev.store = store
    return JobManager(reg, store, DelegationLimits(**limits), ev, runner), store, ev


async def test_start_done(tmp_path):
    async def runner(job, spec, prompt, hooks):
        assert "Task: hello" in prompt
        return RunOutcome("sid1", 3, 0.2, 100, 10, "x" * 2000)

    m, store, ev = build(tmp_path, runner)
    job = await m.start("a", "hello", "discord", "1")
    assert job.status == "queued"
    await m.wait(job.id)
    got = store.get(job.id)
    assert got.status == "done" and got.sdk_session_id == "sid1" and got.turns == 3
    assert got.report == "x" * 2000 and got.input_tokens == 100
    assert ev.finished[0].id == job.id
    with pytest.raises(DelegationError):
        await m.start("unknown", "t", "d", "1")


async def test_failed(tmp_path):
    async def runner(job, spec, prompt, hooks):
        raise RuntimeError("boom")

    m, store, ev = build(tmp_path, runner)
    job = await m.start("a", "t", "d", "1")
    await m.wait(job.id)
    got = store.get(job.id)
    assert got.status == "failed" and "boom" in got.error and ev.finished


async def test_daily_budget(tmp_path):
    async def runner(job, spec, prompt, hooks):
        return RunOutcome("s", 1, 6.0)

    m, store, _ = build(tmp_path, runner, daily_budget_usd=5.0)
    job = await m.start("a", "t", "d", "1")
    await m.wait(job.id)
    with pytest.raises(DelegationError, match="budget"):
        await m.start("a", "t2", "d", "1")


async def test_concurrency_limit(tmp_path):
    running = 0
    peak = 0
    gate = asyncio.Event()

    async def runner(job, spec, prompt, hooks):
        nonlocal running, peak
        running += 1
        peak = max(peak, running)
        await gate.wait()
        running -= 1
        return RunOutcome("s", 1)

    m, store, _ = build(tmp_path, runner, max_concurrent=2)
    jobs = [await m.start("a", f"t{i}", "d", "1") for i in range(3)]
    await asyncio.sleep(0.05)
    assert running == 2
    assert sorted(store.get(j.id).status for j in jobs) == ["queued", "running", "running"]
    gate.set()
    for j in jobs:
        await m.wait(j.id)
    assert peak == 2 and all(store.get(j.id).status == "done" for j in jobs)


async def test_cancel(tmp_path):
    async def runner(job, spec, prompt, hooks):
        await asyncio.sleep(10)
        return RunOutcome("s")

    m, store, ev = build(tmp_path, runner)
    job = await m.start("a", "t", "d", "1")
    await asyncio.sleep(0.02)
    assert await m.cancel(job.id) is True
    assert store.get(job.id).status == "cancelled"
    assert ev.finished[-1].status == "cancelled"
    assert await m.cancel(job.id) is False


async def test_send_followup_resumes(tmp_path):
    seen = []
    gate = asyncio.Event()

    async def runner(job, spec, prompt, hooks):
        seen.append((job.sdk_session_id, prompt))
        if len(seen) == 2:
            await gate.wait()
        return RunOutcome("sid", 1, 0.1)

    m, store, _ = build(tmp_path, runner)
    job = await m.start("a", "t", "d", "1")
    await m.wait(job.id)
    assert await m.send(job.id, "more please") == "Sent."
    await asyncio.sleep(0.02)
    assert "busy" in await m.send(job.id, "again")
    gate.set()
    await m.wait(job.id)
    assert seen[1] == ("sid", "more please")
    got = store.get(job.id)
    assert got.status == "done" and got.turns == 2 and got.cost_usd == pytest.approx(0.2)


async def test_ask_user_sets_waiting(tmp_path):
    async def runner(job, spec, prompt, hooks):
        answer = await hooks.ask_user("ok?")
        return RunOutcome("s", 1, summary=f"got {answer}")

    m, store, ev = build(tmp_path, runner)
    job = await m.start("a", "t", "d", "1")
    await m.wait(job.id)
    assert ev.seen_status == "waiting"
    got = store.get(job.id)
    assert got.status == "done" and got.summary == "got yes"


def test_sdk_options(tmp_path):
    m, store, _ = build(tmp_path, None)
    d = m.registry["a"].path
    rules = [Rule(tool="Bash", action="deny"), Rule(tool="mcp__x__*", action="deny")]
    spec = AgentSpec(name="a", path=d, tools=["Read"], model="haiku", disallowed_tools=["Z"], rules=rules)
    job = store.create("a", "t", "d", "1")
    opts = m._build_options(job, spec, hooks=None)
    assert opts.strict_mcp_config and opts.setting_sources == ["project", "local"]
    assert (
        opts.allowed_tools == ["mcp__assistant__ask_user", "mcp__assistant__progress"]
        and opts.permission_mode == "default"
    )
    assert opts.disallowed_tools == ["Z", "Bash"]
    assert "assistant" in opts.mcp_servers and opts.skills == [] and opts.cwd == str(d)
    assert opts.max_turns == 20 and opts.max_budget_usd == 1.0
    assert opts.max_buffer_size == 20 * 1024 * 1024


def test_decide(tmp_path):
    d = make_folder(tmp_path)
    spec = AgentSpec(
        name="a",
        path=d,
        rules=[
            Rule(tool="mcp__m__move", action="confirm"),
            Rule(tool="mcp__m__*", action="allow"),
            Rule(tool="Edit", action="allow", inside_folder=True),
            Rule(tool="Edit", action="deny"),
        ],
    )
    assert decide(spec, "mcp__m__move", {}) == "confirm"  # first match wins
    assert decide(spec, "mcp__m__list", {}) == "allow"
    assert decide(spec, "Edit", {"file_path": "sub/x.md"}) == "allow"
    assert decide(spec, "Edit", {"file_path": str(d / "x.md")}) == "allow"
    assert decide(spec, "Edit", {"file_path": "../x.md"}) == "deny"
    assert decide(spec, "Edit", {"file_path": "/etc/passwd"}) == "deny"
    assert decide(spec, "Edit", {}) == "deny"
    assert decide(spec, "Bash", {}) == "confirm"
    assert decide(spec, "Bash", {}, "deny") == "deny"
    assert "allow mcp__m__*" in format_rules({"a": spec}, "confirm")


async def test_can_use_tool(tmp_path):
    m, store, _ = build(tmp_path, None)
    spec = AgentSpec(
        name="a",
        path=m.registry["a"].path,
        rules=[Rule(tool="Read", action="allow"), Rule(tool="Bash", action="deny")],
    )
    job = store.create("a", "t", "d", "1")
    asked = []
    answers = ["allow_rest", "deny", "allow"]

    async def approve(tool_name, tool_input):
        asked.append(tool_name)
        return answers.pop(0)

    hooks = RunHooks(ask_user=None, request_approval=approve)
    cut = m._build_options(job, spec, hooks).can_use_tool
    assert isinstance(await cut("Read", {}, None), PermissionResultAllow) and not asked
    deny = await cut("Bash", {}, None)
    assert isinstance(deny, PermissionResultDeny) and "rules" in deny.message and not asked
    assert isinstance(await cut("Write", {}, None), PermissionResultAllow)  # allow_rest
    assert isinstance(await cut("Write", {}, None), PermissionResultAllow)  # no new prompt
    assert asked == ["Write"]
    assert isinstance(await cut("Edit", {}, None), PermissionResultDeny)  # user deny
    assert isinstance(await cut("Edit", {}, None), PermissionResultAllow)  # asked again
    assert asked == ["Write", "Edit", "Edit"]


def test_store_job_messages_persist(tmp_path):
    st = JobStore(tmp_path / "state.db")
    st.add_message("m1", "j1", "question")
    st.add_message("m2", "j1", "info")
    st2 = JobStore(tmp_path / "state.db")
    assert st2.job_for_message("m1") == ("j1", "question")
    assert st2.job_for_message("m2") == ("j1", "info")
    assert st2.job_for_message("zz") is None


async def _interrupted_job(tmp_path, report_session=True, on_restart="ask"):
    """A job that is running when the manager shuts down (no grace: it is still running)."""
    started = asyncio.Event()

    async def runner(job, spec, prompt, hooks):
        if report_session:
            hooks.on_session("sid-early")
        await hooks.on_note("2/5 folders")
        started.set()
        await asyncio.sleep(10)
        return RunOutcome("s")

    m, store, ev = build(tmp_path, runner, on_restart=on_restart)
    job = await m.start("a", "mail", "d", "1")
    await started.wait()
    await m.shutdown(grace=0)
    return m, store, ev, job


async def test_shutdown_marks_interrupted_not_cancelled(tmp_path):
    _, store, ev, job = await _interrupted_job(tmp_path)
    got = store.get(job.id)
    assert got.status == "interrupted" and got.sdk_session_id == "sid-early"
    assert got.interrupted_from == "running" and got.attempts == 1
    assert got.checkpoint == "2/5 folders" and got.checkpoint_at
    assert ev.finished == []  # silent: no "cancelled" message


async def test_shutdown_waits_for_running_jobs_to_finish(tmp_path):
    release = asyncio.Event()

    async def runner(job, spec, prompt, hooks):
        await release.wait()
        return RunOutcome("s", 1, summary="ok")

    m, store, ev = build(tmp_path, runner)
    job = await m.start("a", "t", "d", "1")
    await asyncio.sleep(0)
    asyncio.get_running_loop().call_later(0.05, release.set)
    await m.shutdown(grace=2)
    assert store.get(job.id).status == "done" and [j.id for j in ev.finished] == [job.id]
    with pytest.raises(DelegationError):  # no new job while stopping
        await m.start("a", "t", "d", "1")


async def test_shutdown_does_not_start_queued_jobs(tmp_path):
    gate = asyncio.Event()
    runs = []

    async def runner(job, spec, prompt, hooks):
        runs.append(job.id)
        await gate.wait()
        return RunOutcome("s", 1)

    m, store, _ = build(tmp_path, runner, max_concurrent=1)
    first = await m.start("a", "one", "d", "1")
    second = await m.start("a", "two", "d", "1")
    await asyncio.sleep(0.01)
    asyncio.get_running_loop().call_later(0.05, gate.set)  # the first finishes inside the grace time
    await m.shutdown(grace=0.5)
    assert runs == [first.id]
    got = store.get(second.id)
    assert got.status == "interrupted" and got.interrupted_from == "queued" and got.attempts == 0


async def test_recover_queued_starts_again_with_its_prompt(tmp_path):
    m, store, _ = build(tmp_path, lambda *a: None)
    job = store.create("a", "sort mail", "d", "1")
    store.update(job.id, status="interrupted", interrupted_from="queued", prompt="the exact prompt")
    seen = []

    async def runner(job, spec, prompt, hooks):
        seen.append(prompt)
        return RunOutcome("s", 1)

    m2, _, ev2 = build(tmp_path, runner)
    assert await m2.resume_interrupted() == [job.id]
    await m2.wait(job.id)
    got = store.get(job.id)
    assert seen == ["the exact prompt"] and got.status == "done" and got.recovery == "requeued"
    assert ev2.resumed == [] and got.attempts == 1


async def test_recover_running_rerun_resumes_session_once(tmp_path):
    _, store, _, job = await _interrupted_job(tmp_path, on_restart="rerun")
    seen = []

    async def runner(job, spec, prompt, hooks):
        seen.append((job.sdk_session_id, prompt))
        return RunOutcome("sid-early", 1, summary="continued")

    m2, _, ev2 = build(tmp_path, runner, on_restart="rerun")
    assert await m2.resume_interrupted() == [job.id]
    assert await m2.resume_interrupted() == []  # called twice: no second run
    await m2.wait(job.id)
    assert len(seen) == 1 and seen[0][0] == "sid-early" and seen[0][1].startswith(RESUME_PROMPT)
    assert "2/5 folders" in seen[0][1]
    assert [j.id for j in ev2.resumed] == [job.id]
    got = store.get(job.id)
    assert got.status == "done" and got.resumes == 1 and got.recovery == "resumed" and got.attempts == 2
    assert m2.live.get(job.id)["recovery"] == "resumed"


async def test_recover_running_rerun_without_session_starts_fresh(tmp_path):
    _, store, _, job = await _interrupted_job(tmp_path, report_session=False, on_restart="rerun")
    seen = []

    async def runner(job, spec, prompt, hooks):
        seen.append((job.sdk_session_id, prompt))
        return RunOutcome("s2", 1)

    m2, _, ev2 = build(tmp_path, runner, on_restart="rerun")
    assert await m2.resume_interrupted() == [job.id]
    await m2.wait(job.id)
    assert seen[0][0] is None and "Task: mail" in seen[0][1]
    assert store.get(job.id).recovery == "rerun" and ev2.resumed[0].recovery == "rerun"


async def test_attempt_cap_then_ask(tmp_path):
    _, store, _, job = await _interrupted_job(tmp_path, on_restart="rerun")
    store.update(job.id, attempts=2)  # the first run and one recovery already happened
    m2, _, ev2 = build(tmp_path, lambda *a: None, on_restart="rerun")
    assert await m2.resume_interrupted() == []
    got = store.get(job.id)
    assert got.status == "interrupted" and got.recovery == "interrupted"
    assert [j.id for j in ev2.interrupted] == [job.id]


async def test_recover_running_default_asks_once_then_retry_or_drop(tmp_path):
    _, store, _, job = await _interrupted_job(tmp_path)  # on_restart default: ask
    runs = []

    async def runner(job, spec, prompt, hooks):
        runs.append(prompt)
        return RunOutcome("sid-early", 1)

    m2, _, ev2 = build(tmp_path, runner)
    assert await m2.resume_interrupted() == []
    assert [j.id for j in ev2.interrupted] == [job.id] and runs == []
    assert m2.live.get(job.id)["recovery"] == "interrupted"
    # another restart: the card is already out, nothing is posted twice
    m3, _, ev3 = build(tmp_path, runner)
    assert await m3.resume_interrupted() == [] and ev3.interrupted == []
    # Retry (twice: the second click does nothing)
    assert await m3.retry_interrupted(job.id) == "Started again."
    assert await m3.retry_interrupted(job.id) == "Already handled."
    await m3.wait(job.id)
    assert len(runs) == 1 and store.get(job.id).status == "done"
    assert await m3.drop_interrupted(job.id) == "Already handled."


async def test_drop_interrupted(tmp_path):
    _, store, _, job = await _interrupted_job(tmp_path)
    m2, _, ev2 = build(tmp_path, lambda *a: None)
    await m2.resume_interrupted()
    assert await m2.drop_interrupted(job.id) == "Dropped."
    got = store.get(job.id)
    assert got.status == "cancelled" and got.recovery == "dropped"
    assert await m2.retry_interrupted(job.id) == "Already handled."


async def test_on_restart_drop(tmp_path):
    _, store, _, job = await _interrupted_job(tmp_path, on_restart="drop")
    m2, _, ev2 = build(tmp_path, lambda *a: None, on_restart="drop")
    assert await m2.resume_interrupted() == []
    got = store.get(job.id)
    assert got.status == "cancelled" and got.recovery == "dropped" and got.error == DROPPED_ERROR
    assert [j.id for j in ev2.finished] == [job.id] and ev2.interrupted == []


async def test_recover_waiting_resumes_even_when_ask(tmp_path):
    m, store, _ = build(tmp_path, lambda *a: None)
    job = store.create("a", "t", "d", "1")
    store.update(job.id, status="interrupted", interrupted_from="waiting", sdk_session_id="s", attempts=1)

    async def runner(job, spec, prompt, hooks):
        return RunOutcome("s", 1)

    m2, _, ev2 = build(tmp_path, runner)  # on_restart: ask
    assert await m2.resume_interrupted() == [job.id]
    await m2.wait(job.id)
    assert store.get(job.id).status == "done" and store.get(job.id).recovery == "resumed"


@pytest.mark.parametrize(
    ("agent", "max_age"), [("gone", None), ("a", timedelta(0))], ids=["unknown-agent", "too-old"]
)
async def test_recover_asks_when_unknown_agent_or_too_old(tmp_path, agent, max_age):
    m, store, _ = build(tmp_path, lambda *a: None, on_restart="rerun")
    job = store.create(agent, "t", "d", "1")
    store.update(job.id, status="interrupted", interrupted_from="queued", sdk_session_id="s")
    kw = {} if max_age is None else {"max_age": max_age}
    assert await m.resume_interrupted(**kw) == []
    assert store.get(job.id).recovery == "interrupted" and len(m.events.interrupted) == 1


async def test_quiet_resume_is_silent(tmp_path):
    m, store, _ = build(tmp_path, lambda *a: None)
    job = store.create("a", "t", "d", "1", quiet=True)
    store.update(job.id, status="interrupted", interrupted_from="waiting", sdk_session_id="s")

    async def runner(job, spec, prompt, hooks):
        return RunOutcome("s", 1)

    m2, _, ev2 = build(tmp_path, runner)
    assert await m2.resume_interrupted() == [job.id]
    await m2.wait(job.id)
    assert ev2.resumed == [] and store.get(job.id).status == "done"


def test_mark_stale_interrupted(tmp_path):
    m, store, _ = build(tmp_path, lambda *a: None)
    a = store.create("a", "t", "d", "1")
    b = store.create("a", "t", "d", "1")
    store.update(b.id, status="done")
    assert m.mark_stale_interrupted() == 1
    got = store.get(a.id)
    assert got.status == "interrupted" and got.interrupted_from == "queued"
    assert store.get(b.id).status == "done"


def test_registry_on_restart(tmp_path):
    d = make_folder(tmp_path)
    f = tmp_path / "agents.yaml"
    f.write_text(f"agents:\n  a:\n    path: {d}\n  b:\n    path: {d}\n    on_restart: rerun\n")
    reg = load_registry(f)
    assert reg["a"].on_restart == "ask" and reg["b"].on_restart == "rerun"
    f.write_text(f"agents:\n  a:\n    path: {d}\n    on_restart: maybe\n")
    with pytest.raises(ValueError):
        load_registry(f)


def test_describe_error_unwraps_groups():
    class ProcErr(Exception):
        stderr = "auth\nexpired"

    e = ExceptionGroup("unhandled errors in a TaskGroup", [ProcErr("exit 1")])
    assert describe_error(e) == "ProcErr: exit 1 (auth expired)"


def test_describe_error_masks_secrets_and_the_home_folder():
    class ProcErr(Exception):
        stderr = "cwd /Users/" + "erika/wt missing"

    assert describe_error(ProcErr("exit 1, api_key=abc123")) == (
        "ProcErr: exit 1, api_key=<redacted> (cwd ~/wt missing)"
    )


class _Budget:
    def __init__(self, reached):
        self.is_reached = reached

    def reached(self):
        return self.is_reached

    def notice(self):
        return "Daily budget for this Jarvis reached."


async def test_instance_budget_refuses_new_jobs(tmp_path):
    async def runner(job, spec, prompt, hooks):
        return RunOutcome("sid1", 1, 0.1, 1, 1, "ok")

    m, _, _ = build(tmp_path, runner)
    m.budget = _Budget(True)
    with pytest.raises(DelegationError, match="Daily budget"):
        await m.start("a", "hello", "discord", "1")
    m.budget.is_reached = False
    job = await m.start("a", "hello", "discord", "1")
    await m.wait(job.id)


async def test_job_waits_for_global_slot_and_frees_it_while_asking(tmp_path):
    from personal_claude_assistant.core.limits import RunSlots

    slots = RunSlots(tmp_path / "root", max_concurrent=1, poll=0.01)
    during_question: list[bool] = []

    async def runner(job, spec, prompt, hooks):
        assert slots.try_acquire() is None  # the job holds the slot
        during_question.append(True)
        await hooks.ask_user("ok?")
        return RunOutcome("sid1", 1, 0.1, 1, 1, "done")

    class Probe(Events):
        async def ask_user(self, job, question, options=None):
            other = slots.try_acquire()  # paused while the user decides
            assert other is not None
            other.release()
            return "yes"

    m, store, _ = build(tmp_path, runner)
    m.events = ev = Probe()
    ev.store = store
    m.run_slots = slots
    blocker = slots.try_acquire()
    job = await m.start("a", "hello", "discord", "1")
    await asyncio.sleep(0.05)
    assert during_question == [] and store.get(job.id).status == "queued"
    blocker.release()
    await asyncio.wait_for(m.wait(job.id), 5)
    assert during_question == [True] and store.get(job.id).status == "done"
    free = slots.try_acquire()
    assert free is not None
    free.release()
