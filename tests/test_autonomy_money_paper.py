"""Money and paperwork automations on the autonomy framework: A06 receipt -> shared expense (Lidl + photo),
A07 cancellation letter draft, A08 price change line, A10 confident scans file themselves. Fakes only."""

import asyncio
from datetime import date, datetime
from pathlib import Path

import pytest
from fakes import Clock, FakeNotify

from personal_claude_assistant.config import LidlConfig
from personal_claude_assistant.contracts import automations as contract_auto
from personal_claude_assistant.contracts.service import ContractService
from personal_claude_assistant.contracts.store import ContractStore
from personal_claude_assistant.core import actions as act
from personal_claude_assistant.core.autonomy import HARD_NEVER, Policy, get_kind, unregister_kind
from personal_claude_assistant.core.autonomy_service import Autonomy, set_autonomy
from personal_claude_assistant.core.donelog import DoneLog
from personal_claude_assistant.expenses import automations as exp_auto
from personal_claude_assistant.expenses.service import ExpenseService
from personal_claude_assistant.expenses.store import ExpenseStore
from personal_claude_assistant.expenses.tools import propose_receipt as photo_receipt
from personal_claude_assistant.kitchen.automations import RECEIPT_KIND as STOCK_KIND
from personal_claude_assistant.kitchen.automations import receipt_stocker
from personal_claude_assistant.kitchen.automations import register as register_kitchen
from personal_claude_assistant.kitchen.service import KitchenService
from personal_claude_assistant.kitchen.store import KitchenStore
from personal_claude_assistant.library.store import LibraryStore
from personal_claude_assistant.lidl.parse import Receipt
from personal_claude_assistant.lidl.store import LidlStore
from personal_claude_assistant.lidl.sync import LidlSync, ledger_uuid
from personal_claude_assistant.paperwork import automations as paper_auto
from personal_claude_assistant.paperwork.schema import Fields, fields_from_json
from personal_claude_assistant.paperwork.service import PaperworkService
from personal_claude_assistant.paperwork.store import Draft, PaperworkStore

NOW = datetime(2026, 12, 11, 10, 0)
PEOPLE = {"alex": "Alex", "sam": "Sam"}
KINDS = (
    exp_auto.RECEIPT_KIND,
    exp_auto.PRICE_KIND,
    contract_auto.KIND,
    paper_auto.KIND,
    STOCK_KIND,
    "kitchen.shopping_add_low_stock",
)


@pytest.fixture
def auto():
    act.set_registry(act.ActionRegistry(clock=Clock()))
    notify = FakeNotify()
    a = Autonomy(Policy(), DoneLog(clock=Clock()), notify)
    a.notify_ = notify
    set_autonomy(a)
    yield a
    set_autonomy(None)
    act.set_registry(None)
    for k in KINDS:
        unregister_kind(k)


async def settle() -> None:
    for _ in range(8):
        await asyncio.sleep(0)


@pytest.fixture
def exp(tmp_path, auto):
    svc = ExpenseService(ExpenseStore(tmp_path / "e.db"), "alex", PEOPLE, notify_others=False)
    svc.clock = lambda: NOW.timestamp()
    exp_auto.register(svc)
    yield svc
    svc.store.close()


def test_kinds_never_pay_and_respect_caps(auto, exp):
    # none of the new kinds touches a hard-never category except through its declared cap
    assert get_kind(exp_auto.RECEIPT_KIND).never == [] and "pay" in HARD_NEVER
    assert get_kind(exp_auto.RECEIPT_KIND).cap == "silent" and get_kind(exp_auto.PRICE_KIND).cap == "tell"


# ---- A06 ----------------------------------------------------------------------------------------


async def test_receipt_becomes_split_expense_silently_and_undoes(exp, auto):
    out = await exp_auto.propose_receipt_expense("Lidl", 2350, day="2026-12-10", category="groceries")
    assert out == "done"
    e = exp.store.list_entries(None, 10)[0]
    assert e["amount_cents"] == 2350 and e["category"] == "groceries"
    assert exp.store.entry(e["id"])["allocations"] == {"alex": 1175, "sam": 1175}  # the group's usual split
    assert auto.notify_.sent == []  # silent: only in the feed
    row = auto.log.recent(1)[0]
    assert row["level"] == "silent" and await auto.undo(row["id"]) == "undone"
    assert exp.store.entry(e["id"])["deleted_at"] is not None


