"""Kiosk multi-day forecast: the Open-Meteo mapping, the glance cache and `weather.days`."""

from __future__ import annotations

import logging
from datetime import datetime

import httpx

from personal_claude_assistant.board.store import KvStore
from personal_claude_assistant.config import RoutinesConfig, WebConfig
from personal_claude_assistant.kiosk.glance import KioskGlance
from personal_claude_assistant.routines import collectors
from personal_claude_assistant.routines.collectors import CollectCtx
from personal_claude_assistant.todos.store import TodoStore

DAYS = [f"2026-03-{10 + i}" for i in range(7)]


def payload() -> dict:
    times = [f"{d}T{h:02d}:00" for d in DAYS for h in range(24)]
    n = len(times)
    probs: list = [h % 100 for h in range(n)]
    probs[3] = None  # missing hourly probability
    rain: list = [70, None, 10, 0, 5, 20, 30]  # missing daily probability on day 2
    return {
        "daily": {
            "time": DAYS,
            "temperature_2m_max": [14.4, 15, 16, 17, 18, 19, 20],
            "temperature_2m_min": [6.6, 5, 4, 3, 2, 1, 0],
            "precipitation_probability_max": rain,
            "weather_code": [63, 0, 3, 95, 71, None, 45],
        },
        "hourly": {
            "time": times,
            "temperature_2m": [float(i % 24) for i in range(n)],
            "precipitation_probability": probs,
        },
    }


def make_ctx(tmp_path, handler) -> CollectCtx:
    db = tmp_path / "state.db"
    return CollectCtx(
        datetime(2026, 3, 10, 8),
        TodoStore(db),
        None,
        None,
        None,
        None,
        WebConfig(enabled=False),
        RoutinesConfig(weather={"lat": 52.123456, "lon": 13.987654}),
        KvStore(db),
        transport=httpx.MockTransport(handler),
    )


async def test_week_forecast_maps_seven_days_and_hourly_every_three_hours(tmp_path):
    seen: list[httpx.Request] = []

    def handler(req):
        seen.append(req)
        return httpx.Response(200, json=payload())

    days = await collectors.week_forecast(make_ctx(tmp_path, handler))
    assert len(days) == 7 and days[0]["date"] == "2026-03-10"
    assert (days[0]["min"], days[0]["max"], days[0]["rain_pct"], days[0]["sky"]) == (7, 14, 70, "rain")
    assert days[1]["rain_pct"] is None and days[5]["sky"] == "mixed"
    assert [p["time"] for p in days[0]["hourly"]] == [f"{h:02d}:00" for h in range(0, 24, 3)]
    assert days[0]["hourly"][1] == {"time": "03:00", "temp": 3, "rain_pct": None}
    assert days[0]["hourly"][2]["rain_pct"] == 6
    p = seen[0].url.params
    assert (p["latitude"], p["longitude"], p["forecast_days"]) == ("52.12", "13.99", "7")


async def test_week_forecast_failure_is_none_and_logs_no_coordinates(tmp_path, caplog):
    def boom(req):
        raise httpx.ConnectError("offline 52.12 13.99")

    with caplog.at_level(logging.WARNING):
        assert await collectors.week_forecast(make_ctx(tmp_path, boom)) is None
    assert len(caplog.records) == 1
    assert "52." not in caplog.text and "13.9" not in caplog.text


async def test_glance_days_payload_cache_and_expiry(tmp_path):
    calls = []

    async def forecast():
        calls.append(1)
        return await collectors.week_forecast(
            make_ctx(tmp_path, lambda r: httpx.Response(200, json=payload()))
        )

    async def weather():
        return {"min": 7, "max": 14, "rain_pct": 70, "sky": "rain"}

    t = [0.0]
    g = KioskGlance(
        "UTC", weather=weather, forecast=forecast, clock=lambda: t[0], now=lambda: datetime(2026, 3, 10, 9)
    )
    w = (await g("de"))["weather"]
    assert set(w) == {"min", "max", "rain_pct", "sky", "summary", "days"} and len(w["days"]) == 7
    assert w["days"][0]["summary"] == w["summary"] == "rain, 7 bis 14 °C, Regen 70 %"
    assert w["days"][1]["summary"] == "clear, 5 bis 15 °C, Regen ? %"
    assert set(w["days"][0]) == {"date", "min", "max", "rain_pct", "sky", "summary", "hourly"}
    t[0] = 25 * 60
    await g("en")
    assert len(calls) == 1
    t[0] = 31 * 60
    assert (await g("en"))["weather"]["days"][0]["summary"] == "rain, 7 to 14 °C, rain 70%"
    assert len(calls) == 2


async def test_glance_without_forecast_has_no_days_and_existing_keys_unchanged():
    async def weather():
        return {"min": 7, "max": 14, "rain_pct": 70, "sky": "rain"}

    async def nothing():
        return None

    for fc in (None, nothing):
        out = await KioskGlance("UTC", weather=weather, forecast=fc)("en")
        assert "days" not in out["weather"]
        assert set(out) == {"time", "timezone", "lang", "weather", "hourly", "departures", "sun"}
