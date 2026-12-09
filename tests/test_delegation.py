import asyncio
import json
from datetime import UTC, datetime, timedelta

import pytest

from personal_claude_assistant.delegation.manager import (
    DelegationError,
    DelegationLimits,
    JobManager,
    RunOutcome,
)
from personal_claude_assistant.delegation.registry import AgentSpec, load_registry, resolve_mcp_servers
from personal_claude_assistant.delegation.store import JobStore


def make_folder(tmp_path, name="proj"):
    d = tmp_path / name
    d.mkdir()
    return d


def test_registry_load_and_missing(tmp_path):
    assert load_registry(tmp_path / "nope.yaml") == {}
    d = make_folder(tmp_path)
    f = tmp_path / "agents.yaml"
    f.write_text(f"agents:\n  a:\n    path: {d}\n    description: x\n    mcp_servers: [s1]\n")
    reg = load_registry(f)
    assert reg["a"].name == "a" and reg["a"].path == d and reg["a"].skills == []
    assert reg["a"].changes_things is True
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
        self.answer = "yes"
        self.seen_status = None
        self.store = None

    async def ask_user(self, job, question):
        self.seen_status = self.store.get(job.id).status
        return self.answer

    async def request_approval(self, job, tool_name, tool_input):
        return True

    async def on_finished(self, job):
        self.finished.append(job)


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
    assert len(got.summary) == 1500 and got.input_tokens == 100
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
    spec = AgentSpec(name="a", path=d, tools=["Read"], allowed_tools=["Read"], model="haiku")
    job = store.create("a", "t", "d", "1")
    opts = m._build_options(job, spec, hooks=None)
    assert opts.strict_mcp_config and opts.setting_sources == ["project", "local"]
    assert opts.allowed_tools == ["Read", "mcp__assistant__ask_user"]
    assert "assistant" in opts.mcp_servers and opts.skills == [] and opts.cwd == str(d)
    assert opts.max_turns == 40 and opts.max_budget_usd == 1.0
