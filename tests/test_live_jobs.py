"""Live sub-agent state (delegation.live), its JobManager feed and the app API /jobs endpoints + events."""

import asyncio
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI

from personal_claude_assistant.app_api.api import app_api_router
from personal_claude_assistant.app_api.devices import DeviceStore
from personal_claude_assistant.channels.app_ch import AppChannel
from personal_claude_assistant.channels.app_log import AppLog
from personal_claude_assistant.delegation.live import (
    RECENT_SECONDS,
    WAIT_APPROVAL,
    LiveJobs,
    describe_tool,
    scrub,
)
from personal_claude_assistant.delegation.manager import DelegationLimits, JobManager, RunOutcome
from personal_claude_assistant.delegation.registry import AgentSpec
from personal_claude_assistant.delegation.store import Job, JobStore

USER = "42"


class Clock:
    def __init__(self, t: float = 1_000_000.0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


def job(jid="abc123", status="queued", task="find new leads") -> Job:
    return Job(jid, "jobhunt", task, status, "app", USER, "", "", mode="search")


def test_describe_tool():
    home = str(Path.home())
    assert describe_tool("Read", {"file_path": f"{home}/x/search.md"}) == "reading search.md"
    assert describe_tool("Edit", {"file_path": "/a/leads.csv"}) == "editing leads.csv"
    assert describe_tool("WebFetch", {"url": "https://www.example.com/a?b"}) == "fetching example.com"
    got = describe_tool("WebSearch", {"query": "python jobs " * 20})
    assert got.startswith("web search: python jobs") and got.endswith("…") and len(got) <= 80
    assert describe_tool("mcp__mail__search_messages", {}) == "mail: search messages"
    assert describe_tool("Bash", {"command": f"ls {home}/secret"}) == "running ls ~/secret"
    assert describe_tool("Weird", None) == "Weird"


def test_scrub_masks_secrets_and_home():
    text = scrub(f"mail bob@example.org token=abcdef123456 at {Path.home()}/docs and /Users/someone/x")
    assert "bob@" not in text and "abcdef123456" not in text
    assert str(Path.home()) not in text and "/Users/someone" not in text and "~/docs" in text


async def test_live_state_throttle_and_finish():
    clock = Clock()
    live = LiveJobs(clock=clock, throttle=0.05)
    events: list[tuple[str, dict]] = []
    live.listeners.append(lambda t, d: events.append((t, d)))
    j = job()
    live.queued(j)
    assert [e[0] for e in events] == ["job.updated"]
    live.status(j.id, "running")
    live.tool(j.id, "Read", {"file_path": "/p/search.md"})
    live.message(j.id, "Looking at " + "x" * 300)
    assert len(events) == 1  # throttled
    await asyncio.sleep(0.1)  # trailing flush sends the latest state once
    assert len(events) == 2
    snap = events[-1][1]
    assert snap["status"] == "running" and snap["tool_calls"] == 1 and snap["turns"] == 1
    assert snap["activity"] == "reading search.md" and len(snap["text"]) == 120
    assert snap["mode"] == "search" and snap["agent"] == "jobhunt"

    clock.t += 1
    live.status(j.id, "waiting", WAIT_APPROVAL)
    got = live.get(j.id)
    assert got["needs_you"] and got["activity"] == WAIT_APPROVAL
    live.status(j.id, "running")
    assert live.get(j.id)["activity"] == "reading search.md"

    clock.t += 9
    j.status = "done"
    live.finished(j)
    assert events[-1][0] == "job.finished" and events[-1][1]["status"] == "done"
    assert events[-1][1]["elapsed"] == 10
    await asyncio.sleep(0.1)
    assert events[-1][0] == "job.finished"  # no stale update after finishing
    assert live.snapshot(active_only=True) == [] and live.snapshot()[0]["id"] == j.id
    clock.t += RECENT_SECONDS + 1
    assert live.snapshot() == []


async def test_manager_feeds_live(tmp_path):
    d = tmp_path / "proj"
    d.mkdir()
    store = JobStore(tmp_path / "state.db")

    class Events:
        async def ask_user(self, job, q, options=None):
            return "y"

        async def request_approval(self, job, tool_name, tool_input):
            seen.append(m.live.get(job.id))
            return "allow"

        async def on_finished(self, job):
            pass

        async def on_resumed(self, job):
            pass

    seen: list = []

    async def runner(job, spec, prompt, hooks):
        hooks.on_message("Starting")
        await hooks.on_tool("WebFetch", {"url": "https://example.com/x"})
        await hooks.on_tool("Read")  # old-style call without input still works
        await hooks.request_approval("Write", {})
        return RunOutcome("s", 2, 0.1)

    m = JobManager({"a": AgentSpec(name="a", path=d)}, store, DelegationLimits(), Events(), runner)
    finished: list = []
    m.live.listeners.append(lambda t, data: finished.append(data) if t == "job.finished" else None)
    j = await m.start("a", "task", "app", USER)
    await m.wait(j.id)
    assert seen[0]["status"] == "waiting" and seen[0]["activity"] == WAIT_APPROVAL
    assert seen[0]["tool_calls"] == 2 and seen[0]["text"] == "Starting"
    assert finished[0]["status"] == "done" and finished[0]["log"][0]["text"] == "fetching example.com"


# ---- app API -----------------------------------------------------------------------------------


class FakeJobs:
    def __init__(self) -> None:
        self.live = LiveJobs()
        self.cancelled: list[str] = []

    async def cancel(self, job_id: str) -> bool:
        if self.live.get(job_id) is None or not self.live.get(job_id)["active"]:
            return False
        self.cancelled.append(job_id)
        j = job(job_id, "cancelled")
        self.live.finished(j)
        return True


@pytest.fixture
def api(tmp_path):
    log = AppLog(tmp_path / "app.db")
    ch = AppChannel(log, USER)
    devices = DeviceStore(tmp_path / "app.db")
    jobs = FakeJobs()
    app = FastAPI()
    app.include_router(app_api_router(ch, devices, jobs=jobs))
    code, _ = devices.new_code(USER)
    token, _ = devices.redeem(code, "Pixel")
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")
    yield client, {"Authorization": f"Bearer {token}"}, jobs, ch
    log.close()
    devices.close()


async def test_jobs_endpoints(api):
    client, auth, jobs, ch = api
    async with client:
        assert (await client.get("/api/v1/jobs")).status_code == 401
        status = (await client.get("/api/v1/status", headers=auth)).json()
        assert status["features"]["jobs"] is True
        jobs.live.queued(job("aaa111"))
        jobs.live.queued(job("bbb222"))
        jobs.live.finished(job("bbb222", "done"))
        got = (await client.get("/api/v1/jobs?active=1", headers=auth)).json()["jobs"]
        assert [j["id"] for j in got] == ["aaa111"]
        got = (await client.get("/api/v1/jobs", headers=auth)).json()["jobs"]
        assert [j["id"] for j in got] == ["aaa111", "bbb222"]
        r = await client.post("/api/v1/jobs/aaa111/cancel", headers=auth)
        assert r.status_code == 200 and r.json()["job"]["status"] == "cancelled"
        assert jobs.cancelled == ["aaa111"]
        assert (await client.post("/api/v1/jobs/aaa111/cancel", headers=auth)).status_code == 409
        assert (await client.post("/api/v1/jobs/../cancel", headers=auth)).status_code == 404


async def test_jobs_disabled_and_broadcast(tmp_path):
    log = AppLog(tmp_path / "app.db")
    ch = AppChannel(log, USER)
    devices = DeviceStore(tmp_path / "app.db")
    app = FastAPI()
    app.include_router(app_api_router(ch, devices))
    code, _ = devices.new_code(USER)
    token, _ = devices.redeem(code, "Pixel")
    auth = {"Authorization": f"Bearer {token}"}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        assert (await c.get("/api/v1/jobs", headers=auth)).status_code == 404
        assert (await c.get("/api/v1/status", headers=auth)).json()["features"]["jobs"] is False
    q = ch.subscribe(ch.chat_id)
    ch.broadcast("job.updated", {"id": "x"})
    assert q.get_nowait() == {"type": "job.updated", "data": {"id": "x"}}
    log.close()
    devices.close()
