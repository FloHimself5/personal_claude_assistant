"""M40 tech-debt sweep: persisted recipe drafts, transactions, messages close, slot wait in timeout."""

import asyncio
import json
import sqlite3
from datetime import date

import pytest

import personal_claude_assistant.core.agent as agent_mod
from personal_claude_assistant.config import AgentConfig
from personal_claude_assistant.core.agent import MasterAgent
from personal_claude_assistant.core.sessions import SessionStore
from personal_claude_assistant.expenses.store import ExpenseStore
from personal_claude_assistant.kitchen.recipe_import import RecipeImporter
from personal_claude_assistant.kitchen.store import KitchenStore
from personal_claude_assistant.messages.service import MessageService
from personal_claude_assistant.messages.store import MessageStore

MODEL_JSON = {
    "name": "Omas Apfelkuchen",
    "servings": 12,
    "ingredients": [{"name": "Mehl", "qty": 250, "unit": "g"}, {"name": "Äpfel", "qty": 3, "unit": "pcs"}],
    "steps": ["Mix", "Bake"],
}


class FakeModel:
    async def __call__(self, prompt, images):
        return json.dumps(MODEL_JSON)


class FakeClient:
    def __init__(self, options=None):
        self.options = options

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def query(self, prompt):
        pass

    async def receive_response(self):
        return
        yield


def kstore(tmp_path):
    return KitchenStore(tmp_path / "k.db", today=lambda: date(2026, 12, 10))


async def test_recipe_draft_survives_restart(tmp_path):
    s = kstore(tmp_path)
    imp = RecipeImporter(s, FakeModel(), None, tmp_path / "inbox")
    out = await imp.import_recipe("Omas Apfelkuchen: 250 g Mehl, 3 Äpfel")
    assert "Draft d1" in out
    s.close()
    s2 = kstore(tmp_path)
    imp2 = RecipeImporter(s2, FakeModel(), None, tmp_path / "inbox")
    assert "d1" in imp2.drafts and imp2.drafts["d1"].name == "Omas Apfelkuchen"
    assert imp2.drafts["d1"].ingredients[0].name
    assert imp2._n == 1  # the next draft does not reuse the id
    assert "Saved recipe" in imp2.confirm("d1")
    assert s2.drafts_all() == {}  # confirmed drafts are gone for good
    s2.close()


def test_recipe_add_rolls_back_on_failure(tmp_path):
    s = kstore(tmp_path)
    s._db.execute(
        "CREATE TRIGGER fail_steps BEFORE INSERT ON recipe_steps BEGIN SELECT RAISE(ABORT, 'disk full'); END"
    )
    with pytest.raises(sqlite3.DatabaseError):
        s.recipe_add("Soup", [{"name": "water", "qty": 1, "unit": "l"}], ["boil"])
    assert s._db.execute("SELECT COUNT(*) FROM recipes").fetchone()[0] == 0
    assert s._db.execute("SELECT COUNT(*) FROM recipe_ingredients").fetchone()[0] == 0
    s.close()


def test_expense_replace_entry_rolls_back(tmp_path):
    s = ExpenseStore(tmp_path / "e.db")
    s.upsert_group({"id": "g", "name": "G"})
    entry = {
        "id": "x1",
        "group_id": "g",
        "date": "2026-12-11",
        "description": "Milk",
        "category": "food",
        "type": "expense",
        "payer": "a",
        "amount_cents": 100,
        "currency": "EUR",
        "created_by": "a",
        "source": "test",
        "split": "",
        "created_at": 1.0,
        "attachment": "",
        "import_ref": "",
        "original_amount_cents": None,
        "original_currency": "",
        "exchange_rate": "",
    }
    assert s.insert_entry(entry, {"a": 100})
    with pytest.raises(sqlite3.Error):
        s.replace_entry("x1", {"description": "Oat milk"}, {"a": None})
    assert s.allocations("x1") == {"a": 100}  # the delete of the old split was undone
    assert s.entry("x1")["description"] == "Milk"
    s.close()


def test_messages_service_close_closes_db(tmp_path):
    store = MessageStore(tmp_path / "m.db")
    MessageService(store, "alice", {"alice": "Alice"}).close()
    with pytest.raises(sqlite3.ProgrammingError):
        store._db.execute("SELECT 1")


async def test_slot_wait_counts_toward_agent_timeout(tmp_path, monkeypatch):
    from personal_claude_assistant.core.limits import RunSlots

    slots = RunSlots(tmp_path / "root", max_concurrent=1)
    held = slots.try_acquire()  # every slot busy: the turn can only wait
    assert held is not None
    monkeypatch.setattr(agent_mod, "ClaudeSDKClient", FakeClient)
    agent = MasterAgent(
        AgentConfig(workspace=tmp_path / "ws", timeout_seconds=0.3),
        SessionStore(tmp_path / "state.db"),
        run_slots=slots,
    )
    reply = await asyncio.wait_for(agent.run("discord:1", "hi", user_turn=True), 5)
    assert reply.is_error and "took too long" in reply.text
    held.release()
