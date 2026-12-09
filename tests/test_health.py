import base64
import json
import logging
import stat
import urllib.parse
from datetime import UTC, date, datetime, timedelta

import httpx
from test_routines import make_ctx

from personal_claude_assistant.config import HealthConfig, Settings
from personal_claude_assistant.health import format as hf
from personal_claude_assistant.health import make_health
from personal_claude_assistant.health.models import DaySummary, Workout
from personal_claude_assistant.health.store import HealthService, HealthStore
from personal_claude_assistant.health.zepp import (
    _IV,
    _KEY,
    ZeppClient,
    parse_events,
    parse_summary,
    parse_workouts,
)
from personal_claude_assistant.routines.collectors import collect
from personal_claude_assistant.routines.compose import render_template
from personal_claude_assistant.tools.health import health_summary

EMAIL, PASSWORD = "someone@example.com", "pw-secret"


def ts(s: str) -> int:
    return int(datetime.fromisoformat(s).replace(tzinfo=UTC).timestamp())


def summary_b64(steps=8432, dp=100, lt=242, rem_stage=90, rhr=54) -> str:
    slp = {
        "st": ts("2026-03-09 23:40"),
        "ed": ts("2026-03-10 06:52"),
        "dp": dp,
        "lt": lt,
        "rhr": rhr,
        "stage": [
            {"start": 1420, "stop": 70, "mode": 4},  # wraps midnight
            {"start": 70, "stop": 160, "mode": 8},
            {"start": 160, "stop": 170, "mode": 7},
        ],
    }
    raw = {"goal": 8000, "stp": {"ttl": steps, "dis": 6120, "cal": 320}, "slp": slp}
    return base64.b64encode(json.dumps(raw).encode()).decode()


def decrypt(body: bytes) -> dict:
    from cryptography.hazmat.primitives import padding
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    dec = Cipher(algorithms.AES(_KEY), modes.CBC(_IV)).decryptor()
    raw = dec.update(body) + dec.finalize()
    unp = padding.PKCS7(128).unpadder()
    return urllib.parse.parse_qs((unp.update(raw) + unp.finalize()).decode())


class FakeZepp:
    """Records requests; zepp_ok=False makes the current login flow fail (legacy then answers)."""

    def __init__(self, zepp_ok=True, unauthorized=0):
        self.calls: list[httpx.Request] = []
        self.zepp_ok = zepp_ok
        self.unauthorized = unauthorized
        self.logins = 0

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.calls.append(req)
        host, path = req.url.host, req.url.path
        if path.endswith("/tokens"):
            if "zepp.com" in host and not self.zepp_ok:
                return httpx.Response(400, json={"error": "bad"})
            loc = "https://example.invalid/successsignin.html?access=ACC&country_code=DE"
            return httpx.Response(303, headers={"location": loc})
        if path.endswith("/client/login"):
            self.logins += 1
            return httpx.Response(
                200,
                json={
                    "token_info": {"app_token": f"APP{self.logins}", "login_token": "L", "user_id": "42"},
                    "domains": [{"host": "api-mifit-de2.huami.com"}],
                },
            )
        if req.headers.get("apptoken") and self.unauthorized:
            self.unauthorized -= 1
            return httpx.Response(401)
        if path == "/v1/data/band_data.json":
            return httpx.Response(
                200, json={"code": 1, "data": [{"date_time": "2026-03-10", "summary": summary_b64()}]}
            )
        if path == "/v1/sport/run/history.json":
            w = {"trackid": str(ts("2026-03-10 17:00")), "type": 1, "run_time": "1920", "dis": "5100"}
            return httpx.Response(200, json={"code": 1, "data": {"next": -1, "summary": [w]}})
        if path == "/users/42/events":
            if req.url.params["eventType"] == "PaiHealthInfo":
                ms = ts("2026-03-10 12:00") * 1000
                return httpx.Response(200, json={"items": [{"timestamp": ms, "totalPai": 87}]})
            return httpx.Response(404)
        return httpx.Response(404)


def make_client(tmp_path, fake, **kw) -> ZeppClient:
    return ZeppClient(
        EMAIL, PASSWORD, tmp_path / "zepp_token.json", tz=UTC, transport=httpx.MockTransport(fake), **kw
    )


# --- parsing ---------------------------------------------------------------------------------------


def test_parse_summary_steps_sleep_rem_rhr():
    d = parse_summary("2026-03-10", summary_b64())
    assert (d.steps, d.distance_m, d.kcal) == (8432, 6120, 320)
    assert (d.deep_min, d.light_min, d.rem_min, d.awake_min) == (100, 242, 90, 10)
    assert d.sleep_min == 432
    assert d.bed_ts == ts("2026-03-09 23:40") and d.resting_hr == 54


def test_parse_summary_without_sleep_and_bad_rhr():
    raw = {"stp": {"ttl": 10}, "slp": {"st": 0, "ed": 0, "dp": 0, "lt": 0, "rhr": 0}}
    d = parse_summary("2026-03-10", base64.b64encode(json.dumps(raw).encode()).decode())
    assert d.steps == 10 and d.sleep_min is None and d.resting_hr is None


