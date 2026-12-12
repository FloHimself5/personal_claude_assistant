"""Long-term health archive, companion-app Health Connect sync (POST /api/v1/health), app/auto providers,
health_query aggregation, export into the library, dashboard trend page, notification importance."""

import csv
import io
import json
from datetime import date, datetime

import httpx
import pytest
from fakes import Clock
from fastapi import FastAPI

from personal_claude_assistant.app_api.api import app_api_router
from personal_claude_assistant.app_api.devices import DeviceStore
from personal_claude_assistant.channels.app_ch import AppChannel, importance
from personal_claude_assistant.channels.app_log import AppLog
from personal_claude_assistant.config import HealthConfig, Settings
from personal_claude_assistant.health import make_health, zepp_of
from personal_claude_assistant.health.app import (
    AppHealthProvider,
    AutoProvider,
    HealthIngest,
    PayloadError,
    parse_upload,
)
from personal_claude_assistant.health.archive import ArchivingProvider, HealthArchive, HrBucket, downsample_hr
from personal_claude_assistant.health.export import export_to_library
from personal_claude_assistant.health.models import DaySummary, Workout
from personal_claude_assistant.health.query import (
    aggregate,
    daily_values,
    export_csv,
    export_json,
    query_text,
)
from personal_claude_assistant.health.store import HealthService, HealthStore
from personal_claude_assistant.library.store import LibraryStore


def ts(s: str) -> int:
    return int(datetime.fromisoformat(s).timestamp())


@pytest.fixture
def clock():
    return Clock(1_800_000_000.0)


@pytest.fixture
def archive(tmp_path, clock):
    a = HealthArchive(tmp_path / "health" / "health.db", clock=clock)
    yield a
    a.close()


def app_day(d="2026-12-09", **kw) -> dict:
    day = {
        "date": d,
        "steps": 8432,
        "active_kcal": 320.4,
        "resting_hr": 54,
        "avg_hr": 71,
        "max_hr": 150,
        "spo2_avg": 96.6,
        "weight_kg": 72.35,
        "sleep": {
            "total_min": 430,
            "deep_min": 80,
            "rem_min": 95,
            "light_min": 230,
            "awake_min": 25,
            "start": ts(f"{d}T00:10:00"),
            "end": ts(f"{d}T07:30:00"),
        },  # fmt: skip
        "exercises": [
            {
                "start": ts(f"{d}T18:00:00"),
                "end": ts(f"{d}T18:45:00"),
                "type": "running",
                "kcal": 400,
                "distance_m": 7000,
                "avg_hr": 150,
            }
        ],  # fmt: skip
    }
    day.update(kw)
    return day


# ---- archive -----------------------------------------------------------------------------------


def test_upsert_day_is_idempotent_and_replaces(archive, clock):
    day = parse_upload({"days": [app_day()]}).days[0]
    archive.upsert_day(day, "app")
    archive.upsert_day(day, "app")
    rows = archive.day_rows("2026-12-01", "2026-12-31", "app")
    assert len(rows) == 1 and rows[0]["steps"] == 8432 and rows[0]["exercise_min"] == 45
    day.steps, day.workouts = 9000, []
    clock.t += 10
    archive.upsert_day(day, "app")
    (row,) = archive.day_rows("2026-12-01", "2026-12-31", "app")
    assert row["steps"] == 9000 and row["exercise_min"] == 0 and row["updated_at"] == clock.t
    assert archive.last_update("app") == clock.t and archive.last_update("zepp") is None


