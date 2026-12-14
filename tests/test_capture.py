"""Quick capture: the rule table, filing + undo, the model only when unsure, the API."""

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
    ideas = svc.workspace / "plans" / "ideas.md"
    assert ideas.read_text() == "- Pilz-App\n"
    svc.undo(out["undo_token"])
    assert ideas.read_text() == ""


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
