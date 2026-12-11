"""Kitchen automations (A01 low stock refills the list, A04 receipt fills stock and ticks off the list):
trigger -> propose -> do -> undo, dedupe, levels, fallback without autonomy. Fakes only."""

import asyncio
from datetime import date
from pathlib import Path

import pytest
from fakes import Clock, FakeNotify

from personal_claude_assistant.config import LidlConfig
from personal_claude_assistant.core import actions as act
from personal_claude_assistant.core.autonomy import Policy, unregister_kind
from personal_claude_assistant.core.autonomy_service import Autonomy, set_autonomy
from personal_claude_assistant.core.donelog import DoneLog
from personal_claude_assistant.kitchen.automations import LOW_KIND, RECEIPT_KIND, propose_receipt
from personal_claude_assistant.kitchen.automations import register as register_automations
from personal_claude_assistant.kitchen.service import KitchenService
from personal_claude_assistant.kitchen.store import KitchenStore
from personal_claude_assistant.lidl.parse import Item, Receipt
from personal_claude_assistant.lidl.store import LidlStore
from personal_claude_assistant.lidl.sync import LidlSync


@pytest.fixture
def kitchen(tmp_path: Path):
    st = KitchenStore(tmp_path / "kitchen.db", today=lambda: date(2026, 12, 10))
    yield KitchenService(st)
    st.close()


@pytest.fixture
def auto(kitchen):
    act.set_registry(act.ActionRegistry(clock=Clock()))
    register_automations(kitchen)
    notify = FakeNotify()
    a = Autonomy(Policy(), DoneLog(clock=Clock()), notify)
    a.notify_ = notify
    set_autonomy(a)
    yield a
    set_autonomy(None)
    act.set_registry(None)
    unregister_kind(LOW_KIND)
    unregister_kind(RECEIPT_KIND)


async def settle() -> None:
    for _ in range(5):
        await asyncio.sleep(0)


def low_milk(st: KitchenStore):
    st.stock_add("Milk", 2)
    st.set_min("Milk", 2)
    st.stock_remove("Milk", 1)  # 1 < min 2 -> trigger


# ---- A01 ----------------------------------------------------------------------------------------


async def test_low_stock_tell_adds_dedupes_and_undoes(kitchen, auto):
    st = kitchen.store
    low_milk(st)
    await settle()
    assert [i.text for i in st.shopping()] == ["Milk"]
    text, actions, _ = auto.notify_.sent[0]
    assert "Milk is running low" in text and "Undo" in actions
    st.stock_remove("Milk", 0.5)  # still low and on the list: no second entry or line
    await settle()
    assert len(st.shopping()) == 1 and len(auto.notify_.sent) == 1
    row = auto.log.recent(1)[0]
    assert row["kind"] == LOW_KIND and row["level"] == "tell"
    assert await auto.undo(row["id"]) == "undone"
    assert st.shopping() == []


async def test_low_stock_ask_level_queues_once_then_do(kitchen, auto):
    st = kitchen.store
    auto.policy.levels[LOW_KIND] = "ask"
    low_milk(st)
    st.stock_remove("Milk", 0.5)
    await settle()
    assert st.shopping() == [] and len(auto.log.pending()) == 1  # one open question, not two
    assert await auto.approve(auto.log.pending()[0]["id"]) == "done"
    assert [i.text for i in st.shopping()] == ["Milk"]


async def test_low_stock_off_adds_nothing_but_no_autonomy_keeps_direct_behavior(kitchen, auto):
    st = kitchen.store
    auto.policy.levels[LOW_KIND] = "off"
    low_milk(st)
    await settle()
    assert st.shopping() == [] and auto.notify_.sent == []  # off means off: no direct add either
    auto.policy.levels[LOW_KIND] = "tell"
    auto.policy.kill_switch = True  # paused: same
    st.stock_remove("Milk", 0.1)
    await settle()
    assert st.shopping() == []
    auto.policy.kill_switch = False
    auto.policy.enabled = False  # autonomy.enabled false: the old direct behavior
    st.stock_remove("Milk", 0.1)
    await settle()
    assert [i.text for i in st.shopping()] == ["Milk"]
    st.shopping_remove("Milk")
    set_autonomy(None)
    st.stock_remove("Milk", 0.5)
    assert [i.text for i in st.shopping()] == ["Milk"]


