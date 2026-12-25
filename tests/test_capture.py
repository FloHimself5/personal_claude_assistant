"""Quick capture: the rule table, filing + undo, the model only when unsure, the API."""

import asyncio
import sqlite3
import time
from datetime import datetime
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI

from personal_claude_assistant.app_api.api import app_api_router
from personal_claude_assistant.app_api.devices import DeviceStore
from personal_claude_assistant.capture.feature import CaptureFeature
from personal_claude_assistant.capture.router import parse_when, route
from personal_claude_assistant.capture.service import CaptureService
from personal_claude_assistant.channels.app_ch import AppChannel
from personal_claude_assistant.channels.app_log import AppLog
from personal_claude_assistant.config import CaptureConfig
from personal_claude_assistant.ideas.store import IdeasStore
from personal_claude_assistant.kitchen.service import KitchenService
from personal_claude_assistant.kitchen.store import KitchenStore
from personal_claude_assistant.todos.store import TodoStore

NOW = datetime(2026, 12, 11, 10, 0)  # a Friday


@pytest.mark.parametrize(
    ("text", "kind", "confidence"),
    [
        ("Idee: App für Pilze", "idea", "high"),
        ("idea: a thing", "idea", "high"),
        ("2 l Milch, Eier", "shopping", "high"),
        ("500g Reis", "shopping", "high"),
        ("buy milk and bread", "shopping", "high"),
        ("Butter auf die Einkaufsliste", "shopping", "high"),
        ("shopping: Käse", "shopping", "high"),
        ("in 20 min Wäsche rausholen", "reminder", "high"),
        ("Mama anrufen morgen um 9", "reminder", "high"),
        ("remind me at 5pm to call dad", "reminder", "high"),
        ("freitag 14 Uhr Zahnarzt", "reminder", "high"),
        ("todo: Steuer", "todo", "high"),
        ("call the dentist", "todo", "high"),
        ("Rechnung bezahlen", "todo", "high"),
        ("remind: Müll rausbringen", "todo", "high"),
        ("the door code is on the fridge", "note", "low"),
        ("nice weather today", "note", "low"),
    ],
)
def test_rule_table(text, kind, confidence):
    r = route(text, NOW)
    assert (r.kind, r.confidence) == (kind, confidence)


def test_time_phrases():
    assert parse_when("in 20 min x", NOW)[0] == datetime(2026, 12, 11, 10, 20)
    assert parse_when("x um 9", NOW)[0] == datetime(2026, 12, 12, 9, 0)  # already past today
    assert parse_when("x at 5pm", NOW)[0] == datetime(2026, 12, 11, 17, 0)
    assert parse_when("tomorrow", NOW)[0] == datetime(2026, 12, 12, 9, 0)
    assert parse_when("freitag 14 Uhr", NOW)[0] == datetime(2026, 12, 18, 14, 0)
    assert parse_when("just words", NOW) is None


def test_shopping_items_and_reminder_text():
    r = route("2 l Milch, Eier und 500 g Mehl", NOW)
    assert r.items == [("Milch", 2.0, "l"), ("Eier", None, None), ("Mehl", 500.0, "g")]
    r = route("Erinnere mich in 2 Stunden an Wäsche", NOW)
    assert (r.text, r.due) == ("Wäsche", "2026-12-11 12:00")


@pytest.fixture
def svc(tmp_path):
    todos = TodoStore(tmp_path / "state.db")
    kitchen = KitchenService(KitchenStore(tmp_path / "kitchen.db"))
    ws = tmp_path / "ws"

    async def classify(text):
        return "todo" if "dentist" in text else "gibberish"

    s = CaptureService(CaptureConfig(), tmp_path / "capture.db", ws, todos, kitchen, classify, lambda: NOW)
    yield s
    s.close()


async def test_files_and_undoes_each_kind(svc):
    out = await svc.capture("2 l Milch, Eier")
    assert (out["routed_to"], out["via"]) == ("shopping", "rules") and "note" not in out
    assert [i.text for i in svc.kitchen.store.shopping()] == ["Milch", "Eier"]
    assert svc.undo(out["undo_token"]) and svc.kitchen.store.shopping() == []
    assert not svc.undo(out["undo_token"])  # only once

    out = await svc.capture("in 20 min Wäsche")
    t = svc.todos.list("open")[0]
    assert (out["routed_to"], out["id"], t.due) == ("reminder", t.id, "2026-12-11 10:20")
    assert svc.undo(out["undo_token"]) and svc.todos.list("open") == []

    out = await svc.capture("Rechnung bezahlen")
    assert out["routed_to"] == "todo" and len(svc.todos.list("open")) == 1
    svc.undo(out["undo_token"])

    out = await svc.capture("Idee: Pilz-App")
    assert out["id"] is None and out["label"] == "ideas" and out["summary"] == "Pilz-App"
    ideas = svc.workspace / "ideas.md"
    assert "— Pilz-App (tags: general; from: app)" in ideas.read_text()
    assert svc.undo(out["undo_token"])
    assert "Pilz-App" not in ideas.read_text()


