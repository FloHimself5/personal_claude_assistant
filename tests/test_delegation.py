import asyncio
import json
from datetime import UTC, datetime, timedelta

import pytest
from claude_agent_sdk import PermissionResultAllow, PermissionResultDeny

from personal_claude_assistant.delegation.manager import (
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
from personal_claude_assistant.delegation.store import INTERRUPTED_ERROR, JobStore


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


def build(tmp_path, runner, **limits):
    d = make_folder(tmp_path)
    reg = {"a": AgentSpec(name="a", path=d)}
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
    assert opts.max_turns == 40 and opts.max_budget_usd == 1.0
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


async def _interrupted_job(tmp_path, report_session=True):
    """A job that is running when the manager shuts down."""
    started = asyncio.Event()

    async def runner(job, spec, prompt, hooks):
        if report_session:
            hooks.on_session("sid-early")
        started.set()
        await asyncio.sleep(10)
        return RunOutcome("s")

    m, store, ev = build(tmp_path, runner)
    job = await m.start("a", "mail", "d", "1")
    await started.wait()
    await m.shutdown()
    return m, store, ev, job


async def test_shutdown_marks_interrupted_not_cancelled(tmp_path):
    _, store, ev, job = await _interrupted_job(tmp_path)
    got = store.get(job.id)
    assert got.status == "interrupted" and got.sdk_session_id == "sid-early"
    assert ev.finished == []  # silent: no "cancelled" message


async def test_resume_interrupted_once(tmp_path):
    _, store, _, job = await _interrupted_job(tmp_path)
    seen = []

    async def runner(job, spec, prompt, hooks):
        seen.append((job.sdk_session_id, prompt))
        return RunOutcome("sid-early", 1, summary="continued")

    m2, _, ev2 = build(tmp_path, runner)
    assert await m2.resume_interrupted() == [job.id]
    await m2.wait(job.id)
    assert seen == [("sid-early", RESUME_PROMPT)]
    assert [j.id for j in ev2.resumed] == [job.id]
    got = store.get(job.id)
    assert got.status == "done" and got.resumes == 1
    # interrupted again: the cap stops a crash loop
    store.update(job.id, status="interrupted")
    assert await m2.resume_interrupted() == []
    got = store.get(job.id)
    assert got.status == "failed" and got.error == INTERRUPTED_ERROR
    assert ev2.finished[-1].error == INTERRUPTED_ERROR


async def test_resume_without_session_fails(tmp_path):
    _, store, _, job = await _interrupted_job(tmp_path, report_session=False)
    m2, _, ev2 = build(tmp_path, lambda *a: None)
    assert await m2.resume_interrupted() == []
    assert store.get(job.id).status == "failed" and ev2.finished[0].error == INTERRUPTED_ERROR


async def test_resume_too_old_fails(tmp_path):
    _, store, _, job = await _interrupted_job(tmp_path)
    m2, _, _ = build(tmp_path, lambda *a: None)
    assert await m2.resume_interrupted(max_age=timedelta(0)) == []
    assert store.get(job.id).status == "failed"


async def test_quiet_resume_is_silent(tmp_path):
    m, store, _ = build(tmp_path, lambda *a: None)
    job = store.create("a", "t", "d", "1", quiet=True)
    store.update(job.id, status="interrupted", sdk_session_id="s")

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
    assert store.get(a.id).status == "interrupted" and store.get(b.id).status == "done"


def test_describe_error_unwraps_groups():
    class ProcErr(Exception):
        stderr = "auth\nexpired"

    e = ExceptionGroup("unhandled errors in a TaskGroup", [ProcErr("exit 1")])
    assert describe_error(e) == "ProcErr: exit 1 (auth expired)"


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