def test_day_rows_prefer_app_over_zepp_and_summaries_roundtrip(archive):
    archive.upsert_day(DaySummary(date="2026-12-08", steps=100, sleep_min=400, bed_ts=1, wake_ts=2), "zepp")
    archive.upsert_day(DaySummary(date="2026-12-09", steps=200), "zepp")
    archive.upsert_days(parse_upload({"days": [app_day()]}).days, "app")
    rows = archive.day_rows("2026-12-01", "2026-12-31")
    assert [(r["date"], r["source"]) for r in rows] == [("2026-12-08", "zepp"), ("2026-12-09", "app")]
    (s,) = archive.summaries("2026-12-09", "2026-12-09", "app")
    assert s.steps == 8432 and s.kcal == 320 and s.spo2 == 97 and s.weight_kg == pytest.approx(72.35)
    assert s.workouts == [Workout(ts("2026-12-09T18:00:00"), "running", 45, 7000, 400, 150)]
    assert s.sleep_min == 430 and s.deep_min == 80
    # zepp days also leave a sleep session behind
    assert len(archive.table("sleep_sessions", 0, 10)) == 1


def test_downsample_hr_buckets():
    t0 = 1_800_000_000 // 300 * 300
    samples = [(t0 + 10, 60), (t0 + 100, 70), (t0 + 299, 80), (t0 + 300, 100), (t0 + 900, 50)]
    out = downsample_hr(samples)
    assert out == [
        HrBucket(t0, 70.0, 60, 80, 3),
        HrBucket(t0 + 300, 100.0, 100, 100, 1),
        HrBucket(t0 + 900, 50.0, 50, 50, 1),
    ]


def test_hr_and_spo2_upserts_are_idempotent(archive):
    b = [HrBucket(1_800_000_000, 60.0, 55, 70, 5)]
    archive.upsert_hr(b, "app")
    archive.upsert_hr([HrBucket(1_800_000_000, 62.0, 55, 75, 6)], "app")
    archive.upsert_spo2([(1_800_000_000, 97.0), (1_800_000_000, 96.0)], "app")
    hr = archive.table("heart_rate_5min", 0, 2_000_000_000)
    assert len(hr) == 1 and hr[0]["avg"] == 62.0
    assert [r["value"] for r in archive.table("spo2", 0, 2_000_000_000)] == [96.0]


# ---- payload + ingest ----------------------------------------------------------------------------


def test_parse_upload_validates():
    up = parse_upload(
        {
            "days": [app_day()],
            "sleep_sessions": [
                {"start": 10, "end": 20, "stages": [{"start": 10, "end": 15, "stage": "deep"}]}
            ],
            "heart_rate_5min": [{"ts": 1_800_000_123, "avg": 61.26, "min": 50, "max": 80}],
            "heart_rate": [{"ts": 1_800_000_000, "bpm": 70}, {"ts": 1_800_000_010, "bpm": 72}],
            "spo2": [{"ts": 1_800_000_000, "value": 97}],
        }
    )
    assert up.hr[0].ts % 300 == 0 and up.hr[0].avg == 61.3 and len(up.hr) == 2 and up.hr[1].n == 2
    assert up.sleep[0].stages == [{"start": 10, "end": 15, "stage": "deep"}]
    for bad in (
        {},
        {"days": "x"},
        {"days": [{"date": "2026-13-01"}]},
        {"days": [app_day(steps=-1)]},
        {"days": [app_day(resting_hr=True)]},
        {"days": [app_day()] * 32},
        {"spo2": [{"ts": 1}]},
        {"heart_rate_5min": [{"ts": 1, "avg": 500}]},
        [1],
    ):
        with pytest.raises(PayloadError):
            parse_upload(bad)


async def test_ingest_invalidates_cache_and_app_provider_serves(tmp_path, archive, clock):
    store = HealthStore(tmp_path / "state.db")
    svc = HealthService(store, AppHealthProvider(archive), clock=clock, archive=archive)
    today = svc.today().isoformat()
    assert await svc.days(1) == []  # placeholder row cached
    counts = HealthIngest(archive, store).ingest(parse_upload({"days": [app_day(today)]}))
    assert counts == {"days": 1, "sleep_sessions": 0, "heart_rate_5min": 0, "spo2": 0}
    (d,) = await svc.days(1)
    assert d.date == today and d.steps == 8432 and d.resting_hr == 54
    store.close()