async def test_receipt_levels_off_ask_and_no_autonomy(exp, auto):
    auto.policy.levels[exp_auto.RECEIPT_KIND] = "ask"
    assert await exp_auto.propose_receipt_expense("Lidl", 500) == "pending"
    assert exp.store.list_entries(None, 10) == []
    assert await auto.approve(auto.log.pending()[0]["id"]) == "done"
    assert len(exp.store.list_entries(None, 10)) == 1
    auto.policy.levels[exp_auto.RECEIPT_KIND] = "off"
    assert await exp_auto.propose_receipt_expense("Lidl", 700) == ""
    set_autonomy(None)
    assert await exp_auto.propose_receipt_expense("Lidl", 700) == ""


async def test_lidl_receipt_goes_through_autonomy_and_never_twice(tmp_path, exp, auto):
    cfg = LidlConfig(enabled=True)
    sync = LidlSync(cfg, LidlStore(tmp_path / "lidl.db"), lambda: None, expenses=exp)
    r = Receipt("T9", "2026-12-10", "Lidl", 1299, [])
    sync.store.add(r, "pending")
    await sync._auto_expense(r)
    assert sync.store.expense_status("T9") == "saved"
    assert exp.store.entry(ledger_uuid("T9"))["amount_cents"] == 1299
    assert sync.save_expense("T9") is None  # no second card or entry
    auto.policy.levels[exp_auto.RECEIPT_KIND] = "off"
    r2 = Receipt("T10", "2026-12-10", "Lidl", 500, [])
    sync.store.add(r2, "pending")
    await sync._auto_expense(r2)
    assert sync.store.expense_status("T10") == "pending"  # the old Save/Discard card flow stays


async def test_receipt_photo_books_expense_and_stocks_through_kitchen(tmp_path, exp, auto):
    kst = KitchenStore(tmp_path / "k.db", today=lambda: date(2026, 12, 10))
    kitchen = KitchenService(kst)
    register_kitchen(kitchen)
    kst.shopping_add("Butter")
    stock = receipt_stocker(kitchen)
    a = {"shop": "Edeka", "amount": "12.50", "date": "2026-12-10", "category": "groceries",
         "items": [{"name": "Butter", "qty": 1}]}  # fmt: skip
    msg = await photo_receipt(exp, None, "", a, stock)  # no chat needed: nothing to confirm
    assert "automatically" in msg
    assert exp.store.list_entries(None, 10)[0]["description"] == "Edeka"
    assert kst.total(kst.find_product("Butter").id, "pcs") == 1 and kst.shopping() == []  # ticked off
    kinds = {r["kind"] for r in auto.log.recent(5)}
    assert kinds == {exp_auto.RECEIPT_KIND, STOCK_KIND}
    kst.close()


async def test_receipt_photo_keeps_card_when_autonomy_off_or_not_groceries(exp, auto):
    sent = []

    class Chan:
        name = "app"

        async def send(self, m):
            sent.append(m)

    auto.policy.levels[exp_auto.RECEIPT_KIND] = "off"
    await photo_receipt(exp, Chan(), "c1", {"shop": "Edeka", "amount": "5", "category": "groceries"})
    await photo_receipt(exp, Chan(), "c1", {"shop": "Cinema", "amount": "9", "category": "fun"})
    assert len(sent) == 2 and exp.store.list_entries(None, 10) == []


# ---- A08 ----------------------------------------------------------------------------------------


def monthly(exp, desc, amounts):
    for i, c in enumerate(amounts):
        exp.add(desc, c, day=date(2026, 8 + i, 3), category="fun", source="chat")


async def test_price_change_tells_one_line_and_undo_dismisses(exp, auto):
    monthly(exp, "Streamflix", [999, 999, 999])
    await settle()
    assert auto.notify_.sent == []  # steady price: nothing
    exp.add("Streamflix", 1299, day=date(2026, 11, 3), category="fun")
    await settle()
    text, actions, _ = auto.notify_.sent[0]
    assert text == "Streamflix went from 9.99 to 12.99" and "Undo" in actions
    exp.add("Streamflix", 1299, day=date(2026, 12, 3), category="fun")
    await settle()
    assert len(auto.notify_.sent) == 1  # the new price is the baseline now: no repeat
    assert await auto.undo(auto.log.recent(1)[0]["id"]) == "undone"