def test_parse_workouts_and_events():
    w = parse_workouts([{"trackid": str(ts("2026-03-10 07:00")), "type": 9, "run_time": "600"}], UTC)
    assert w["2026-03-10"][0].kind == "cycling" and w["2026-03-10"][0].minutes == 10
    ev = parse_events("stress", [{"timestamp": ts("2026-03-10 09:00") * 1000, "avgStress": 31.6}], UTC)
    assert ev == {"2026-03-10": 32}


# --- client ----------------------------------------------------------------------------------------


async def test_login_encrypted_caches_token_and_uses_regional_host(tmp_path):
    fake = FakeZepp()
    c = make_client(tmp_path, fake)
    days = await c.fetch(date(2026, 3, 10), date(2026, 3, 10))
    tokens_req = fake.calls[0]
    assert tokens_req.url.host == "api-user-us2.zepp.com"
    assert PASSWORD.encode() not in tokens_req.content
    form = decrypt(tokens_req.content)
    assert form["emailOrPhone"] == [EMAIL] and form["password"] == [PASSWORD]
    assert form["token"] == ["access", "refresh"]
    login = urllib.parse.parse_qs(fake.calls[1].content.decode())
    assert login["code"] == ["ACC"] and login["country_code"] == ["DE"]
    band = next(r for r in fake.calls if r.url.path == "/v1/data/band_data.json")
    assert band.url.host == "api-mifit-de2.huami.com" and band.headers["apptoken"] == "APP1"
    assert band.url.params["userid"] == "42" and band.url.params["query_type"] == "summary"
    (d,) = days
    assert d.steps == 8432 and d.pai == 87 and d.workouts[0].kind == "run" and d.stress_avg is None
    tok_file = tmp_path / "zepp_token.json"
    assert stat.S_IMODE(tok_file.stat().st_mode) == 0o600
    assert PASSWORD not in tok_file.read_text() and EMAIL not in tok_file.read_text()
    assert PASSWORD not in repr(c)
    # a second client reuses the cache: no new login
    fake2 = FakeZepp()
    await make_client(tmp_path, fake2).summaries(date(2026, 3, 10), date(2026, 3, 10))
    assert fake2.logins == 0
    # another account ignores it
    fake3 = FakeZepp()
    other = ZeppClient("x@example.com", "p", tok_file, transport=httpx.MockTransport(fake3))
    await other.summaries(date(2026, 3, 10), date(2026, 3, 10))
    assert fake3.logins == 1


async def test_relogin_on_401(tmp_path):
    fake = FakeZepp(unauthorized=1)
    c = make_client(tmp_path, fake)
    days = await c.summaries(date(2026, 3, 10), date(2026, 3, 10))
    assert days and fake.logins == 2
    assert fake.calls[-1].headers["apptoken"] == "APP2"


async def test_legacy_login_fallback_and_host_override(tmp_path):
    fake = FakeZepp(zepp_ok=False)
    c = make_client(tmp_path, fake, host="api-mifit.example.invalid")
    tok = await c.login()
    legacy = next(r for r in fake.calls if r.url.host == "api-user.huami.com")
    assert legacy.url.raw_path == b"/registrations/someone%40example.com/tokens"
    assert tok.host == "api-mifit.example.invalid" and tok.app_token == "APP1"


async def test_login_failure_backs_off(tmp_path):
    def deny(req):
        return httpx.Response(401)

    c = ZeppClient(EMAIL, PASSWORD, tmp_path / "t.json", transport=httpx.MockTransport(deny))
    for _ in range(2):
        try:
            await c.login()
        except Exception as e:
            err = str(e)
    assert "recently" in err


# --- cache -----------------------------------------------------------------------------------------


class FakeProvider:
    def __init__(self):
        self.calls = []

    async def fetch(self, start, end):
        self.calls.append((start, end))
        out, d = [], start
        while d <= end:
            out.append(DaySummary(date=d.isoformat(), steps=1000 + d.day))
            d += timedelta(days=1)
        return out


async def test_service_caches_and_refreshes_recent_days(tmp_path):
    now = [datetime(2026, 3, 10, 12, tzinfo=UTC).timestamp()]
    prov = FakeProvider()
    store = HealthStore(tmp_path / "s.db")
    svc = HealthService(store, prov, tz=UTC, refresh_minutes=30, clock=lambda: now[0])
    days = await svc.days(5)
    assert [d.date for d in days][0] == "2026-03-06" and len(days) == 5
    assert prov.calls == [(date(2026, 3, 6), date(2026, 3, 10))]
    await svc.days(5)
    assert len(prov.calls) == 1
    now[0] += 3600
    await svc.days(5)
    assert prov.calls[-1] == (date(2026, 3, 9), date(2026, 3, 10))


# --- format ----------------------------------------------------------------------------------------