class FakeZepp:
    def __init__(self, days):
        self.days = days
        self.calls = []

    async def fetch(self, start, end):
        self.calls.append((start, end))
        return [d for d in self.days if start.isoformat() <= d.date <= end.isoformat()]

    async def summaries(self, start, end):
        return []


async def test_auto_prefers_fresh_app_data_else_zepp(archive, clock):
    zepp = FakeZepp([DaySummary(date="2026-12-08", steps=1), DaySummary(date="2026-12-09", steps=2)])
    wrapped = ArchivingProvider(zepp, archive)
    auto = AutoProvider(archive, wrapped, fresh_hours=36, clock=clock)
    archive.upsert_days(parse_upload({"days": [app_day("2026-12-09")]}).days, "app")
    got = {d.date: d.steps for d in await auto.fetch(date(2026, 12, 8), date(2026, 12, 9))}
    assert got == {"2026-12-08": 1, "2026-12-09": 8432}  # app wins, zepp fills the gap
    assert zepp.calls[-1] == (date(2026, 12, 8), date(2026, 12, 9))
    clock.t += 37 * 3600  # app data stale → zepp
    got = {d.date: d.steps for d in await auto.fetch(date(2026, 12, 8), date(2026, 12, 9))}
    assert got == {"2026-12-08": 1, "2026-12-09": 2}
    # the zepp days were archived too
    assert [r["steps"] for r in archive.day_rows("2026-12-08", "2026-12-09", "zepp")] == [1, 2]
    assert zepp_of(HealthService(None, auto)) is zepp  # type: ignore[arg-type]


def test_make_health_providers(tmp_path, monkeypatch):
    monkeypatch.delenv("ZEPP_EMAIL", raising=False)
    monkeypatch.delenv("ZEPP_PASSWORD", raising=False)
    s = Settings(data_dir=tmp_path, health=HealthConfig(enabled=True, provider="app"))
    svc = make_health(s)
    assert (
        isinstance(svc.provider, AppHealthProvider) and svc.archive.path == tmp_path / "health" / "health.db"
    )
    assert zepp_of(svc) is None
    svc.store.close()
    s.health.provider = "auto"
    svc = make_health(s)
    assert isinstance(svc.provider, AutoProvider) and svc.provider.zepp is None
    svc.store.close()


# ---- query + export ------------------------------------------------------------------------------


def _fill(archive):
    days = []
    for i, d in enumerate(["2026-09-01", "2026-09-02", "2026-09-08", "2026-10-05", "2026-10-06"]):
        days.append(DaySummary(date=d, sleep_min=400 + i * 10, steps=1000 * (i + 1), resting_hr=60 - i))
    archive.upsert_days(days, "zepp")


def test_query_aggregation(archive):
    _fill(archive)
    vals = daily_values(archive, "sleep", date(2026, 9, 1), date(2026, 10, 31))
    assert vals["2026-09-01"] == 400
    months = aggregate(vals, "month")
    assert [(p.key, p.avg, p.n) for p in months] == [("2026-09", 410, 3), ("2026-10", 435, 2)]
    weeks = aggregate(vals, "week")
    assert [p.key for p in weeks] == ["2026-W36", "2026-W37", "2026-W41"]
    text = query_text(archive, "steps", date(2026, 9, 1), date(2026, 10, 31), "month")
    assert "2026-09: 2 000 (1 000–3 000, 3d, total 6 000)" in text and "change first→last month" in text
    assert "6h50" in query_text(archive, "sleep", date(2026, 9, 1), date(2026, 10, 31), "month")
    assert "Unknown metric" in query_text(archive, "x", date(2026, 9, 1), date(2026, 9, 2))
    assert "Data starts 2026-09-01" in query_text(archive, "sleep", date(2025, 1, 1), date(2025, 1, 2))


