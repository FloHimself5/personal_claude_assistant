from datetime import UTC, datetime, timedelta
from pathlib import Path

from personal_claude_assistant.board.render import BoardData, render_board
from personal_claude_assistant.config import CreditsConfig
from personal_claude_assistant.core.interfaces import IncomingMessage
from personal_claude_assistant.core.router import Router
from personal_claude_assistant.usage.claude_code import Entry
from personal_claude_assistant.usage.credits import (
    CreditService,
    CreditStore,
    estimate,
    format_summary,
    price,
)
from personal_claude_assistant.usage.events import UsageStore
from personal_claude_assistant.usage.plan import PlanView

PRICES = CreditsConfig().prices
T0 = datetime(2026, 12, 9, 10, 0, tzinfo=UTC)


def at(minutes: int) -> float:
    return (T0 + timedelta(minutes=minutes)).timestamp()


def state(store, ts, using, wr=None, five=0.5, seven=0.2, enabled=True, period=None, window="five_hour"):
    store.record_state(
        "bot",
        overage_enabled=enabled,
        overage_status="allowed",
        is_using_overage=using,
        five_hour_util=five,
        seven_day_util=seven,
        period_resets_at=period,
        window=window if using else None,
        window_resets_at=wr,
        ts=ts,
    )


def test_intervals_mixed_states(tmp_path):
    s = CreditStore(tmp_path / "s.db")
    state(s, at(0), False)
    state(s, at(10), True, wr=at(300), five=1.0)
    state(s, at(20), True, wr=at(300), five=1.0, seven=0.3)  # still using
    state(s, at(30), False, five=0.1)  # ended
    # statusline-style: using again, but window reset comes before any later state
    s.record_state(
        "statusline",
        overage_enabled=True,
        overage_status=None,
        is_using_overage=True,
        five_hour_util=1.0,
        seven_day_util=0.1,
        period_resets_at=None,
        window="five_hour",
        window_resets_at=at(100),
        ts=at(60),
    )
    iv = s.overage_intervals(T0, T0 + timedelta(minutes=500))
    assert [(i.start, i.end, i.open) for i in iv] == [(at(10), at(30), False), (at(60), at(100), False)]
    iv2 = s.overage_intervals(T0, T0 + timedelta(minutes=70))
    assert iv2[-1].open and iv2[-1].end == at(70)
    assert s.current_state()["is_using_overage"] == 1


def test_intervals_from_a_late_start_match_the_full_history(tmp_path):
    """`overage_intervals` loads only the states from the last 'not using' one before `since`;
    the result must be what the whole history gives, for any start."""
    import random

    rng = random.Random(7)
    s = CreditStore(tmp_path / "s.db")
    minute = 0
    for i in range(300):
        minute += rng.choice([0, 0, 1, 3, 20])  # equal timestamps happen (poll and bot event)
        using = rng.random() < 0.4
        wr = at(minute + rng.choice([5, 40, 400])) if using and rng.random() < 0.7 else None
        state(s, at(minute), using, wr=wr, five=i / 1000, enabled=rng.choice([True, None]))
    end = at(minute + 30)
    full = s.overage_intervals(0.0, end)  # nothing is at or before 0, so every state is read
    assert len(full) > 20
    for _ in range(200):
        t0 = at(rng.uniform(-10, minute + 40))
        want = [
            (max(i.start, t0), i.end, i.open, i.window)
            for i in full
            if i.end > t0 and i.end >= max(i.start, t0)
        ]
        got = [(i.start, i.end, i.open, i.window) for i in s.overage_intervals(t0, end)]
        assert got == want
    # and it reads less: a start after the last 'not using' state skips everything before that state
    last_idle = max(r["ts"] for r in s._states(0.0, end) if not r["is_using_overage"])
    assert len(s._states(last_idle + 1, end)) < len(s._states(0.0, end)) / 10


def test_record_bot_raw(tmp_path):
    s = CreditStore(tmp_path / "s.db")
    raw = {
        "status": "allowed_warning",
        "resetsAt": 1796864400,
        "rateLimitType": "five_hour",
        "utilization": 1.0,
        "overageStatus": "allowed",
        "overageResetsAt": 1798761600,
        "isUsingOverage": True,
        "unifiedWindows": {
            "five_hour": {"utilization": 1.0, "resetsAt": 1796864400},
            "seven_day": {"utilization": 0.29, "resetsAt": 1797000000},
        },
        "overageEnabled": True,
    }
    assert s.record_bot(raw, ts=at(0))
    assert not s.record_bot(raw, ts=at(1))  # unchanged -> deduped
    st = s.current_state()
    assert st["window"] == "five_hour" and st["period_resets_at"] == 1798761600
    assert not s.record_bot({"foo": 1})


