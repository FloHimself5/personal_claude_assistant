from datetime import UTC, datetime, timedelta, timezone

from personal_claude_assistant.delegation.manager import DelegationLimits, JobManager, RunOutcome
from personal_claude_assistant.delegation.registry import AgentSpec
from personal_claude_assistant.delegation.store import JobStore
from personal_claude_assistant.usage.events import UsageStore

USAGE = {
    "input_tokens": 10,
    "cache_creation_input_tokens": 20,
    "cache_read_input_tokens": 30,
    "output_tokens": 5,
    "server_tool_use": {"web_search_requests": 2},
}


def test_record_and_missing_keys(tmp_path):
    s = UsageStore(tmp_path / "s.db")
    s.record("jarvis", "k", "m1", USAGE, 0.5)
    s.record("summary", "k", None, None, None)
    s.record("agent", "j", "m2", {"output_tokens": 3}, 0.1, agent="a")
    rows = {r["source"]: r for r in s.recent()}
    assert rows["jarvis"]["cache_creation_tokens"] == 20 and rows["jarvis"]["web_search_requests"] == 2
    assert rows["summary"]["input_tokens"] == 0 and rows["summary"]["cost_usd"] == 0
    assert rows["agent"]["agent"] == "a" and rows["agent"]["input_tokens"] == 0
    assert s.recent(1)[0]["source"] == "agent"


def test_daily_local_dates_totals_and_models(tmp_path):
    s = UsageStore(tmp_path / "s.db")
    tz = timezone(timedelta(hours=2))
    now = datetime.now(tz)
    today = now.replace(hour=12, minute=0, second=0, microsecond=0)
    late = (today - timedelta(days=1)).replace(hour=23, minute=30)  # local yesterday, UTC same day
    early = today.replace(hour=0, minute=30)  # local today, UTC yesterday
    s.record("jarvis", "k", "m1", USAGE, 1.0, ts=late)
    s.record("jarvis", "k", "m1", USAGE, 1.0, ts=early)
    s.record("agent", "j", "m2", {"output_tokens": 7}, 0.5, ts=early)
    d = s.daily(7, tz)
    got = [(r["date"], r["source"], r["runs"]) for r in d]
    assert got == [
        (late.date().isoformat(), "jarvis", 1),
        (today.date().isoformat(), "agent", 1),
        (today.date().isoformat(), "jarvis", 1),
    ]
    t = s.totals_since(datetime.now(UTC) - timedelta(days=3))
    assert t["runs"] == 3 and t["output_tokens"] == 17 and t["cost_usd"] == 2.5
    assert s.totals_since(datetime.now(UTC) + timedelta(days=1))["runs"] == 0
    bm = s.by_model(datetime.now(UTC) - timedelta(days=3))
    assert [(m["model"], m["runs"]) for m in bm] == [("m1", 2), ("m2", 1)]


async def test_job_manager_records_event(tmp_path):
    class Ev:
        async def ask_user(self, job, q):
            return ""

        async def request_approval(self, job, t, i):
            return "allow"

        async def on_finished(self, job):
            pass

    async def runner(job, spec, prompt, hooks):
        return RunOutcome("sid", 1, 0.2, usage=USAGE)

    d = tmp_path / "a"
    d.mkdir()
    us = UsageStore(tmp_path / "state.db")
    m = JobManager(
        {"a": AgentSpec(name="a", path=d, model="mx")},
        JobStore(tmp_path / "state.db"),
        DelegationLimits(1, 5, 1.0, 10.0),
        Ev(),
        runner,
        usage_store=us,
    )
    job = await m.start("a", "hi", "discord", "1")
    await m.wait(job.id)
    (e,) = us.recent()
    assert (e["source"], e["ref"], e["agent"], e["model"], e["cost_usd"]) == ("agent", job.id, "a", "mx", 0.2)
    assert e["cache_read_tokens"] == 30