async def test_health_query_tool(archive, clock):
    from personal_claude_assistant.tools.health import health_query

    _fill(archive)
    svc = HealthService(None, AppHealthProvider(archive), clock=clock, archive=archive)  # type: ignore[arg-type]
    out = await health_query(
        svc, {"metric": "resting_hr", "from": "2026-09-01", "to": "2026-10-31", "agg": "month"}
    )
    assert out.startswith("resting_hr per month") and "2026-10" in out
    assert "YYYY-MM-DD" in await health_query(svc, {"metric": "sleep", "from": "Sept"})


def test_export_csv_json_and_library(tmp_path, archive):
    _fill(archive)
    archive.upsert_hr([HrBucket(ts("2026-09-01T10:00:00"), 60.0, 55, 70)], "app")
    rows = list(csv.DictReader(io.StringIO(export_csv(archive, date(2026, 9, 1), date(2026, 9, 30)))))
    assert [r["date"] for r in rows] == ["2026-09-01", "2026-09-02", "2026-09-08"] and rows[0][
        "source"
    ] == "zepp"
    js = json.loads(export_json(archive, date(2026, 9, 1), date(2026, 9, 30)))
    assert len(js["days"]) == 3 and len(js["heart_rate_5min"]) == 1 and js["sleep_sessions"] == []
    lib = LibraryStore(tmp_path / "state.db", tmp_path / "library")
    path, created = export_to_library(archive, lib, date(2026, 9, 1), date(2026, 10, 31), "csv")
    assert created and path.parent == tmp_path / "library" / "health" and path.read_text().startswith("date,")
    assert lib.list("health")[0].category == "health"
    again, created2 = export_to_library(archive, lib, date(2026, 9, 1), date(2026, 10, 31), "csv")
    assert not created2 and again == path and len(list(path.parent.iterdir())) == 1


def test_export_cli_without_archive(tmp_path, monkeypatch, capsys):
    from personal_claude_assistant.health.export import main

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "d"))
    with pytest.raises(SystemExit):
        main(["--config", str(tmp_path / "none.yaml")])


def test_dashboard_health_page_data(archive, monkeypatch):
    from types import SimpleNamespace

    from personal_claude_assistant.dashboard import panels

    _fill(archive)
    monkeypatch.setattr(panels, "now_local", lambda: datetime(2026, 10, 10, 12))
    d = panels.health_data(SimpleNamespace(health_archive=archive), 90)
    assert d["available"] and [c["key"] for c in d["charts"]] == ["sleep", "resting_hr", "steps"]
    assert "<polyline" in str(d["charts"][0]["svg"]) and d["first"] == "2026-09-01"
    assert panels.health_data(SimpleNamespace(health_archive=None)) == {"available": False}


# ---- API ------------------------------------------------------------------------------------------


@pytest.fixture
def api(tmp_path, clock, archive):
    log = AppLog(tmp_path / "app.db", keep_events=20, clock=clock)
    ch = AppChannel(log, "42", clock=clock)
    devices = DeviceStore(tmp_path / "app.db", clock=clock)
    code, _ = devices.new_code("42")
    token, _ = devices.redeem(code, "Pixel")
    yield ch, devices, {"Authorization": f"Bearer {token}"}
    log.close()
    devices.close()


def _client(ch, devices, clock, **kw):
    app = FastAPI()
    app.include_router(app_api_router(ch, devices, clock=clock, wall=clock, **kw))
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


async def test_post_health(api, clock, archive, caplog):
    caplog.set_level("INFO")
    ch, devices, auth = api
    body = {"days": [app_day()], "heart_rate_5min": [{"ts": 1_800_000_000, "avg": 60, "min": 50, "max": 70}]}
    async with _client(ch, devices, clock, health=HealthIngest(archive)) as c:
        assert (await c.get("/api/v1/status", headers=auth)).json()["features"]["health"] is True
        r = await c.post("/api/v1/health", headers=auth, json=body)
        assert r.status_code == 200 and r.json()["stored"]["days"] == 1
        assert "received {'days': 1, 'sleep_sessions': 0, 'heart_rate_5min': 1, 'spo2': 0}" in caplog.text
        assert (await c.post("/api/v1/health", headers=auth, json=body)).status_code == 200  # idempotent
        assert (await c.post("/api/v1/health", headers=auth, json={"days": []})).status_code == 400
        assert (await c.post("/api/v1/health", json=body)).status_code == 401
    assert len(archive.day_rows("2026-12-01", "2026-12-31")) == 1
    async with _client(ch, devices, clock) as c:
        assert (await c.post("/api/v1/health", headers=auth, json=body)).status_code == 404