async def test_price_change_ignores_habits_and_short_history(exp, auto):
    monthly(exp, "Streamflix", [999, 999])
    exp.add("Streamflix", 1299, day=date(2026, 10, 3))
    for i, c in enumerate([400, 400, 400]):  # same price, weekly-ish habit with a different amount
        exp.add("Bakery", c, day=date(2026, 12, 1 + i))
    exp.add("Bakery", 900, day=date(2026, 12, 6))
    await settle()
    assert auto.notify_.sent == []
    auto.policy.levels[exp_auto.PRICE_KIND] = "off"
    monthly(exp, "Musicbox", [500, 500, 500])
    exp.add("Musicbox", 700, day=date(2026, 11, 3))
    await settle()
    assert auto.notify_.sent == []


# ---- A07 ----------------------------------------------------------------------------------------


@pytest.fixture
def contracts_rig(tmp_path, auto):
    lib = LibraryStore(tmp_path / "state.db", tmp_path / "library", clock=lambda: NOW.timestamp())
    pw = PaperworkService(PaperworkStore(tmp_path / "pw.db"), tmp_path / "pending", lib, clock=lambda: NOW)
    cs = ContractService(ContractStore(tmp_path / "c.db"), None, lambda: NOW, 9, (30, 7))
    contract_auto.register(cs, pw)
    yield cs, pw, lib
    cs.store.close()
    pw.store.close()


def add_contract(cs, note, **kw):
    data = {"name": "Gym Plus", "provider": "Example Gym", "amount": "29.90", "start": "2026-01-15",
            "min_term": "12 months", "notice": "1 month", "renewal": "none", "note": note, **kw}  # fmt: skip
    return cs.add(data)


async def test_cancel_letter_asks_then_drafts_and_undo_removes(contracts_rig, auto):
    cs, pw, lib = contracts_rig
    c = add_contract(cs, "unused, cancel this")  # term end 2027-01-15, notice by 2026-12-15: 4 days left
    assert await cs.check(NOW) == 0
    assert len(auto.log.pending()) == 1 and "Gym Plus" in auto.notify_.sent[0][0]  # one ask card
    assert lib.list("paperwork") == []  # nothing until Do it
    await cs.check(NOW)
    assert len(auto.log.pending()) == 1  # asked once per term end
    rid = auto.log.pending()[0]["id"]
    assert await auto.approve(rid) == "done"
    (entry,) = lib.list("paperwork")
    text = lib.read_text(entry)
    assert "Cancellation of Gym Plus" in text and "2027-01-15" in text and "Example Gym" in text
    assert await auto.undo(rid) == "undone"
    assert lib.list("paperwork") == [] and c.id


async def test_cancel_letter_for_a_contract_name_with_a_slash_or_dots(contracts_rig, auto):
    """The library refuses file names with a separator or '..'; the draft must not fail on such a name."""
    cs, pw, lib = contracts_rig
    add_contract(cs, "cancel this", name="Power/Gas ..\\Home")
    await cs.check(NOW)
    assert await auto.approve(auto.log.pending()[0]["id"]) == "done"
    (entry,) = lib.list("paperwork")
    assert entry.path == "paperwork/cancellation-power-gas-home-2027-01-15.txt"
    assert "Power/Gas ..\\Home" in lib.read_text(entry)  # the letter keeps the real name


async def test_cancel_letter_needs_mark_deadline_and_level(contracts_rig, auto):
    cs, _, _ = contracts_rig
    add_contract(cs, "keep it")  # not marked
    add_contract(cs, "cancel", name="Far Away", start="2026-10-01", min_term="24 months")  # deadline far off
    add_contract(cs, "cancel", name="Done", cancelled_for="2027-01-15")  # notice already given
    await cs.check(NOW)
    assert auto.log.pending() == []
    add_contract(cs, "unused", name="Off one")
    auto.policy.levels[contract_auto.KIND] = "off"
    await cs.check(NOW)
    assert auto.log.pending() == []
    # the letter is never sent anywhere: it is a text file and the kind is capped at "ask"
    assert get_kind(contract_auto.KIND).cap == "ask"