async def test_unsure_line_uses_model_only_then_and_says_so(svc):
    out = await svc.capture("the dentist said hello")
    assert (out["routed_to"], out["via"]) == ("todo", "model") and "model" in out["note"]
    out = await svc.capture("door code is on the fridge")  # model answers nonsense -> note
    assert (out["routed_to"], out["via"]) == ("note", "fallback") and "Not sure" in out["note"]
    note = svc.workspace / "memory" / "2026-12-11.md"
    assert "door code" in note.read_text()
    assert svc.undo(out["undo_token"]) and "door code" not in note.read_text()


async def test_rules_never_call_the_model(svc):
    calls = []

    async def spy(text):
        calls.append(text)

    svc.classify = spy
    await svc.capture("call the dentist")
    assert calls == []


async def test_without_kitchen_shopping_becomes_a_todo(tmp_path):
    todos = TodoStore(tmp_path / "state.db")
    s = CaptureService(CaptureConfig(), tmp_path / "c.db", tmp_path, todos, None, None, lambda: NOW)
    out = await s.capture("Milch auf die Einkaufsliste")
    assert out["routed_to"] == "todo" and todos.list("open")[0].text == "Buy: Milch"


async def test_api(tmp_path, svc):
    log = AppLog(tmp_path / "app.db", keep_events=20)
    devices = DeviceStore(tmp_path / "app.db")
    code, _ = devices.new_code("42")
    token, _ = devices.redeem(code, "Pixel")
    auth = {"Authorization": f"Bearer {token}"}
    feat = CaptureFeature()
    feat.svc = svc
    app = FastAPI()
    app.include_router(app_api_router(AppChannel(log, "42"), devices, extra_routes=[feat.api_routes]))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        assert (await c.post("/api/v1/capture", json={"text": "x"})).status_code == 401
        assert (await c.post("/api/v1/capture", headers=auth, json={"text": " "})).status_code == 400
        r = (await c.post("/api/v1/capture", headers=auth, json={"text": "Idee: Test"})).json()
        assert r["routed_to"] == "idea" and r["undo_token"]
        u = await c.post("/api/v1/capture/undo", headers=auth, json={"undo_token": r["undo_token"]})
        assert u.json() == {"ok": True}
        assert (
            await c.post("/api/v1/capture/undo", headers=auth, json={"undo_token": "nope"})
        ).status_code == 404
    log.close()
    devices.close()


async def test_replay_from_the_offline_queue_files_once(svc):
    a = await svc.capture("Rechnung bezahlen", client_id="c1")
    b = await svc.capture("Rechnung bezahlen", client_id="c1")
    assert b == {**a, "duplicate": True} and len(svc.todos.list("open")) == 1
    await asyncio.gather(*(svc.capture("the dentist said hello", client_id="c2") for _ in range(3)))
    assert len(svc.todos.list("open")) == 2  # retries that overlap the first try
    await svc.capture("Rechnung bezahlen am Freitag", client_id="c3")
    assert len(svc.todos.list("open")) == 3


async def test_late_line_counts_time_from_when_it_was_written(svc):
    written = datetime(2026, 12, 9, 22, 0)
    out = await svc.capture("Mama anrufen morgen um 9", at=written.timestamp())
    assert out["summary"].endswith("2026-12-10 09:00")
    for bad in (datetime(2020, 1, 1).timestamp(), datetime(2030, 1, 1).timestamp(), "x", True, 1e30):
        out = await svc.capture("Mama anrufen morgen um 9", at=bad)
        assert out["summary"].endswith("2026-12-12 09:00")


async def test_old_database_gets_the_new_columns(tmp_path):
    db = sqlite3.connect(tmp_path / "c.db")
    db.execute(
        "CREATE TABLE captures (token TEXT PRIMARY KEY, kind TEXT NOT NULL, ref TEXT NOT NULL,"
        " text TEXT NOT NULL, ts REAL NOT NULL, undone INTEGER NOT NULL DEFAULT 0)"
    )
    db.commit()
    db.close()
    todos = TodoStore(tmp_path / "state.db")
    s = CaptureService(CaptureConfig(), tmp_path / "c.db", tmp_path, todos, None, None, lambda: NOW)
    assert (await s.capture("todo: Steuer", client_id="x"))["routed_to"] == "todo"
    s.close()
    # after a rollback the server from before still writes to the same file; the next update reads it again
    db = sqlite3.connect(tmp_path / "c.db")
    db.execute(
        "INSERT INTO captures (token, kind, ref, text, ts) VALUES (?,?,?,?,?)",
        ("t", "todo", '{"id": 1}', "x", time.time()),
    )
    db.commit()
    db.close()
    s = CaptureService(CaptureConfig(), tmp_path / "c.db", tmp_path, todos, None, None, lambda: NOW)
    assert s.undo("t") and (await s.capture("todo: Steuer", client_id="x"))["duplicate"] is True