async def test_health_summary(api, clock, archive):
    from datetime import date, timedelta

    ch, devices, auth = api
    async with _client(ch, devices, clock, health=HealthIngest(archive)) as c:
        r = await c.get("/api/v1/health/summary", headers=auth)  # empty archive: nulls, no error
        assert r.status_code == 200
        j = r.json()
        assert j["enabled"] is True
        assert j["sleep"] is None and j["steps"] is None and j["resting_hr"] is None and j["weight"] is None
        assert (await c.get("/api/v1/health/summary")).status_code == 401
    from personal_claude_assistant.health.models import DaySummary
    from personal_claude_assistant.health.query import summary

    today = date(2026, 12, 12)
    days = [
        DaySummary(
            date=(today - timedelta(days=i)).isoformat(),
            steps=1000 * (10 - i),
            sleep_min=420 + i,
            resting_hr=55 + i,
            weight_kg=72.0 + i / 10 if i in (0, 8) else None,
        )
        for i in range(10)
    ]
    archive.upsert_days(days, "app")
    s = summary(archive, today)
    assert (
        s["sleep"]["as_of"] == "2026-12-12"
        and s["sleep"]["last_min"] == 420
        and s["sleep"]["avg7_min"] == 423
    )
    assert s["steps"]["today"] == 10000 and s["steps"]["avg7"] == 7000
    assert s["resting_hr"]["latest"] == 55 and len(s["resting_hr"]["trend7"]) == 7
    assert (
        s["weight"]["latest_kg"] == 72.0
        and s["weight"]["change7_kg"] is None
        and s["weight"]["change30_kg"] == -0.8
    )
    async with _client(ch, devices, clock) as c:  # health off: still 200, all null
        j = (await c.get("/api/v1/health/summary", headers=auth)).json()
        assert j["enabled"] is False and j["sleep"] is None


# ---- notification importance -----------------------------------------------------------------------


def test_importance():
    assert importance("assistant", "hi", None) == "normal"
    assert importance("user", "⚠️ x", None) == "normal"
    assert importance("assistant", "⚠️ disk almost full", None) == "alert"
    assert importance("assistant", "🚆 Leave by 08:10 for Dentist — S1", None) == "alert"
    assert importance("assistant", "⏱ Leave-by moved for X", None) == "alert"
    assert importance("assistant", "Sorry, something went wrong on my side (see logs).", None) == "alert"
    assert importance("assistant", "Done", {"accent": "error"}) == "alert"
    assert importance("assistant", "Done", {"accent": "ok", "footer": "coder · j-12 · done"}) == "job"
    assert importance("assistant", "Briefing", {"accent": "default", "footer": "07:00"}) == "normal"


async def test_message_payload_carries_importance(api):
    ch, _, _ = api
    from personal_claude_assistant.core.interfaces import OutgoingMessage

    (mid,) = await ch.send(OutgoingMessage(ch.chat_id, "❌ Your connection was cancelled"))
    assert ch.present(ch.log.message(ch.chat_id, mid))["importance"] == "alert"


async def test_health_summary_zepp_provider(api, clock, archive):
    from personal_claude_assistant.health.query import summary

    ch, devices, auth = api
    async with _client(ch, devices, clock, health_summary=lambda: summary(archive)) as c:
        j = (await c.get("/api/v1/health/summary", headers=auth)).json()
        assert j["enabled"] is True and j["steps"] is None
        assert (await c.get("/api/v1/status", headers=auth)).json()["features"]["health"] is False