def test_pricing():
    m = 1_000_000
    assert price("claude-opus-5-5", {"input": m, "output": m}, PRICES) == 24
    assert price("claude-opus-5-6", {"input": m, "output": m}, PRICES) == 24
    # cache writes: 5m vs 1h
    assert price("claude-opus-5-5", {"cache_write_5m": m}, PRICES) == 5
    assert price("claude-opus-5-5", {"cache_write_1h": m}, PRICES) == 8
    # Haiku short vs long-context tier
    assert abs(price("claude-haiku-5-5", {"input": 50_000, "output": m}, PRICES) - (0.005 + 0.5)) < 1e-9
    assert abs(price("claude-haiku-5-5", {"input": 200_000, "output": m}, PRICES) - (0.1 + 2.5)) < 1e-9
    assert price("claude-sonnet-5-5-20260101", {"cache_read": m}, PRICES) == 0.1
    assert price("claude-sonnet-5-6", {"input": m, "output": m}, PRICES) == 12
    assert price("claude-unknown", {"input": 5}, PRICES) is None


def make_world(tmp_path):
    cs = CreditStore(tmp_path / "s.db")
    us = UsageStore(tmp_path / "s.db")
    state(cs, at(10), True, wr=at(300), five=1.0)
    state(cs, at(30), False)
    us.record("chat", "r1", "claude-opus-5-5", {"input_tokens": 1_000_000}, 0, ts=T0 + timedelta(minutes=15))
    us.record(
        "job",
        "r2",
        "claude-opus-5-5",
        {"input_tokens": 1_000_000},
        0,
        agent="email",
        ts=T0 + timedelta(minutes=16),
    )
    us.record(
        "chat", "r3", "claude-opus-5-5", {"input_tokens": 1_000_000}, 0, ts=T0 + timedelta(minutes=40)
    )  # outside
    us.record("chat", "r4", "mystery", {"input_tokens": 7}, 0, ts=T0 + timedelta(minutes=17))

    def e(src, minute, model="claude-sonnet-5-5", cc=0, cc1h=0):
        return Entry(T0 + timedelta(minutes=minute), "/x", src, model, 0, cc, 0, 1_000_000, cc1h)

    entries = [
        e("Claude Code (you)", 20),  # 10 usd output
        e("Claude Code (you)", 45),  # outside
        e("Jarvis", 20),  # skipped: counted via bot events
        e("agent:email", 20),  # skipped
        e("Claude Code (you)", 21, cc=1_000_000, cc1h=1_000_000),  # 10 + 4(1h)
    ]
    return cs, us, entries


def test_estimate_inside_outside_and_calibration(tmp_path):
    cs, us, entries = make_world(tmp_path)
    now = T0 + timedelta(minutes=60)
    est = estimate(cs, us, entries, PRICES, T0, now, None, rate=0.5, currency="EUR")
    assert est["by_source"]["jarvis"] == 2.0 and est["by_source"]["agents"] == 2.0
    assert est["by_source"]["claude_code"] == 12.0  # (10 + 14) * 0.5
    assert est["unpriced_tokens"] == 7
    assert est["spent_estimate"] == 16.0 and est["spent_estimate_usd"] == 32.0
    assert not est["using_now"]
    # no calibration: top-ups - spend
    cs.add_topup(10, ts=at(0))
    assert estimate(cs, us, entries, PRICES, T0, now, None, 0.5, "EUR")["remaining_estimate"] == 10 - 16
    # calibration at minute 18: only spend after it counts (cc entries at 20/21), + top-ups after it
    cs.add_calibration(8.57, "claude.ai", ts=at(18))
    cs.add_topup(1, ts=at(50))
    est = estimate(cs, us, entries, PRICES, T0, now, None, 0.5, "EUR")
    assert est["spent_estimate"] == 12.0
    assert abs(est["remaining_estimate"] - (8.57 + 1 - 12.0)) < 1e-9
    text = format_summary(est, UTC)
    assert "calibrated 10:18 09.12. at €8.57" in text and "Rate: 1 USD = 0.5000 EUR" in text


async def test_rate_cache_and_fallback(tmp_path):
    cs = CreditStore(tmp_path / "s.db")
    calls = []

    def fetch(cur):
        calls.append(cur)
        return 0.9

    svc = CreditService(cs, None, PRICES, tmp_path / "none", tmp_path, lambda c: "x", rate_fetcher=fetch)
    assert svc.rate(T0) == (0.9, False) and svc.rate(T0) == (0.9, False) and len(calls) == 1

    def boom(cur):
        raise OSError

    svc2 = CreditService(
        CreditStore(tmp_path / "t.db"),
        None,
        PRICES,
        tmp_path / "none",
        tmp_path,
        lambda c: "x",
        rate_fallback=0.8,
        rate_fetcher=boom,
    )
    assert svc2.rate(T0) == (0.8, True)
    svc2.store.set_rate("2026-01-01", "EUR", 0.95)
    svc2._next_fetch = 0
    assert svc2.rate(T0) == (0.95, False)