async def test_intent_marks_a_contract_and_german_letter(contracts_rig, auto):
    cs, pw, lib = contracts_rig
    add_contract(cs, "keep it", intent="cancel")  # intent wins, note says nothing
    add_contract(cs, "cancel this", name="Other", intent="keep")  # legacy note fallback still marks
    assert contract_auto.marked("cancel") and contract_auto.marked("unused", "")
    assert not contract_auto.marked("keep", "all fine") and contract_auto.marked("keep", "kündigen!")
    contract_auto.register(cs, pw, lambda: "de")
    await cs.check(NOW)
    assert len(auto.log.pending()) == 2
    await auto.approve(auto.log.pending()[0]["id"])
    (entry,) = lib.list("paperwork")
    text = lib.read_text(entry)
    assert "Kündigung" in text and "Sehr geehrte" in text and "Dear Sir" not in text


# ---- A10 ----------------------------------------------------------------------------------------


def pdf_bytes() -> bytes:
    import io

    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (40, 60), "white").save(buf, "PDF")
    return buf.getvalue()


@pytest.fixture
def paper(tmp_path, auto):
    lib = LibraryStore(tmp_path / "state.db", tmp_path / "library", clock=lambda: NOW.timestamp())
    pw = PaperworkService(PaperworkStore(tmp_path / "pw.db"), tmp_path / "pending", lib, clock=lambda: NOW)
    paper_auto.register(pw, 0.85)
    yield pw
    pw.store.close()


def make_draft(pw: PaperworkService, confidence, **kw) -> Draft:
    f = fields_from_json(
        {"sender": "Example Energy", "type": "invoice", "date": "2026-12-01", "summary": "Bill",
         "confidence": confidence, **kw}
    )  # fmt: skip
    did, folder = pw._new_folder()
    p = Path(folder) / "00.pdf"
    p.write_bytes(pdf_bytes())
    d = Draft(did, NOW.isoformat(), f, [str(p)], "app")
    pw.store.put_draft(d)
    return d


def test_confidence_parsing_and_local_checks():
    assert fields_from_json({"confidence": 90}).confidence == 0.9
    assert fields_from_json({"confidence": "0.7"}).confidence == 0.7
    assert fields_from_json({"confidence": "high"}).confidence is None
    assert (
        paper_auto.confidence(Fields(sender="X", type="invoice", date="2026-01-01", confidence=0.95)) == 0.95
    )
    assert paper_auto.confidence(Fields(sender="X", type="other", date="2026-01-01", confidence=0.95)) == 0.5
    assert paper_auto.confidence(Fields(sender="", type="invoice", date="2026-01-01", confidence=0.95)) == 0.5
    assert paper_auto.confidence(Fields(sender="X", type="invoice", date="2026-01-01")) == 0.0


async def test_confident_scan_files_itself_and_undo_returns_it_to_the_queue(paper, auto):
    d = make_draft(paper, 0.95)
    assert await paper_auto.propose_file(paper, d) == "done"
    assert paper.store.drafts() == [] and len(paper.store.letters()) == 1
    letter = paper.store.letters()[0]
    assert letter.path.startswith("paperwork/invoice/2026/") and "Example Energy" in letter.path
    text, actions, _ = auto.notify_.sent[0]
    assert "Example Energy" in text and "Undo" in actions
    assert await auto.undo(auto.log.recent(1)[0]["id"]) == "undone"
    assert paper.store.letters() == []
    (back,) = paper.store.drafts()  # in the confirm queue again, with its pages
    assert back.fields.sender == "Example Energy" and Path(back.files[0]).exists()


async def test_low_confidence_or_off_keeps_the_confirm_card(paper, auto):
    assert await paper_auto.propose_file(paper, make_draft(paper, 0.6)) == ""
    assert await paper_auto.propose_file(paper, make_draft(paper, None)) == ""
    assert await paper_auto.propose_file(paper, make_draft(paper, 0.95, type="other")) == ""
    auto.policy.levels[paper_auto.KIND] = "off"
    assert await paper_auto.propose_file(paper, make_draft(paper, 0.99)) == ""
    assert paper.store.letters() == [] and len(paper.store.drafts()) == 4
    auto.policy.levels[paper_auto.KIND] = "ask"
    d = make_draft(paper, 0.99)
    assert await paper_auto.propose_file(paper, d) == "pending"
    assert paper.store.letters() == []
