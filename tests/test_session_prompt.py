"""Frozen-prompt fix, prompt order, memory in the user turn, history cap, retry after usage limit."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from fakes import FakeSDKClient
from test_memory_upkeep import NOW, answer, ws_with_notes
from test_routines import Chan, FakeAgent, make_ctx

from personal_claude_assistant.config import AgentConfig, RoutinesConfig
from personal_claude_assistant.core import agent as agent_mod
from personal_claude_assistant.core.agent import MasterAgent, SummaryError
from personal_claude_assistant.core.limits import retry_delay
from personal_claude_assistant.core.prompt import build_system_prompt, prompt_change_note
from personal_claude_assistant.core.sessions import SessionStore
from personal_claude_assistant.routines.service import RoutineService
from personal_claude_assistant.routines.store import RoutineStore
from personal_claude_assistant.usage.plan import RateLimitStore


class FakeClient(FakeSDKClient):
    """Records options and queries; the summary call (max_turns == 1) answers with a fact."""

    fail_summary = False

    async def receive_response(self):
        summary = self.options.max_turns == 1
        err = summary and FakeClient.fail_summary
        yield agent_mod.ResultMessage(
            subtype="error" if err else "success",
            duration_ms=1,
            duration_api_ms=1,
            is_error=err,
            num_turns=1,
            session_id="sid",
            total_cost_usd=0.0,
            usage={"input_tokens": 1},
            result="- fact" if summary else "ok",
        )


@pytest.fixture
def fake_sdk(monkeypatch):
    FakeClient.instances, FakeClient.fail_summary = [], False
    monkeypatch.setattr(agent_mod, "ClaudeSDKClient", FakeClient)
    return FakeClient


def make_agent(tmp_path, **kw):
    ws = tmp_path / "ws"
    (ws / "memory").mkdir(parents=True)
    (ws / "SOUL.md").write_text("soul")
    (ws / "MEMORY.md").write_text("likes tea")
    cfg = AgentConfig(workspace=ws, prompt_files=["SOUL.md", "MEMORY.md"], **kw)
    return MasterAgent(cfg, SessionStore(tmp_path / "s.db"), prompt_fragments=["FRAG"])


def test_record_turn_updates_stored_prompt(tmp_path):
    s = SessionStore(tmp_path / "s.db")
    s.record_turn("k", "sid", 0, None, "old")
    s.record_turn("k", "sid", 0, None, "new")
    assert s.get("k").system_prompt == "new"
    s.record_turn("k", "sid", 0, None, None)
    assert s.get("k").system_prompt == "new"


def test_prompt_order_static_first_and_no_memory(tmp_path):
    ws = tmp_path
    (ws / "memory").mkdir()
    (ws / "SOUL.md").write_text("soul")
    (ws / "MEMORY.md").write_text("MEMVALUE")
    (ws / f"memory/{NOW:%Y-%m-%d}.md").write_text("NOTEVALUE")
    files = ["SOUL.md", "MEMORY.md"]
    p = build_system_prompt(ws, files, ["FRAG"], NOW.date(), 2)
    assert "MEMVALUE" not in p and "NOTEVALUE" not in p
    assert p.index("You are a personal assistant") < p.index('name="SOUL.md"') < p.index("FRAG")
    full = build_system_prompt(ws, files, ["FRAG"], NOW.date(), 2, with_memory=True)
    assert full.index("FRAG") < full.index('name="MEMORY.md"') < full.index("NOTEVALUE")


def test_memory_context_keeps_only_the_newest_part_of_a_runaway_daily_note(tmp_path):
    from datetime import date

    from personal_claude_assistant.core import prompt as prompt_mod

    mem = tmp_path / "memory"
    mem.mkdir()
    lines = [f"- note {i:04d} " + "x" * 80 for i in range(400)]  # about 36k characters
    (mem / "2026-03-10.md").write_text("# 2026-03-10\n\n" + "\n".join(lines), encoding="utf-8")
    (mem / "2026-03-09.md").write_text("# 2026-03-09\n\n- short day", encoding="utf-8")
    (mem / "profile.md").write_text("p" * 30_000, encoding="utf-8")
    ctx = prompt_mod.build_memory_context(tmp_path, ["MEMORY.md"], date(2026, 3, 10), 2)
    today = ctx.split('<workspace_file name="memory/2026-03-10.md">\n', 1)[1]
    assert today.startswith("… (") and "earlier characters not shown; use `read_notes` or `recall`" in today
    assert "note 0399" in today and "note 0000" not in today  # the newest end stays, whole lines only
    assert today.splitlines()[1].startswith("- note ")
    assert len(today) < prompt_mod.MAX_DAILY_NOTE_CHARS + 200
    assert "- short day" in ctx and "p" * 30_000 in ctx  # a normal day and the profile are untouched


async def test_oneshot_prompt_has_persona_and_memory_but_no_tool_notes(tmp_path, fake_sdk):
    a = make_agent(tmp_path)
    assert await a.oneshot("p", source="routine", ref="x") == "- fact"
    opts = fake_sdk.instances[-1].options
    assert "soul" in opts.system_prompt and "likes tea" in opts.system_prompt
    assert "FRAG" not in opts.system_prompt and "ToolSearch" not in opts.system_prompt
    assert opts.tools == [] and opts.allowed_tools == [] and opts.mcp_servers == {}
    await a.run("k", "hello")  # the chat turn keeps the notes and the ToolSearch tool
    chat = fake_sdk.instances[-1].options
    assert "FRAG" in chat.system_prompt and "ToolSearch" in chat.system_prompt and "ToolSearch" in chat.tools


async def test_memory_in_first_turn_only_and_rebuild_only_on_static_change(tmp_path, fake_sdk, caplog):
    a = make_agent(tmp_path)
    await a.run("k", "hello")
    first = fake_sdk.instances[-1]
    assert "likes tea" in first.queries[0] and "likes tea" not in first.options.system_prompt
    stored = a.store.get("k").system_prompt
    (a.cfg.workspace / "MEMORY.md").write_text("likes coffee")  # as `remember` would
    caplog.set_level(logging.INFO)
    await a.run("k", "again")
    second = fake_sdk.instances[-1]
    assert "memory_context" not in second.queries[0]  # resumed session: not repeated
    assert second.options.system_prompt == stored
    assert "outdated" not in caplog.text
    a.prompt_fragments.append("NEWFRAG")  # static part changes: rebuilt once and stored
    await a.run("k", "third")
    assert "outdated" in caplog.text and "NEWFRAG" in a.store.get("k").system_prompt
    caplog.clear()
    await a.run("k", "fourth")
    assert "outdated" not in caplog.text


async def test_reset_after_max_turns_and_idle(tmp_path, fake_sdk, caplog):
    a = make_agent(tmp_path, max_turns_per_session=2, summary_min_turns=1)
    caplog.set_level(logging.INFO)
    await a.run("k", "1")
    await a.run("k", "2")
    assert a.store.get("k").turns == 2
    await a.run("k", "3")  # cap hit: summary, then a fresh session (memory block again)
    assert "fresh session for k: 2 turns (max 2)" in caplog.text
    assert a.store.get("k").turns == 1
    assert "memory_context" in fake_sdk.instances[-1].queries[0]
    assert "- fact" in next((a.cfg.workspace / "memory").glob("*.md")).read_text()
    assert "- fact" in a._memory_block(datetime.now().astimezone())
    old = (datetime.now(UTC) - timedelta(hours=4)).isoformat()
    a.store._db.execute("UPDATE sessions SET updated_at = ?", (old,))
    caplog.clear()
    await a.run("k", "4")
    assert "idle" in caplog.text and a.store.get("k").turns == 1


async def test_caps_off(tmp_path, fake_sdk):
    a = make_agent(tmp_path, max_turns_per_session=0, idle_reset_minutes=0)
    for _ in range(3):
        await a.run("k", "x")
    a.store._db.execute("UPDATE sessions SET updated_at = '2000-01-01T00:00:00+00:00'")
    assert a.reset_reason("k", datetime.now().astimezone()) is None


async def test_failed_summary_keeps_session(tmp_path, fake_sdk):
    a = make_agent(tmp_path, max_turns_per_session=1, summary_min_turns=1)
    await a.run("k", "1")
    fake_sdk.fail_summary = True
    await a.run("k", "2")  # reset attempted and failed: session kept, turn still answered
    assert a.store.get("k").turns == 2
    assert not list((a.cfg.workspace / "memory").glob("*.md"))
    with pytest.raises(SummaryError):
        await a.summarize_and_reset("k")
    assert a.store.get("k") is not None


def limited_store(tmp_path, hours=1):
    rl = RateLimitStore(tmp_path / "rl.db")
    resets = int((datetime.now(UTC) + timedelta(hours=hours)).timestamp())
    rl.record(
        SimpleNamespace(rate_limit_type="five_hour", status="rejected", utilization=1.0, resets_at=resets)
    )
    return rl


def test_retry_delay_uses_reset_time(tmp_path):
    assert retry_delay(RateLimitStore(tmp_path / "x.db")) == timedelta(minutes=30)
    assert retry_delay(None) == timedelta(minutes=30)
    d = retry_delay(limited_store(tmp_path))
    assert timedelta(minutes=61) < d <= timedelta(minutes=63)


def make_service(tmp_path, agent):
    ws = ws_with_notes(tmp_path)
    cfg = RoutinesConfig(news={"enabled": False})
    chan = Chan()
    ctx = make_ctx(tmp_path, cfg, workspace=ws)
    svc = RoutineService(cfg, RoutineStore(tmp_path / "r.db"), chan, "MAIN", ctx, agent, now_fn=lambda: NOW)
    delays: list[timedelta] = []

    async def no_sleep(d):
        delays.append(d)

    svc._sleep = no_sleep
    return svc, chan, delays


async def settle(svc):
    while svc._tasks:
        await asyncio.sleep(0)


async def test_upkeep_retries_then_posts_once(tmp_path):
    svc, chan, delays = make_service(tmp_path, FakeAgent(fail=True))
    await svc._memory_upkeep()
    await settle(svc)
    assert delays == [timedelta(minutes=30)] * 3
    assert len(chan.sent) == 1 and "Memory upkeep failed" in chan.sent[0][1]


async def test_upkeep_retry_waits_for_limit_reset_and_recovers(tmp_path):
    agent = FakeAgent(fail=True)
    agent.rate_limit_store = limited_store(tmp_path, hours=2)
    svc, chan, delays = make_service(tmp_path, agent)
    await svc._memory_upkeep()
    agent.fail, agent.text = False, answer("# Memory\n" + "- fact about the user\n" * 20)
    await settle(svc)
    assert timedelta(hours=2) < delays[0] <= timedelta(hours=2, minutes=3) and len(delays) == 1
    assert not chan.sent


async def test_user_turn_feeds_tool_watch(tmp_path, fake_sdk):
    a = make_agent(tmp_path)
    seen = []
    a.tool_watch.observe = lambda key, uses, text: seen.append((key, uses, text))
    await a.run("k", "hi", user_turn=True)
    await a.run("k", "routine note")  # not a user turn: not watched
    assert seen == [("k", [], "ok")]


async def test_memory_context_after_topic_split(tmp_path, fake_sdk):
    a = make_agent(tmp_path)
    (a.cfg.workspace / "memory" / "profile.md").write_text("# Profile\n\n- PROFILEVALUE\n")
    await a.run("k", "hello")
    q = fake_sdk.instances[-1].queries[0]
    assert "PROFILEVALUE" in q and "likes tea" not in q


async def test_summary_uses_summary_model_and_cost_delta(tmp_path, fake_sdk):
    a = make_agent(tmp_path, summary_min_turns=1, summary_model="haiku")
    await a.run("k", "1")
    a.store.record_turn("k", "sid", 0.0, None, None)
    a.store.set_sdk_total("k", 1.5)
    recorded = []

    class U:
        def record(self, source, key, model, usage, cost, **kw):
            recorded.append((source, model, cost))

    a.usage_store = U()
    orig = FakeClient.receive_response

    async def rr(self):
        async for m in orig(self):
            if self.options.max_turns == 1:
                m.total_cost_usd = 1.9
            yield m

    FakeClient.receive_response = rr
    try:
        await a.summarize_and_reset("k")
    finally:
        FakeClient.receive_response = orig
    assert fake_sdk.instances[-1].options.model == a.cfg.models["haiku"]
    assert recorded[-1][0] == "summary" and recorded[-1][1] == a.cfg.models["haiku"]
    assert abs(recorded[-1][2] - 0.4) < 1e-9


async def test_summary_model_off_uses_session_model(tmp_path, fake_sdk):
    a = make_agent(tmp_path, summary_min_turns=1, summary_model=None, model="claude-x")
    assert a._summary_model("k") == "claude-x"


async def test_a_changed_prompt_is_told_once_in_a_running_session(tmp_path, fake_sdk):
    a = make_agent(tmp_path)
    soul = a.cfg.workspace / "SOUL.md"
    soul.write_text("- Be formal,\n  always.\n- Like tea.\n")
    await a.run("k", "one")
    await a.run("k", "two")
    soul.write_text("- Be cheerful,\n  always.\n- Like tea.\n")
    await a.run("k", "three")
    await a.run("k", "four")
    first, second, third, fourth = [i.queries[0] for i in fake_sdk.instances[-4:]]
    assert not any("instructions_update" in q for q in (first, second, fourth))
    assert third.index("No longer valid:\n- Be formal,\n  always.") < third.index("- Be cheerful,\n  always.")
    assert "Like tea" not in third and third.endswith("three")
    a.reset("k")
    soul.write_text("- Be brief.\n")
    await a.run("k", "five")  # a fresh session has the new system prompt anyway
    assert "instructions_update" not in fake_sdk.instances[-1].queries[0]


def test_prompt_change_note():
    assert prompt_change_note("- a\n- b", "- a\n- b") == ""
    assert "No longer valid" not in prompt_change_note("- a", "- a\n- b")
    assert "Now valid" not in prompt_change_note("- a\n- b", "- a")
