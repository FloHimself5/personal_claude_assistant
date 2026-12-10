"""Health privacy: retention prune, narrow tool limits, no clock times, Zepp off with provider app."""

import asyncio
from datetime import UTC, date, datetime, timedelta

import httpx

from personal_claude_assistant.config import HealthConfig, Settings
from personal_claude_assistant.doctor import build_checks
from personal_claude_assistant.health import make_health
from personal_claude_assistant.health.archive import HealthArchive, HrBucket, SleepSession
from personal_claude_assistant.health.format import briefing_lines, compact
from personal_claude_assistant.health.models import DaySummary
from personal_claude_assistant.health.store import HealthService, HealthStore
from personal_claude_assistant.health.zepp import ZeppClient
from personal_claude_assistant.tools.health import health_query, health_summary

NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)


def ts(d: date) -> int:
    return int(datetime.combine(d, datetime.min.time(), UTC).timestamp()) + 3600


class Provider:
    async def fetch(self, start, end):
        return []


def service(tmp_path, **kw):
    archive = HealthArchive(tmp_path / "h.db")
    store = HealthStore(tmp_path / "s.db")
    svc = HealthService(store, Provider(), tz=UTC, clock=lambda: NOW.timestamp(), archive=archive, **kw)
    return svc, archive, store


async def test_prune_drops_old_intraday_and_stages_keeps_days(tmp_path):
    svc, archive, store = service(tmp_path)
    today = NOW.date()
    old, mid, new = today - timedelta(days=400), today - timedelta(days=30), today - timedelta(days=1)
    archive.upsert_hr([HrBucket(ts(d), 60, 55, 70, 3) for d in (old, mid, new)], "app")
    archive.upsert_spo2([(ts(d), 97) for d in (old, mid, new)], "app")
    sess = [{"start": 1, "end": 2, "stage": "deep"}]
    archive.upsert_sleep([SleepSession(ts(d), ts(d) + 3600, sess, d.isoformat()) for d in (old, new)], "app")
    archive.upsert_day(DaySummary(date=old.isoformat(), sleep_min=400), "app")
    store.put(DaySummary(date=old.isoformat(), sleep_min=400))
    await svc.days(1)
    lo, hi = 0, 2**40
    assert [r["ts"] for r in archive.table("heart_rate_5min", lo, hi)] == [ts(mid), ts(new)]
    assert [r["ts"] for r in archive.table("spo2", lo, hi)] == [ts(mid), ts(new)]
    stages = {r["start"]: r["stages"] for r in archive.table("sleep_sessions", lo, hi)}
    assert stages[ts(old)] == "[]" and stages[ts(new)] != "[]"
    assert archive.day_rows(old.isoformat(), old.isoformat())  # summary kept
    assert not store.get_range(old.isoformat(), old.isoformat())  # cache pruned


async def test_prune_runs_once_per_day(tmp_path):
    svc, archive, _ = service(tmp_path)
    calls = []
    archive.prune = lambda a, b: calls.append(1)
    await svc.days(1)
    await svc.days(1)
    assert calls == [1]


def day() -> DaySummary:
    return DaySummary(
        date="2026-12-10", sleep_min=440, deep_min=70, rem_min=80, bed_ts=1_700_000_000,
        wake_ts=1_700_026_000, resting_hr=55, weight_kg=80.5,
    )  # fmt: skip


def test_no_clock_times_or_weight_in_text():
    for text in (briefing_lines([day()], date(2026, 12, 10), UTC)[0], compact([day()], UTC)):
        assert "7 h 20" in text and "deep 1 h 10" in text
        assert ":" not in text.split(": ", 1)[-1] or "20:" not in text
        assert "80.5" not in text and "kg" not in text
    assert "–" not in briefing_lines([day()], date(2026, 12, 10), UTC)[0]


async def test_summary_capped_at_14_days():
    seen = []

    class Svc:
        tz = UTC

        async def days(self, n):
            seen.append(n)
            return []

    await health_summary(Svc(), {"days": 30})
    assert seen == [14]


async def test_query_day_agg_limited_to_30_days(tmp_path):
    svc, archive, _ = service(tmp_path)
    archive.upsert_day(day(), "app")
    msg = await health_query(svc, {"metric": "sleep", "agg": "day", "from": "2026-09-01"})
    assert "limited to 30 days" in msg
    ok = await health_query(svc, {"metric": "sleep", "agg": "day", "from": "2026-12-01"})
    assert "limited" not in ok and "2026-12-10" in ok
    default = await health_query(svc, {"metric": "sleep"})
    assert "per week" in default and "W50" in default


def test_provider_app_builds_no_zepp_client(tmp_path, monkeypatch):
    monkeypatch.setenv("ZEPP_EMAIL", "a@example.com")
    monkeypatch.setenv("ZEPP_PASSWORD", "pw")
    s = Settings(data_dir=tmp_path, health=HealthConfig(enabled=True, provider="app"))
    svc = make_health(s, UTC)
    assert svc is not None and getattr(svc.provider, "zepp", None) is None
    auto = make_health(Settings(data_dir=tmp_path, health=HealthConfig(enabled=True, provider="auto")), UTC)
    assert auto.provider.zepp is not None


def test_doctor_warns_zepp_password_with_provider_app(tmp_path, monkeypatch):
    s = Settings(data_dir=tmp_path, health=HealthConfig(enabled=True, provider="app"))
    monkeypatch.delenv("ZEPP_PASSWORD", raising=False)
    assert "Zepp credentials" not in build_checks(s, {})
    monkeypatch.setenv("ZEPP_PASSWORD", "pw")
    checks = build_checks(s, {})
    res = asyncio.run(checks["Zepp credentials"]())
    assert not res.ok and "ZEPP_PASSWORD" in res.detail


async def test_zepp_workout_history_cached_per_day(tmp_path):
    n = []

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("registrations/tokens") or "login" in req.url.path:
            return httpx.Response(200, json={"token_info": {"app_token": "t", "user_id": "u"}})
        if "run/history" in req.url.path:
            n.append(1)
        return httpx.Response(200, json={"data": {"summary": []}})

    c = ZeppClient("a@example.com", "pw", tmp_path / "t.json", tz=UTC, transport=httpx.MockTransport(handler))
    c._get = _counting(c, n)
    await c.workouts()
    await c.workouts()
    assert len(n) == 1


def _counting(c, n):
    async def get(path, params):
        n.append(path)
        return {"data": {"summary": []}}

    return get
