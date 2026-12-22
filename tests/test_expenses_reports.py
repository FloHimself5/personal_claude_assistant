"""Expenses: receipt confirm card, shopping suggestion, monthly report (card, PDF, model sees totals only),
action-inbox items."""

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fakes import FakeChannel

from personal_claude_assistant.expenses import insights
from personal_claude_assistant.expenses.api_logic import suggest_payload
from personal_claude_assistant.expenses.reports import (
    MonthlyReport,
    build_report,
    card_for,
    comment_prompt,
    render_pdf,
)
from personal_claude_assistant.expenses.service import ExpenseService
from personal_claude_assistant.expenses.store import ExpenseStore
from personal_claude_assistant.expenses.tools import propose_receipt


@pytest.fixture
def s(tmp_path):
    svc = ExpenseService(ExpenseStore(tmp_path / "e.db"), "alex", {"alex": "Alex", "sam": "Sam"})
    svc.export_dir = tmp_path / "lib"
    svc.clock = lambda: 1_797_000_000.0
    for desc, amt, cat, day in (
        ("Rewe", 2340, "groceries", "2026-11-03"),
        ("Aldi", 3100, "groceries", "2026-11-10"),
        ("Lidl", 1900, "groceries", "2026-11-17"),
        ("Cinema", 1500, "fun", "2026-11-20"),
        ("Secret Surgery Dr Example", 9900, "health", "2026-11-21"),
        ("Misc", 500, "other", "2026-11-22"),
    ):
        svc.add(desc, amt, day=day, category=cat)
    return svc


def test_suggest_is_median_of_recent(s):
    assert suggest_payload(s)["amount_cents"] == 2340
    assert suggest_payload(s, "nothing")["amount_cents"] is None


def test_report_totals_and_model_sees_only_categories(s):
    r = build_report(s, 2026, 11)
    assert r["total_cents"] == 2340 + 3100 + 1900 + 1500 + 9900 + 500 and r["count"] == 6
    assert r["categories"][0]["key"] == "health" and len(r["top"]) == 5
    p = comment_prompt(r)
    assert "health" in p and "Secret Surgery" not in p and "Rewe" not in p and "alex" not in p.lower()
    text, card = card_for(r, "Health stood out.")
    assert card.kind == "report" and card.sections[0].lines == ["Health stood out."]


def test_pdf_is_written(s, tmp_path):
    out = render_pdf(build_report(s, 2026, 11), tmp_path / "r" / "2026-11.pdf")
    assert out.read_bytes().startswith(b"%PDF")


async def test_monthly_runs_once_on_the_first(s, tmp_path):
    posted, prompts = [], []

    async def post(text, card):
        posted.append((text, card))

    async def comment(prompt):
        prompts.append(prompt)
        return "Two sentences. Here."

    state = tmp_path / "state.json"
    mr = MonthlyReport(s, post, comment, state, hour=8)
    early = datetime(2026, 12, 1, 7, 0, tzinfo=UTC)
    assert mr.due(early) is None and mr.due(datetime(2026, 12, 2, 9, 0, tzinfo=UTC)) is None
    due = mr.due(datetime(2026, 12, 1, 9, 0, tzinfo=UTC))
    assert due == (2026, 11)
    assert await mr.run_once(*due) is True
    assert mr.due(datetime(2026, 12, 1, 9, 5, tzinfo=UTC)) is None  # once per month
    assert json.loads(state.read_text())["done"] == ["2026-11"]
    assert len(posted) == 1 and len(prompts) == 1
    pdfs = list(Path(tmp_path / "lib").rglob("2026-11.pdf"))
    assert len(pdfs) == 1
    assert mr.due(datetime(2027, 1, 1, 9, 0, tzinfo=UTC)) == (2026, 12)
    assert await mr.run_once(2026, 12) is False  # an empty month sends nothing


async def test_receipt_card_saves_only_after_confirm(s):
    ch = FakeChannel()
    await propose_receipt(
        s, ch, "c", {"shop": "Edeka", "amount": 12.5, "date": "2026-12-01", "category": "Groceries"}
    )
    assert not [e for e in s.store.list_entries("household", 50) if e["description"] == "Edeka"]
    assert ch.actions and ch.actions[0][1] == ["Save", "Discard"]
    with pytest.raises(ValueError):
        await propose_receipt(s, ch, "c", {"shop": "", "amount": 0})


def test_inbox_items_money(s):
    items = insights.inbox_items(s)
    assert [i["id"] for i in items] == ["money:uncategorized"] and items[0]["open"] == "money"
    s.add("Rent share", 500000, day="2026-11-01", payer="sam", category="home")
    kinds = {i["id"].split(":")[1] for i in insights.inbox_items(s)}
    assert "settle" in kinds


async def test_receipt_save_button_saves(s):
    ch = FakeChannel()
    await propose_receipt(s, ch, "c", {"shop": "Edeka", "amount": "12,50", "category": "groceries"})
    await ch.on_action("Save")
    got = [e for e in s.store.list_entries("household", 50) if e["description"] == "Edeka"]
    assert len(got) == 1 and got[0]["amount_cents"] == 1250 and got[0]["source"] == "receipt"


async def test_confirmed_receipt_feeds_kitchen_stock(s):
    ch = FakeChannel()
    got: list = []

    async def stock(items):
        got.append(items)

    items = [{"name": "Milk", "qty": 2, "unit": "l"}, {"name": " "}, "junk", {"name": "Bread"}]
    await propose_receipt(
        s, ch, "c", {"shop": "Lidl", "amount": 9, "category": "groceries", "items": items}, stock
    )
    assert got == []  # nothing before the user confirms
    await ch.on_action("Save")
    assert got == [[{"name": "Milk", "qty": 2, "unit": "l"}, {"name": "Bread"}]]


async def test_discarded_receipt_does_not_touch_stock(s):
    ch = FakeChannel()
    got: list = []

    async def stock(items):
        got.append(items)

    await propose_receipt(s, ch, "c", {"shop": "Lidl", "amount": 9, "items": [{"name": "Milk"}]}, stock)
    await ch.on_action("Discard")
    assert got == []


def test_monthly_report_missed_on_the_first_is_caught_up(s, tmp_path):
    state = tmp_path / "state.json"
    mr = MonthlyReport(s, None, None, state)
    assert mr.due(datetime(2027, 1, 2, 9, 0, tzinfo=UTC)) is None  # never ran before: starts on a 1st
    state.write_text(json.dumps({"done": ["2026-11"]}))
    assert mr.due(datetime(2027, 1, 2, 7, 0, tzinfo=UTC)) is None
    assert mr.due(datetime(2027, 1, 2, 9, 0, tzinfo=UTC)) == (2026, 12)
    assert mr.due(datetime(2027, 1, 8, 9, 0, tzinfo=UTC)) is None
    state.write_text(json.dumps({"done": ["2026-11", "2026-12"]}))
    assert mr.due(datetime(2027, 1, 2, 9, 0, tzinfo=UTC)) is None
