"""Runs the real MasterAgent turn path with a fake SDK client.

Regression: the usage/rate-limit helpers must live on MasterAgent, not on the AgentRunner protocol.
"""

from claude_agent_sdk import RateLimitEvent, RateLimitInfo, ResultMessage
from fakes import FakeSDKClient

import personal_claude_assistant.core.agent as agent_mod
from personal_claude_assistant.config import AgentConfig
from personal_claude_assistant.core.agent import MasterAgent
from personal_claude_assistant.core.sessions import SessionStore
from personal_claude_assistant.usage.events import UsageStore
from personal_claude_assistant.usage.plan import RateLimitStore


def _messages():
    yield RateLimitEvent(
        rate_limit_info=RateLimitInfo(status="allowed", resets_at=2_000_000_000, rate_limit_type="five_hour"),
        uuid="u1",
        session_id="sid-1",
    )
    yield ResultMessage(
        subtype="success",
        duration_ms=10,
        duration_api_ms=8,
        is_error=False,
        num_turns=1,
        session_id="sid-1",
        total_cost_usd=0.001,
        usage={"input_tokens": 5, "cache_read_input_tokens": 100, "output_tokens": 7},
        result="hello",
    )


class FakeClient(FakeSDKClient):
    async def receive_response(self):
        for m in _messages():
            yield m


async def test_run_records_usage_and_rate_limits(tmp_path, monkeypatch):
    monkeypatch.setattr(agent_mod, "ClaudeSDKClient", FakeClient)
    db = tmp_path / "state.db"
    usage, limits = UsageStore(db), RateLimitStore(db)
    agent = MasterAgent(
        AgentConfig(workspace=tmp_path / "ws"),
        SessionStore(db),
        usage_store=usage,
        rate_limit_store=limits,
    )

    reply = await agent.run("discord:1", "hi")

    assert not reply.is_error and reply.text == "hello"
    assert len(usage.recent(10)) == 1
    assert [r.rate_limit_type for r in limits.all()] == ["five_hour"]


async def test_frozen_prompt_rebuilt_when_fragments_change(tmp_path, monkeypatch):
    seen: list[str] = []

    class Capture(FakeClient):
        def __init__(self, options=None):
            super().__init__(options)
            seen.append(options.system_prompt)

    monkeypatch.setattr(agent_mod, "ClaudeSDKClient", Capture)
    db = tmp_path / "state.db"
    store = SessionStore(db)
    agent = MasterAgent(AgentConfig(workspace=tmp_path / "ws"), store, ["Agents: email"])
    await agent.run("discord:1", "hi")
    await agent.run("discord:1", "again")
    assert seen[0] == seen[1]  # frozen while config is unchanged

    agent2 = MasterAgent(AgentConfig(workspace=tmp_path / "ws"), store, ["Agents: email, jobs"])
    await agent2.run("discord:1", "now?")
    assert "Agents: email, jobs" in seen[2]
    assert store.get("discord:1").system_prompt == seen[2]


class _Reached:
    def __init__(self):
        self.seen: set[str] = set()

    def reached(self):
        return True

    def once(self, key):
        new = key not in self.seen
        self.seen.add(key)
        return new

    def notice(self):
        return "Daily budget reached."


async def test_budget_notice_once_per_chat_and_slot_held_during_turn(tmp_path, monkeypatch):
    from personal_claude_assistant.core.limits import RunSlots

    slots = RunSlots(tmp_path / "root", max_concurrent=1)
    busy: list[bool] = []

    class Probe(FakeClient):
        async def query(self, prompt):
            busy.append(slots.try_acquire() is None)  # our own turn holds the only slot

    monkeypatch.setattr(agent_mod, "ClaudeSDKClient", Probe)
    db = tmp_path / "state.db"
    agent = MasterAgent(
        AgentConfig(workspace=tmp_path / "ws"), SessionStore(db), run_slots=slots, budget=_Reached()
    )
    first = await agent.run("discord:1", "hi", user_turn=True)
    second = await agent.run("discord:1", "again", user_turn=True)
    routine = await agent.run("routine:1", "x")
    assert first.text.endswith("_Daily budget reached._") and first.text.startswith("hello")
    assert second.text == "hello" and routine.text == "hello"
    assert busy == [True, True, True]
    free = slots.try_acquire()
    assert free is not None
    free.release()


async def test_missing_claude_session_starts_a_fresh_one(tmp_path, monkeypatch):
    """After a move to another machine the stored session id points nowhere: retry with a fresh session."""
    from claude_agent_sdk import ProcessError

    resumes: list[str | None] = []

    class Moved(FakeClient):
        def __init__(self, options=None):
            super().__init__(options)
            resumes.append(options.resume)

        async def receive_response(self):
            if self.options.resume:
                raise RuntimeError(
                    "Claude Code returned an error result: No conversation found with session ID: x"
                ) from (ProcessError("Command failed with exit code 1", exit_code=1))
            async for m in super().receive_response():
                yield m

    monkeypatch.setattr(agent_mod, "ClaudeSDKClient", Moved)
    db = tmp_path / "state.db"
    store = SessionStore(db)
    agent = MasterAgent(AgentConfig(workspace=tmp_path / "ws"), store)
    first = await agent.run("discord:1", "hi")  # records sdk session "sid-1"
    assert not first.is_error and store.get("discord:1").sdk_session_id == "sid-1"

    reply = await agent.run("discord:1", "again")  # resumes "sid-1": gone -> fresh session

    assert not reply.is_error and reply.text == "hello"
    assert resumes == [None, "sid-1", None]
    assert store.get("discord:1").sdk_session_id == "sid-1"  # the new session was recorded


def test_session_gone_walks_the_exception_chain():
    from personal_claude_assistant.core.agent import session_gone

    inner = RuntimeError("Error: No conversation found with session ID: abc")
    try:
        raise ValueError("wrapper") from inner
    except ValueError as outer:
        assert session_gone(outer)
    assert not session_gone(RuntimeError("something else"))
    assert not session_gone(None)
