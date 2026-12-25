import json
import time
from types import SimpleNamespace

from fastapi.testclient import TestClient
from test_dashboard import TOKEN, ctx  # noqa: F401

from personal_claude_assistant.dashboard.app import create_app
from personal_claude_assistant.usage.plan import (
    PlanFile,
    PlanWindow,
    RateLimit,
    RateLimitStore,
    combine,
    read_plan_file,
)

NOW = 1_800_000_000


def info(rtype="five_hour", status="allowed", util=None, resets=NOW + 3600):
    return SimpleNamespace(rate_limit_type=rtype, status=status, utilization=util, resets_at=resets)


def test_read_plan_file_variants(tmp_path):
    assert read_plan_file(tmp_path / "missing.json") is None
    bad = tmp_path / "bad.json"
    bad.write_text("{nope")
    assert read_plan_file(bad) is None
    bad.write_text("[]")
    assert read_plan_file(bad) is None
    bad.write_text(json.dumps({"updated_at": 5}))
    assert read_plan_file(bad) is None
    ok = tmp_path / "ok.json"
    ok.write_text(json.dumps({"updated_at": 5, "five_hour": {"used_percentage": 12.5, "resets_at": 99}}))
    pf = read_plan_file(ok)
    assert pf and pf.updated_at == 5 and pf.windows == {"five_hour": PlanWindow(12.5, 99)}


def test_store_upsert_keeps_utilization(tmp_path):
    s = RateLimitStore(tmp_path / "s.db")
    s.record(info(util=0.4))
    s.record(info(status="allowed_warning", util=None, resets=NOW + 7200))
    [r] = s.all()
    assert r.utilization == 0.4 and r.status == "allowed_warning" and r.resets_at == NOW + 7200
    s.record(info(util=0.5))
    s.record(info("seven_day"))
    assert {r.rate_limit_type: r.utilization for r in s.all()} == {"five_hour": 0.5, "seven_day": None}


def rl(rtype="five_hour", status="allowed", util=None, resets=NOW + 3600, age=0):
    from datetime import UTC, datetime

    ts = datetime.fromtimestamp(NOW - age, UTC).isoformat()
    return RateLimit(rtype, status, util, resets, ts)


def test_combine_fresh_file():
    pf = PlanFile(
        NOW - 60, {"five_hour": PlanWindow(42, NOW + 3600), "seven_day": PlanWindow(10, NOW + 99999)}
    )
    v = combine(pf, [rl(util=None)], NOW)
    assert [w.percent for w in v.windows] == [42, 10]
    assert v.windows[0].source == "status line" and v.windows[0].as_of == NOW - 60
    assert not v.windows[0].stale_window and v.warnings == []


def test_combine_stale_window_rollover():
    pf = PlanFile(NOW - 600, {"five_hour": PlanWindow(90, NOW - 100)})
    v = combine(pf, [rl(resets=NOW + 18000)], NOW)
    w = v.windows[0]
    assert w.stale_window and w.percent is None and w.resets_at == NOW + 18000


def test_combine_utilization_from_event():
    pf = PlanFile(NOW - 600, {"five_hour": PlanWindow(30, NOW + 3600)})
    w = combine(pf, [rl(util=0.55, age=10)], NOW).windows[0]
    assert round(w.percent) == 55 and w.source == "bot"
    older = combine(pf, [rl(util=0.55, age=9000)], NOW).windows[0]
    assert older.percent == 30
    assert round(combine(None, [rl(util=0.2)], NOW).windows[0].percent) == 20


def test_combine_warnings():
    lim = [
        rl("seven_day_opus", "allowed_warning", 0.9),
        rl("overage", "rejected"),
        rl("five_hour", "allowed"),
        rl("seven_day", "rejected", resets=NOW - 5),
    ]
    assert combine(None, lim, NOW).warnings == [
        "7-day Opus: approaching limit (90%)",
        "overage: limit reached",
    ]


def _write(c, five=42.0):
    f = c.settings.dashboard.plan_usage_file
    resets = int(time.time()) + 3600
    f.write_text(
        json.dumps(
            {
                "updated_at": int(time.time()) - 180,
                "five_hour": {"used_percentage": five, "resets_at": resets},
            }
        )
    )


def test_panel_and_glance(ctx, tmp_path):  # noqa: F811
    ctx.settings.dashboard.plan_usage_file = tmp_path / "plan.json"
    ctx.rate_limits = RateLimitStore(tmp_path / "state.db")
    with TestClient(create_app(ctx)) as c:
        c.get("/login", params={"token": TOKEN})
        assert "No plan usage yet" in c.get("/panel/plan").text
        _write(ctx, 95.0)
        ctx.rate_limits.record(info("seven_day_opus", "allowed_warning", 0.85, resets=time.time() + 3600))
        html = c.get("/panel/plan").text
        assert "95%" in html and "3 min ago" in html and "status line" in html
        assert "meter thick bad" in html and "7-day Opus: approaching limit" in html
        assert "Plan 5h" in c.get("/panel/glance").text and "95%" in c.get("/panel/glance").text
