import sqlite3
from datetime import UTC, datetime, timedelta

import pytest

from personal_claude_assistant.config import AgentConfig
from personal_claude_assistant.core.agent import MasterAgent
from personal_claude_assistant.core.sessions import SessionStore


def test_upsert_and_accumulate(tmp_path):
    s = SessionStore(tmp_path / "sub" / "state.db")
    assert s.get("a") is None
    s.record_turn("a", "sid1", 0.5)
    first = s.get("a")
    s.record_turn("a", "sid2", None)
    s.record_turn("a", "sid2", 0.25)
    info = s.get("a")
    assert info.sdk_session_id == "sid2"
    assert info.turns == 3
    assert abs(info.cost_usd - 0.75) < 1e-9
    assert info.created_at == first.created_at
    s.close()


def test_reset(tmp_path):
    s = SessionStore(tmp_path / "state.db")
    s.record_turn("a", "x", 1.0)
    s.record_turn("b", "y", 1.0)
    s.reset("a")
    assert s.get("a") is None
    assert s.get("b") is not None
    s.close()


def test_persistence_across_reopen(tmp_path):
    p = tmp_path / "state.db"
    s = SessionStore(p)
    s.record_turn("a", "sid", 0.1)
    s.close()
    info = SessionStore(p).get("a")
    assert info and info.sdk_session_id == "sid" and info.turns == 1


def test_status_text(tmp_path):
    agent = MasterAgent(AgentConfig(workspace=tmp_path / "ws"), SessionStore(tmp_path / "s.db"))
    text = agent.status("k")
    assert "session: new" in text and "turns: 0" in text and "started" not in text
    agent.store.record_turn("k", "abcdef123456", 0.123)
    text = agent.status("k")
    assert "session: abcdef12" in text
    assert "turns: 1" in text
    assert "$0.123 " not in text and "(API-equivalent): $0.123" in text
    assert "started " in text
    agent.reset("k")
    assert "session: new" in agent.status("k")


def test_usage_and_prompt_stored_once(tmp_path):
    s = SessionStore(tmp_path / "s.db")
    u = {
        "input_tokens": 10,
        "cache_creation_input_tokens": 90,
        "cache_read_input_tokens": 400,
        "output_tokens": 7,
    }
    s.record_turn("a", "x", 0.1, u, "PROMPT1")
    s.record_turn(
        "a", "x", 0.1, {"input_tokens": 5, "cache_read_input_tokens": 100, "output_tokens": 3}, "PROMPT2"
    )
    i = s.get("a")
    assert i.system_prompt == "PROMPT2"  # a rebuilt prompt replaces the stored one
    assert i.input_tokens == 500 + 105 and i.cache_read_tokens == 500 and i.output_tokens == 10
    assert i.last_input_tokens == 105


def test_chat_model_survives_reset(tmp_path):
    s = SessionStore(tmp_path / "s.db")
    assert s.get_model("a") is None
    s.set_model("a", "m1")
    s.record_turn("a", "x", 0)
    s.reset("a")
    assert s.get_model("a") == "m1"
    s.set_model("a", None)
    assert s.get_model("a") is None


def test_migrates_old_schema(tmp_path):
    p = tmp_path / "state.db"
    db = sqlite3.connect(p)
    db.execute(
        "CREATE TABLE sessions (session_key TEXT PRIMARY KEY, sdk_session_id TEXT, cost_usd REAL NOT NULL "
        "DEFAULT 0, turns INTEGER NOT NULL DEFAULT 0, created_at TEXT, updated_at TEXT)"
    )
    db.execute("INSERT INTO sessions VALUES ('a', 'sid', 1.5, 2, '2026-01-01T00:00:00+00:00', 'x')")
    db.commit()
    db.close()
    s = SessionStore(p)
    i = s.get("a")
    assert i.turns == 2 and i.system_prompt is None and i.input_tokens == 0
    s.record_turn("a", "sid", 0.5, {"input_tokens": 3}, "P")
    assert s.get("a").system_prompt == "P" and s.get("a").input_tokens == 3


def make_agent(tmp_path, **kw):
    return MasterAgent(AgentConfig(workspace=tmp_path / "ws", **kw), SessionStore(tmp_path / "s.db"))


def test_set_model(tmp_path):
    a = make_agent(tmp_path)
    assert a.set_model("k", "sonnet") == "claude-sonnet-5-5"
    assert a.current_model("k") == "claude-sonnet-5-5"
    a.set_model("k", "default")
    assert a.current_model("k") == "default"
    with pytest.raises(ValueError, match="haiku"):
        a.set_model("k", "nope")


def test_options_tools_and_frozen_prompt(tmp_path):
    a = make_agent(tmp_path)
    o = a._options(None, "P", None)
    assert o.max_buffer_size == 20 * 1024 * 1024
    assert o.tools == ["ToolSearch"]  # tool search on by default
    assert "mcp__web__search" in o.allowed_tools
    assert "mcp__memory__remember" in o.allowed_tools
    assert o.hooks is None and o.strict_mcp_config
    b = make_agent(tmp_path, builtin_tools=["Read"])
    assert b._options(None, "P", None).hooks


def test_needs_daily_reset_boundaries(tmp_path):
    a = make_agent(tmp_path, daily_reset_hour=4)
    assert not a.needs_daily_reset("k", datetime.now().astimezone())  # no session
    a.store.record_turn("k", "s", 0)
    created = datetime.fromisoformat(a.store.get("k").created_at)
    assert not a.needs_daily_reset("k", created)
    assert a.needs_daily_reset("k", created + timedelta(days=2))
    a.cfg.daily_reset_hour = None
    assert not a.needs_daily_reset("k", created + timedelta(days=2))


def test_needs_daily_reset_around_boundary(tmp_path):
    a = make_agent(tmp_path, daily_reset_hour=4)
    a.store.record_turn("k", "s", 0)
    # Naive local times: .astimezone() picks the offset valid on that date (not today's), so the
    # test holds in any time zone and across DST changes.
    base = datetime(2026, 3, 10, 12, 0).astimezone()
    a.store._db.execute("UPDATE sessions SET created_at = ?", (base.astimezone(UTC).isoformat(),))
    assert not a.needs_daily_reset("k", datetime(2026, 3, 11, 3, 59).astimezone())  # before next 04:00
    assert a.needs_daily_reset("k", datetime(2026, 3, 11, 4, 1).astimezone())


async def test_short_conversation_resets_without_summary_call(tmp_path):
    from personal_claude_assistant.config import AgentConfig
    from personal_claude_assistant.core.agent import MasterAgent
    from personal_claude_assistant.core.sessions import SessionStore

    store = SessionStore(tmp_path / "s.db")
    agent = MasterAgent(AgentConfig(workspace=tmp_path / "ws", summary_min_turns=3), store)
    store.record_turn("k", "sid-1", 0.001, None, "prompt")
    store.record_turn("k", "sid-1", 0.001, None, None)
    assert await agent.summarize_and_reset("k") is None  # 2 turns < 3: no Claude call
    assert store.get("k") is None
    assert not (tmp_path / "ws" / "memory").exists()