async def test_flip_notice_dedupe(tmp_path):
    cs = CreditStore(tmp_path / "s.db")
    svc = CreditService(cs, None, PRICES, tmp_path / "none", tmp_path, lambda c: "x", currency="USD")
    now = datetime.now(UTC)
    ts = now.timestamp()
    cs.add_topup(10, ts=ts - 3600)
    state(cs, ts - 600, False)
    assert await svc.check_notice(now) is None
    state(cs, ts - 300, True, wr=ts + 3600, five=1.0, seven=0.1)
    text = await svc.check_notice(now)
    assert text and text.startswith("Sir, the 5-hour allowance is spent") and "$10.00 left" in text
    assert await svc.check_notice(now) is None  # deduped
    state(cs, ts - 100, False)
    assert await svc.check_notice(now) == "The allowance has reset; credits are no longer in use."
    assert await svc.check_notice(now) is None


def test_poll_statusline(tmp_path):
    import json

    cs = CreditStore(tmp_path / "s.db")
    plan = tmp_path / "plan.json"
    svc = CreditService(cs, None, PRICES, plan, tmp_path, lambda c: "x")
    now = datetime.now(UTC).timestamp()
    state(cs, now - 100, False, enabled=True, period=now + 99999)
    plan.write_text(
        json.dumps({"updated_at": 5, "five_hour": {"used_percentage": 100, "resets_at": now + 600}})
    )
    assert svc.poll(now)
    assert not svc.poll(now)  # unchanged file
    st = cs.current_state()
    assert (
        st["source"] == "statusline" and st["is_using_overage"] == 1 and st["period_resets_at"] == now + 99999
    )


# --- router / board ---------------------------------------------------------------------------


class Ch:
    name = "fake"

    def __init__(self):
        self.sent = []

    async def send(self, m):
        self.sent.append(m)
        return ["1"]


async def test_credits_command(tmp_path):
    cs = CreditStore(tmp_path / "s.db")
    svc = CreditService(
        cs, None, PRICES, tmp_path / "none", tmp_path, lambda c: "x", rate_fetcher=lambda c: 0.5
    )
    ch = Ch()
    router = Router(object(), {"fake": ch}, {"fake": {"1"}}, credits=svc)

    async def say(t):
        await router.handle(IncomingMessage("fake", "c", "1", t, "m"))
        return ch.sent[-1].text

    assert "recorded" in await say("/credits add 10 first")
    assert cs.list_topups()[0]["amount_usd"] == 10
    assert "Calibrated" in await say("/credits set 8,57")
    assert cs.last_calibration()["amount"] == 8.57
    out = await say("/credits")
    assert "€8.57" in out and "Rate: 1 USD = 0.5000 EUR" in out and "In use now: no" in out
    assert "Removed top-up" in await say("/credits undo")
    assert cs.list_topups() == []
    assert "Usage" in await say("/credits add abc")


def board_data(credits):
    n = datetime(2026, 3, 10, 10, 0).astimezone()
    return BoardData(now=n, started_at=n, plan=PlanView([]), credits=credits)


def test_board_line(tmp_path):
    cs, us, entries = make_world(tmp_path)
    cs.add_topup(10, ts=at(0))
    est = estimate(cs, us, entries, PRICES, T0, T0 + timedelta(minutes=60), None, 0.5, "EUR")
    assert "💳 Credits ≈ €-6.00 left (≈ €16.00 used this period)" in render_board(board_data(est))
    est["using_now"] = True
    assert "· in use now" in render_board(board_data(est))
    assert "💳" not in render_board(board_data(None))
    empty = estimate(CreditStore(tmp_path / "e.db"), None, [], PRICES, T0, T0, None)
    assert "💳" not in render_board(board_data(empty))


def test_config_defaults():
    c = CreditsConfig()
    assert c.currency == "EUR" and c.usd_rate_fallback == 0.92 and c.prices["claude-haiku-5-5"].long_context
    assert Path


async def test_minute_poll_reads_an_unchanged_session_log_once(tmp_path, monkeypatch):
    import json

    from personal_claude_assistant.usage import claude_code

    now = datetime.now(UTC)
    ts = now.timestamp()
    row = {
        "type": "assistant",
        "timestamp": (now - timedelta(minutes=4)).isoformat(),
        "cwd": "/x",
        "requestId": "r",
        "message": {"id": "m", "model": "claude-sonnet-5-5", "usage": {"output_tokens": 1_000_000}},
    }
    projects = tmp_path / "projects"
    projects.mkdir()
    (projects / "s.jsonl").write_text(json.dumps(row) + "\n", encoding="utf-8")
    read = []
    real = claude_code._parse_file
    monkeypatch.setattr(claude_code, "_parse_file", lambda p, c: read.append(p.name) or real(p, c))

    cs = CreditStore(tmp_path / "s.db")
    cs.add_topup(100, ts=ts - 3600)
    state(cs, ts - 300, True, wr=ts + 3600, five=1.0)
    svc = CreditService(cs, None, PRICES, tmp_path / "none", projects, lambda c: "you", currency="USD")
    first = await svc.aestimate(now, fresh=True)
    assert first["by_source"]["claude_code"] == 10.0  # the log's entry is counted
    assert (await svc.aestimate(now, fresh=True))["by_source"]["claude_code"] == 10.0
    assert read == ["s.jsonl"]  # the second estimate did not parse the log again