# ---- A04 ----------------------------------------------------------------------------------------


async def test_receipt_stocks_ticks_off_and_undoes(kitchen, auto):
    st = kitchen.store
    st.shopping_add("Milk", 1)
    st.shopping_add("Bread")
    st.stock_add("Milk", 1)
    rows = [{"name": "Milk", "qty": 2}, {"name": "Butter", "qty": 1}]
    assert await propose_receipt(kitchen, rows, "lidl") == "done"
    assert st.total(st.find_product("Milk").id, "pcs") == 3
    assert st.find_product("Butter") is not None
    assert [i.text for i in st.shopping()] == ["Bread"]  # Milk ticked off
    text, actions, _ = auto.notify_.sent[0]
    assert text.startswith("Receipt: 2 item(s) added to stock, 1 ticked off") and "Undo" in actions
    assert await auto.undo(auto.log.recent(1)[0]["id"]) == "undone"
    assert st.total(st.find_product("Milk").id, "pcs") == 1  # back to the old stock
    assert st.stock_of(st.find_product("Butter").id) == []
    assert {i.text for i in st.shopping()} == {"Milk", "Bread"}  # list restored


async def test_receipt_levels(kitchen, auto):
    st = kitchen.store
    auto.policy.levels[RECEIPT_KIND] = "ask"
    assert await propose_receipt(kitchen, [{"name": "Butter", "qty": 1}]) == "pending"
    assert st.find_product("Butter") is None  # nothing until the tap
    assert await auto.approve(auto.log.pending()[0]["id"]) == "done"
    assert st.total(st.find_product("Butter").id, "pcs") == 1
    auto.policy.levels[RECEIPT_KIND] = "off"
    assert await propose_receipt(kitchen, [{"name": "Jam", "qty": 1}]) == "off"  # caller stocks nothing
    assert st.find_product("Jam") is None
    set_autonomy(None)
    assert await propose_receipt(kitchen, [{"name": "Jam", "qty": 1}]) == ""


def make_sync(tmp_path: Path, kitchen: KitchenService) -> LidlSync:
    return LidlSync(LidlConfig(enabled=True), LidlStore(tmp_path / "lidl.db"), lambda: None, kitchen=kitchen)


async def test_lidl_sync_hands_stock_lines_to_autonomy(tmp_path, kitchen, auto):
    st = kitchen.store
    st.ensure_product("Vollmilch")
    st.shopping_add("Vollmilch")
    sync = make_sync(tmp_path, kitchen)
    r = Receipt("T1", "2026-12-10", "Lidl", 500, [Item("Vollmilch", 2.0), Item("Bananen", 0.7, "kg")])
    stocked, reviewed = await sync._kitchen([r])
    assert (stocked, reviewed) == (2, 0)
    assert len(auto.notify_.sent) == 1 and st.shopping() == []  # one tell line, list ticked off
    assert st.total(st.find_product("Vollmilch").id, "pcs") == 2
    assert await auto.undo(auto.log.recent(1)[0]["id"]) == "undone"
    assert [i.text for i in st.shopping()] == ["Vollmilch"]


async def test_lidl_sync_without_autonomy_stocks_directly(tmp_path, kitchen):
    sync = make_sync(tmp_path, kitchen)
    r = Receipt("T1", "2026-12-10", "Lidl", 500, [Item("Bananen", 0.7, "kg")])
    assert await sync._kitchen([r]) == (1, 0)
    assert kitchen.store.find_product("Bananen") is not None


async def test_lidl_sync_autonomy_off_stocks_nothing(tmp_path, kitchen, auto):
    auto.policy.levels[RECEIPT_KIND] = "off"
    sync = make_sync(tmp_path, kitchen)
    r = Receipt("T1", "2026-12-10", "Lidl", 500, [Item("Bananen", 0.7, "kg")])
    assert await sync._kitchen([r]) == (0, 0)
    assert kitchen.store.find_product("Bananen") is None