async def test_replayed_capture_of_a_todo_that_was_there_keeps_it_on_undo(svc):
    mine = svc.todos.add("Call the bank")
    a = await svc.capture("todo: Call the bank", client_id="c9")
    b = await svc.capture("todo: Call the bank", client_id="c9")
    assert a["id"] == mine.id and b == {**a, "duplicate": True}
    assert svc.undo(b["undo_token"]) and svc.todos.get(mine.id) is not None


async def test_classify_sends_the_note_without_persona_or_memory():
    calls = []

    class Agent:
        async def oneshot(self, prompt, **kw):
            calls.append((prompt, kw))
            return "Shopping."

    feat = CaptureFeature()
    feat.ctx = SimpleNamespace(agent=Agent(), settings=SimpleNamespace(agent=SimpleNamespace(models={})))
    assert await feat._classify("Milch") == "shopping"
    prompt, kw = calls[0]
    assert prompt.endswith("Note: Milch") and kw["minimal"] is True


def test_feature_needs_todos(tmp_path):
    ctx = SimpleNamespace(get=lambda n: None)
    assert CaptureFeature().build(ctx, CaptureConfig()) is None


def _svc(tmp_path, by, ws=None):
    ws = ws or tmp_path / by
    return CaptureService(
        CaptureConfig(), tmp_path / f"{by}.db", ws, TodoStore(tmp_path / f"{by}-s.db"), None, None,
        lambda: NOW, ideas=IdeasStore(ws, lambda: NOW, by=by),
    )  # fmt: skip


async def test_idea_is_stamped_and_annoyance_tagged_and_undone_exactly(tmp_path):
    s = _svc(tmp_path, "Alex")
    a = await s.capture("idea: dark mode")
    b = await s.capture("Nervt: der Wasserkocher tropft")
    c = await s.capture("annoys me: slow start")
    lines = (s.workspace / "ideas.md").read_text().splitlines()
    assert lines[-3] == "- 2026-12-11 10:00 — dark mode (tags: general; from: app; by: Alex)"
    assert lines[-2].endswith("der Wasserkocher tropft (tags: annoyance; from: app; by: Alex)")
    assert lines[-1].endswith("slow start (tags: annoyance; from: app; by: Alex)")
    assert all(set(x) == {"routed_to", "label", "id", "undo_token", "via", "summary"} for x in (a, b, c))
    assert s.undo(b["undo_token"])
    text = (s.workspace / "ideas.md").read_text()
    assert "Wasserkocher" not in text and "dark mode" in text and "slow start" in text


async def test_annoyance_prefix_only_at_the_start():
    assert route("annoying: x", NOW).tag == "annoyance"
    assert route("Stört mich: Lärm", NOW).text == "Lärm"
    assert route("this is annoying: x", NOW).tag == ""


async def test_two_instances_share_one_file_and_legacy_lines_survive(tmp_path):
    shared = tmp_path / "shared"
    shared.mkdir()
    legacy = "- old plain idea\n"
    (shared / "ideas.md").write_text(legacy)
    a, b = _svc(tmp_path, "Alex", shared), _svc(tmp_path, "Sam", shared)
    await a.capture("idea: one")
    t = await b.capture("idea: two")
    ideas = IdeasStore(shared).all()
    assert [(i.text, i.by) for i in ideas] == [("one", "Alex"), ("two", "Sam")]
    assert (shared / "ideas.md").read_text().startswith(legacy)
    assert b.undo(t["undo_token"]) and [i.by for i in IdeasStore(shared).all()] == ["Alex"]
    assert (shared / "ideas.md").read_text().startswith(legacy)


async def test_undo_never_deletes_a_todo_that_was_there_before(tmp_path):
    from personal_claude_assistant.config import CaptureConfig

    todos = TodoStore(tmp_path / "own.db")
    mine = todos.add("Call the bank", project="Money", source="app")
    svc = CaptureService(CaptureConfig(), tmp_path / "cap.db", tmp_path / "ws", todos)
    out = await svc.capture("todo: Call the bank")
    assert out["id"] == mine.id and svc.undo(out["undo_token"])
    assert todos.get(mine.id) is not None
    out = await svc.capture("todo: Water the plants")
    assert svc.undo(out["undo_token"]) and todos.get(out["id"]) is None


async def test_capture_ids_outlive_the_undo_time(svc):
    a = await svc.capture("todo: Water the plants", client_id="c1")
    plain = await svc.capture("todo: Pay the rent")
    svc._db.execute("UPDATE captures SET ts = ts - ?", (31 * 86400,))
    svc._prune()
    assert (await svc.capture("todo: Water the plants", client_id="c1")) == {**a, "duplicate": True}
    assert not svc.undo(a["undo_token"]) and not svc.undo(plain["undo_token"])  # undo ends as before
    assert svc._db.execute("SELECT COUNT(*) FROM captures").fetchone()[0] == 1
