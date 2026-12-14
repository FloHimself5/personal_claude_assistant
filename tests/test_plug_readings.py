"""Plug readings store, sampler, API (JSON/CSV/filters) and /plug readings summary."""

import asyncio

import pytest
from fastapi import APIRouter, FastAPI
from fastapi.testclient import TestClient
from test_plugs import FakeShelly, svc_for

from personal_claude_assistant.core.feature import ApiDeps
from personal_claude_assistant.core.interfaces import IncomingMessage
from personal_claude_assistant.plugs.feature import PlugsFeature
from personal_claude_assistant.plugs.readings import ReadingsStore
from personal_claude_assistant.plugs.sampler import make_runner, sample_once


async def test_sampling_writes_rows_and_unreachable_row():
    fake, store = FakeShelly(), ReadingsStore(":memory:")
    svc = svc_for(fake)
    assert await sample_once(svc, store) == 2
    rows = store.query("desk")
    assert len(rows) == 1
    r = rows[0]
    assert (r["plug"], r["power_w"], r["voltage_v"], r["current_a"], r["energy_wh"]) == (
        "Desk",
        42.5,
        230.1,
        0.2,
        1500.0,
    )
    assert r["reachable"] is True and r["is_on"] is False
    fake.down = True
    await sample_once(svc, store)
    last = store.query("Desk", limit=1)[0]
    assert last["reachable"] is False and last["power_w"] is None and last["is_on"] is None
    assert len(store.query()) == 4  # nothing deleted


def _filled(names: list[str], per_plug: int = 300) -> ReadingsStore:
    store = ReadingsStore(":memory:")
    for i in range(per_plug):
        for n in names:
            status = {"name": n, "reachable": True, "on": True, "power_w": float(i)}
            store.add(status, ts=f"2026-01-01T{i:05d}")
    return store


def test_plug_names_and_name_matching_stay_as_before():
    store = _filled(["Tree", "desk", "Ärmel", "Desk lamp"], per_plug=3)
    assert store.plugs() == ["Desk lamp", "Tree", "desk", "Ärmel"]  # sorted like ORDER BY plug
    assert ReadingsStore(":memory:").plugs() == []
    assert [r["plug"] for r in store.query("TREE")] == ["Tree"] * 3
    assert [r["power_w"] for r in store.query("DESK", limit=2)] == [2.0, 1.0]  # newest first
    assert [r["power_w"] for r in store.query("Desk", newest_first=False)] == [0.0, 1.0, 2.0]
    assert store.query("Ärmel") and store.query("ärmel") == []  # only A-Z ignore case, as before
    assert store.query("nope") == [] and store.query("Desk%") == []
    assert len(store.query("tree", since="2026-01-01T00001")) == 2
    # two stored spellings of one name are both returned, newest first
    store.add({"name": "TREE", "reachable": True, "power_w": 9.0}, ts="2026-01-01T00009")
    assert [r["plug"] for r in store.query("tree")] == ["TREE", "Tree", "Tree", "Tree"]


def test_readings_of_one_plug_do_not_walk_the_other_plugs_rows():
    """A plug that stopped reporting, another spelling or an unknown name used to read every row."""
    store = _filled(["Desk", "Lamp"], per_plug=1500)
    store.add({"name": "Tree", "reachable": True, "power_w": 1.0}, ts="2025-01-01T00000")  # long ago
    steps = 0

    def count() -> int:
        nonlocal steps
        steps += 1
        return 0

    store.db.set_progress_handler(count, 100)  # called every 100 database operations
    assert len(store.query("tree", limit=10)) == 1
    assert store.query("nope") == []
    assert store.plugs() == ["Desk", "Lamp", "Tree"]
    assert store.summary_text("", 24).count("\n") == 2
    store.db.set_progress_handler(None, 0)
    assert steps < 20, steps  # the old lookups took several hundred here


