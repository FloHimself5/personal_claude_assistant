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