def test_briefing_and_evening_lines():
    d = parse_summary("2026-03-10", summary_b64())
    d.workouts = [Workout(start_ts=0, kind="run", minutes=32, distance_m=5100, avg_hr=150)]
    d.pai = 87
    assert hf.briefing_lines([d], date(2026, 3, 10), UTC) == [
        "😴 7 h 12 min (deep 1 h 40, REM 1 h 30) · 23:40–06:52 · RHR 54"
    ]
    assert hf.evening_lines([d], date(2026, 3, 10)) == [
        "👣 8,432 steps · 6.1 km · 320 kcal",
        "🏃 run 32 min 5.1 km Ø150 bpm",
        "PAI 87",
    ]
    assert hf.briefing_lines([d], date(2026, 3, 11), UTC) == []


def test_weekly_lines_compare_previous_week():
    today = date(2026, 3, 14)
    days = [
        DaySummary(date=(today - timedelta(days=i)).isoformat(), steps=s, sleep_min=m, resting_hr=r)
        for i, (s, m, r) in enumerate([(9000, 420, 54)] * 7 + [(10000, 400, 56)] * 7)
    ]
    assert hf.weekly_lines(days, today) == [
        "😴 Ø 7 h 00 min/night (+20 min vs prev. week)",
        "👣 Ø 9,000 steps/day (−10% vs prev. week)",
        "❤️ RHR Ø 54 (−2 vs prev. week)",
    ]


def test_compact_text():
    d = parse_summary("2026-03-10", summary_b64())
    txt = hf.compact([d, d, d], UTC)
    assert "2026-03-10: sleep 7 h 12 (deep 1 h 40, light 4 h 02, REM 1 h 30, awake 10m) 23:40-06:52" in txt
    assert txt.endswith("avg: sleep 7 h 12 | 8432 steps | RHR 54")
    assert hf.compact([]) == "No health data for that period."


# --- routines, tool, wiring ------------------------------------------------------------------------


class FakeHealth:
    def __init__(self, days=None, fail=False):
        self._days, self.fail, self.tz, self.asked = days or [], fail, UTC, []

    async def days(self, n):
        self.asked.append(n)
        if self.fail:
            raise RuntimeError("boom")
        return self._days


async def test_health_collector_per_kind_and_failure(tmp_path, caplog):
    d = parse_summary("2026-03-10", summary_b64())
    fake = FakeHealth([d])
    facts = await collect("briefing", make_ctx(tmp_path, health=fake, tz=UTC))
    assert facts["health"][0].startswith("😴 7 h 12 min")
    facts = await collect("evening", make_ctx(tmp_path, health=fake))
    assert facts["health"] == ["👣 8,432 steps · 6.1 km · 320 kcal"]
    await collect("weekly", make_ctx(tmp_path, health=fake))
    assert fake.asked == [2, 2, 14]
    with caplog.at_level(logging.WARNING):
        facts = await collect("briefing", make_ctx(tmp_path, health=FakeHealth(fail=True)))
    assert "health" not in facts and "health unavailable: RuntimeError" in caplog.text
    assert "health" not in await collect("briefing", make_ctx(tmp_path))
    text = render_template("briefing", {"health": ["😴 7 h"]}, datetime(2026, 3, 10, 8))
    assert "**Health**\n• 😴 7 h" in text


async def test_health_tool_clamps_and_reports_errors():
    fake = FakeHealth([DaySummary(date="2026-03-10", steps=5)])
    assert await health_summary(fake, {"days": 99}) == "2026-03-10: 5 steps"
    assert fake.asked == [30]
    await health_summary(fake, {"days": "x"})
    assert fake.asked[-1] == 1
    assert await health_summary(FakeHealth(fail=True), {}) == "Health data unavailable (RuntimeError)."


def test_make_health_needs_enabled_and_credentials(tmp_path, monkeypatch, caplog):
    s = Settings(data_dir=tmp_path, health=HealthConfig(enabled=False))
    assert make_health(s) is None
    s.health.enabled = True
    monkeypatch.delenv("ZEPP_EMAIL", raising=False)
    monkeypatch.delenv("ZEPP_PASSWORD", raising=False)
    with caplog.at_level(logging.WARNING):
        assert make_health(s) is None
    assert "ZEPP_EMAIL" in caplog.text
    monkeypatch.setenv("ZEPP_EMAIL", EMAIL)
    monkeypatch.setenv("ZEPP_PASSWORD", PASSWORD)
    svc = make_health(s, UTC)
    assert isinstance(svc, HealthService) and PASSWORD not in caplog.text
    svc.store.close()


def test_cli_check_prints_summaries(tmp_path, capsys):
    import asyncio

    from personal_claude_assistant.health.cli import check

    fake = FakeZepp()
    rc = asyncio.run(check(make_client(tmp_path, fake), 1))
    out = capsys.readouterr().out
    assert rc == 0 and "data host api-mifit-de2.huami.com" in out and PASSWORD not in out
