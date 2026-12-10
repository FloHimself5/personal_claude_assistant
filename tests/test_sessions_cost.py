from personal_claude_assistant.core.sessions import SessionStore


def test_cost_delta_from_running_total(tmp_path):
    s = SessionStore(tmp_path / "s.db")
    k = "app:x"
    assert s.cost_delta(k, "sid", 0.010) == 0.010  # first turn: whole total
    s.record_turn(k, "sid", 0.010)
    s.set_sdk_total(k, 0.010)
    d = s.cost_delta(k, "sid", 0.013)
    assert abs(d - 0.003) < 1e-9
    s.record_turn(k, "sid", d)
    s.set_sdk_total(k, 0.013)
    assert s.cost_delta(k, "new", 0.002) == 0.002  # new SDK session starts over
    assert s.cost_delta(k, "sid", 0.001) == 0.001  # total went down (reset) -> take as is
    assert abs(s.get(k).cost_usd - 0.013) < 1e-9