def test_readings_file_uses_the_write_ahead_log_and_keeps_older_rows(tmp_path):
    """The busiest writer (a commit per plug per minute) syncs once per commit with the write-ahead log;
    a file written in the old journal mode is switched on open and keeps its rows."""
    import sqlite3

    path = tmp_path / "plugs.db"
    old = sqlite3.connect(path)
    old.execute("PRAGMA journal_mode=DELETE")
    old.execute(
        "CREATE TABLE readings (id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, plug TEXT NOT NULL,"
        " is_on INTEGER, power_w REAL, voltage_v REAL, current_a REAL, energy_wh REAL,"
        " reachable INTEGER NOT NULL DEFAULT 1)"
    )
    old.execute("INSERT INTO readings(ts, plug, power_w) VALUES ('2026-01-01T00:00:00+00:00', 'Desk', 5.0)")
    old.commit()
    old.close()
    store = ReadingsStore(path)
    assert store.db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    store.add({"name": "Desk", "reachable": True, "on": True, "power_w": 7.0})
    assert [r["power_w"] for r in store.query("Desk")] == [7.0, 5.0]
    store.close()
    again = ReadingsStore(path)  # and it stays that way
    assert again.db.execute("PRAGMA journal_mode").fetchone()[0] == "wal" and len(again.query()) == 2
    again.close()


async def test_runner_samples_until_stopped():
    store = ReadingsStore(":memory:")
    stop = asyncio.Event()
    task = asyncio.create_task(make_runner(svc_for(FakeShelly()), store, 0.01)(stop))
    await asyncio.sleep(0.1)
    stop.set()
    await asyncio.wait_for(task, 2)
    assert len(store.query("Desk")) >= 2


def _client(store):
    f = PlugsFeature()
    f.svc, f.store = svc_for(FakeShelly()), store
    router = APIRouter()
    f.api_routes(router, ApiDeps(auth=lambda: object()))
    app = FastAPI()
    app.include_router(router)
    return f, TestClient(app)


def test_api_filters_and_csv():
    store = ReadingsStore(":memory:")
    for i in range(5):
        store.add(
            {"name": "Desk", "reachable": True, "on": True, "power_w": 10.0 + i, "energy_wh": 100.0 + i},
            ts=f"2026-01-01T00:0{i}:00+00:00",
        )
    store.add({"name": "Fridge", "reachable": False}, ts="2026-01-01T00:02:30+00:00")
    _, c = _client(store)
    rows = c.get("/plugs/readings").json()["readings"]
    assert len(rows) == 6 and rows[0]["ts"] > rows[-1]["ts"]
    assert len(c.get("/plugs/readings", params={"plug": "fridge"}).json()["readings"]) == 1
    got = c.get(
        "/plugs/readings", params={"since": "2026-01-01T00:01:00+00:00", "until": "2026-01-01T00:03:00+00:00"}
    )
    assert len(got.json()["readings"]) == 4
    assert len(c.get("/plugs/readings", params={"limit": 2}).json()["readings"]) == 2
    assert c.get("/plugs/readings", params={"limit": 10001}).status_code == 422
    assert c.get("/plugs/readings", params={"since": "nope"}).status_code == 400
    csv_r = c.get("/plugs/readings", params={"format": "csv", "plug": "Desk"})
    lines = csv_r.text.strip().split("\n")
    assert csv_r.headers["content-type"].startswith("text/csv")
    assert lines[0].startswith("id,ts,plug,is_on") and len(lines) == 6


async def test_readings_summary_command():
    from datetime import UTC, datetime, timedelta

    store = ReadingsStore(":memory:")
    now = datetime.now(UTC)
    for i, (w, e) in enumerate([(100.0, 1000.0), (300.0, 1500.0), (200.0, 2000.0)]):
        ts = (now - timedelta(hours=3 - i)).isoformat(timespec="seconds")
        store.add({"name": "Desk", "reachable": True, "on": True, "power_w": w, "energy_wh": e}, ts=ts)
    store.add(
        {"name": "Desk", "reachable": True, "on": True, "power_w": 1.0, "energy_wh": 1.0},
        ts=(now - timedelta(days=3)).isoformat(timespec="seconds"),
    )  # outside 24 h
    f, _ = _client(store)
    cmd = f.commands()["plug"]
    msg = IncomingMessage(channel="t", chat_id="1", user_id="u", text="")
    out = await cmd(msg, "readings desk")
    assert "1.000 kWh" in out and "peak 300.0 W" in out and "avg 200.0 W" in out
    assert "Desk" in await cmd(msg, "readings")
    assert "unknown plug" in await cmd(msg, "readings oven")


def test_background_off_when_interval_zero():
    f = PlugsFeature()
    f.svc, f.store = svc_for(FakeShelly()), ReadingsStore(":memory:")
    assert f.background() == []
    f.interval = 60
    assert len(f.background()) == 1


@pytest.mark.parametrize("v", [0, 60])
def test_config_field(v):
    from personal_claude_assistant.config import PlugsConfig

    assert PlugsConfig(readings_interval_seconds=v).readings_interval_seconds == v
