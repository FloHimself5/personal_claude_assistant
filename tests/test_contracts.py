# ruff: noqa: E501
"""Subscriptions and contracts: notice maths, totals, suggestions (expenses, paperwork), reminders, inbox, API.
Fakes only: the expense and letter sources are plain callables."""

import asyncio
from datetime import date, datetime
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI

from personal_claude_assistant.app_api.api import app_api_router
from personal_claude_assistant.app_api.devices import DeviceStore
from personal_claude_assistant.channels.app_ch import AppChannel
from personal_claude_assistant.channels.app_log import AppLog
from personal_claude_assistant.config import ContractsConfig
from personal_claude_assistant.contracts.calc import monthly_cents, outlook, yearly_cents
from personal_claude_assistant.contracts.feature import (
    ADD,
    DISMISS,
    ContractsFeature,
    run_choice,
    suggestion_card,
)
from personal_claude_assistant.contracts.service import ContractError, ContractService
from personal_claude_assistant.contracts.store import ContractStore
from personal_claude_assistant.paperwork.schema import Fields, fields_from_json

NOW = datetime(2026, 12, 11, 10, 0)
TODAY = NOW.date()


def d(s: str) -> date:
    return date.fromisoformat(s)


# ---- notice maths ------------------------------------------------------------------------------------


def test_auto_renew_yearly_rolls_past_missed_deadline():
    o = outlook(d("2026-01-15"), "12 months", "3 months", "yearly", TODAY)
    # 2027-01-15 needs notice by 2026-10-15: missed, so the next term (2028-01-15) counts
    assert (o.end, o.notice_by, o.renews) == (d("2028-01-15"), d("2027-10-15"), True)


def test_minimum_term_then_monthly():
    o = outlook(d("2026-06-01"), "12 months", "1 month", "monthly", d("2027-06-20"))
    assert (o.end, o.notice_by, o.days_left) == (d("2027-08-01"), d("2027-07-01"), 11)


def test_notice_to_end_of_month():
    o = outlook(d("2026-02-10"), "24 months", "3 months", "none", TODAY, end_of_month=True)
    assert (o.end, o.notice_by) == (d("2028-02-10"), d("2027-10-31"))


def test_no_renewal_ends_and_cancelled():
    o = outlook(d("2024-01-01"), "12 months", "1 month", "none", TODAY)
    assert o.ended and o.notice_by is None
    o = outlook(d("2026-01-15"), "12 months", "3 months", "yearly", TODAY, cancelled_for=d("2028-01-15"))
    assert o.notice_by is None and o.days_left is None


def test_no_term_no_renewal_has_no_deadline():
    assert outlook(d("2026-01-01"), "", "1 month", "none", TODAY).end is None


def test_intervals_to_month_and_year():
    assert monthly_cents(1200, "yearly") == 100 and yearly_cents(999, "monthly") == 11988
    assert monthly_cents(3000, "quarterly") == 1000 and monthly_cents(500, "weekly") == 2167


# ---- service -----------------------------------------------------------------------------------------

RECURRING = [
    {"key": "netflix", "currency": "EUR", "count": 5, "sum_cents": 6995, "avg_cents": 1399, "first": "2026-07-03",
     "last": "2026-11-03", "months": 5, "cadence": "monthly", "min_cents": 1399, "max_cents": 1399},
    {"key": "supermarket", "currency": "EUR", "count": 9, "sum_cents": 40000, "avg_cents": 4444, "first": "2026-03-03",
     "last": "2026-11-28", "months": 9, "cadence": "monthly", "min_cents": 1200, "max_cents": 9900},
    {"key": "old service", "currency": "EUR", "count": 4, "sum_cents": 4000, "avg_cents": 1000, "first": "2025-01-03",
     "last": "2025-04-03", "months": 4, "cadence": "monthly", "min_cents": 1000, "max_cents": 1000},
    {"key": "lunch", "currency": "EUR", "count": 4, "sum_cents": 4000, "avg_cents": 1000, "first": "2026-10-01",
     "last": "2026-11-20", "months": 2, "cadence": "habit", "min_cents": 1000, "max_cents": 1000},
]  # fmt: skip


def letter(lid: int, **kw):
    f = Fields(sender="Example Mobile", type="contract", date="2026-03-01", amount=19.99, summary="Mobile plan",
               term="24 months", notice="3 months", **kw)  # fmt: skip
    return SimpleNamespace(id=lid, fields=f, path="paperwork/contract/2026/x.pdf")


@pytest.fixture
def sent():
    return []


@pytest.fixture
def svc(tmp_path, sent):
    async def post(text, lead, title):
        sent.append((text, lead, title))

    s = ContractService(
        ContractStore(tmp_path / "c.db"), post, lambda: NOW, 9, (30, 7),
        recurring=lambda n: RECURRING, letters=lambda: [letter(7)],
    )  # fmt: skip
    yield s
    s.store.close()


def test_add_validates_and_views(svc):
    c = svc.add({"name": "Gym", "category": "Gym", "amount": "29,90", "interval": "monthly",
                 "start": "2026-01-15", "min_term": "12 months", "notice": "1 month", "renewal": "monthly"})  # fmt: skip
    v = svc.view(c)
    assert c.amount_cents == 2990 and c.category == "gym"
    assert v["end"] == "2027-01-15" and v["notice_by"] == "2026-12-15" and v["days_left"] == 4
    for bad in ({"name": ""}, {"name": "x", "interval": "daily"}, {"name": "x", "start": "soon"},
                {"name": "x", "notice": "whenever"}, {"name": "x", "amount": -5}):  # fmt: skip
        with pytest.raises(ContractError):
            svc.add(bad)
    with pytest.raises(LookupError):
        svc.update(99, {"name": "y"})


def test_intent_validated_and_migrated(svc, tmp_path):
    c = svc.add({"name": "Gym", "amount": 10})
    assert c.intent == "keep"
    assert svc.update(c.id, {"intent": "cancel"}).intent == "cancel"
    with pytest.raises(ContractError):
        svc.update(c.id, {"intent": "maybe"})
    import sqlite3

    old = tmp_path / "old.db"
    db = sqlite3.connect(old)
    db.execute(
        "CREATE TABLE contracts (id INTEGER PRIMARY KEY, name TEXT NOT NULL, provider TEXT NOT NULL DEFAULT '',"
        " category TEXT NOT NULL DEFAULT 'other', amount_cents INTEGER NOT NULL DEFAULT 0,"
        " currency TEXT NOT NULL DEFAULT 'EUR', interval TEXT NOT NULL DEFAULT 'monthly',"
        " start TEXT NOT NULL DEFAULT '', min_term TEXT NOT NULL DEFAULT '', notice TEXT NOT NULL DEFAULT '',"
        " end_of_month INTEGER NOT NULL DEFAULT 0, renewal TEXT NOT NULL DEFAULT 'monthly',"
        " source TEXT NOT NULL DEFAULT 'manual', doc TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '',"
        " cancelled_for TEXT NOT NULL DEFAULT '', active INTEGER NOT NULL DEFAULT 1, created TEXT NOT NULL)"
    )
    db.execute("INSERT INTO contracts (name, created) VALUES ('Legacy', '2026-01-01')")
    db.commit()
    db.close()
    st = ContractStore(old)
    assert st.all()[0].intent == "keep"
    st.close()


def test_totals_by_category(svc):
    svc.add({"name": "Video", "category": "streaming", "amount": 12, "interval": "monthly"})
    svc.add({"name": "Cloud", "category": "software", "amount": 120, "interval": "yearly"})
    svc.add({"name": "Phone", "category": "phone", "amount": 20, "interval": "monthly"})
    old = svc.add({"name": "Old", "category": "phone", "amount": 99, "start": "2020-01-01", "min_term": "12 months",
                   "renewal": "none"})  # fmt: skip
    assert svc.look(old)["ended"]
    t = svc.totals()["totals"][0]
    assert (t["monthly_cents"], t["yearly_cents"]) == (4200, 50400)
    assert [r["category"] for r in t["by_category"]] == ["phone", "streaming", "software"]
    text = svc.overview_text()
    assert "Total EUR: 42.00/month, 504.00/year" in text and "Old" not in text


async def test_a_notice_that_could_not_be_posted_is_tried_again(svc, sent):
    svc.add(
        {"name": "Gym", "amount": 30, "start": "2026-01-15", "min_term": "12 months", "notice": "1 month"}
    )
    ok, now = svc.post, datetime.combine(TODAY, datetime.min.time()).replace(hour=10)

    async def down(*a):
        raise RuntimeError("no channel")

    svc.post = down
    with pytest.raises(RuntimeError):
        await svc.check(now)
    svc.post = ok
    assert (await svc.check(now), await svc.check(now)) == (1, 0)


def test_cancel_stops_reminders(svc):
    c = svc.add(
        {"name": "Gym", "amount": 30, "start": "2026-01-15", "min_term": "12 months", "notice": "1 month"}
    )
    assert svc.cancel(c.id).cancelled_for == "2027-01-15"
    assert svc.due_reminders(TODAY) == [] and svc.view(svc.get(c.id))["notice_by"] is None
    svc.cancel(c.id, undo=True)
    assert len(svc.due_reminders(TODAY)) == 1


def test_suggestion_from_recurring_expenses(svc):
    s = svc.suggestions()
    exp = [x for x in s if x["source"] == "expenses"]
    assert [x["name"] for x in exp] == ["Netflix"]  # varying amounts, stale and habits are left out
    n = exp[0]
    assert (n["amount_cents"], n["interval"], n["category"]) == (1399, "monthly", "streaming")
    assert "13.99" in n["text"] and svc.store.all() == []  # nothing added silently
    c = svc.accept("exp:netflix", {"notice": "1 month"})
    assert c.source == "expenses" and c.notice == "1 month"
    assert all(x["key"] != "exp:netflix" for x in svc.suggestions())


def test_suggestion_from_paperwork_prefills_term_and_notice(svc):
    p = [x for x in svc.suggestions() if x["source"] == "paperwork"][0]
    assert (p["name"], p["min_term"], p["notice"], p["start"]) == (
        "Example Mobile",
        "24 months",
        "3 months",
        "2026-03-01",
    )
    c = svc.accept(p["key"])
    assert c.doc == "paperwork:7" and c.amount_cents == 1999
    v = svc.view(c)
    assert v["end"] == "2028-03-01" and v["notice_by"] == "2027-12-01"
    assert not [x for x in svc.suggestions() if x["source"] == "paperwork"]


def test_dismissed_suggestion_stays_away(svc):
    svc.dismiss("exp:netflix")
    assert not [x for x in svc.suggestions() if x["key"] == "exp:netflix"]


def test_existing_contract_blocks_expense_suggestion(svc):
    svc.add({"name": "Netflix Premium", "amount": 14})
    assert not [x for x in svc.suggestions() if x["source"] == "expenses"]


def test_paperwork_fields_carry_term_and_notice():
    f = fields_from_json({"sender": "X", "type": "contract", "term": "12 Monate", "notice": "3 Monate"})
    assert (f.term, f.notice) == ("12 Monate", "3 Monate")
    assert fields_from_json({"sender": "X"}).term == ""


async def test_reminders_30_then_7_days_following_tiers(svc, sent):
    svc.add(
        {"name": "Gym", "amount": 30, "start": "2026-01-15", "min_term": "12 months", "notice": "1 month"}
    )
    # notice by 2026-12-15 = 4 days left: the 7-day lead is the smallest reached
    assert await svc.check(NOW) == 1 and await svc.check(NOW) == 0
    assert sent[0][1] == 7 and "Cancel Gym by 2026-12-15" in sent[0][0] and "2027-01-15" in sent[0][0]
    svc.add({"name": "Cloud", "amount": 5, "start": "2026-01-15", "min_term": "12 months", "notice": "2 weeks",
             "renewal": "yearly"})  # fmt: skip
    # not yet in the window: 2027-01-15 minus 14 days = 2027-01-01 (21 days left) -> 30-day lead
    assert await svc.check(NOW) == 1 and sent[1][1] == 30
    assert await svc.check(datetime(2026, 12, 11, 8, 0)) == 0  # before the reminder hour


def test_inbox_items_generic(svc):
    svc.add(
        {"name": "Gym", "amount": 30, "start": "2026-01-15", "min_term": "12 months", "notice": "1 month"}
    )
    items = svc.inbox_items()
    kinds = {i["id"].split(":")[1] for i in items}
    assert kinds == {"notice", "suggest"}
    assert all({"id", "kind", "title", "body", "open"} <= set(i) for i in items)


# ---- feature: cards, tools wiring, API ---------------------------------------------------------------


def test_card_and_choice(svc):
    s = svc.suggestions()[0]
    text, card = suggestion_card(s)
    assert "Add to subscriptions" in text and card.title == s["name"]
    assert "Added #1" in run_choice(svc, ADD, {"key": s["key"]})
    assert "gone" in run_choice(svc, ADD, {"key": s["key"]})
    assert "not suggest" in run_choice(svc, DISMISS, {"key": "exp:other"})


async def test_reminder_post_kinds(tmp_path):
    seen = []

    class Notify:
        async def send(self, text, actions, **kw):
            seen.append(kw)

    ctx = SimpleNamespace(get=lambda n: None, notify=Notify(), channels={}, data_dir=tmp_path, tz=None)
    feat = ContractsFeature()
    svc = feat.build(ctx, ContractsConfig())
    await svc.post("x", 30, "Contract notice")
    await svc.post("x", 7, "Contract notice")
    assert seen[0]["kind"] == "nudge" and seen[1]["kind"] == "time_critical" and seen[1]["open"] == "money"
    assert svc.suggestions() == []  # no expenses/paperwork: nothing to suggest, nothing breaks
    svc.store.close()


async def test_api(tmp_path, svc):
    log = AppLog(tmp_path / "app.db", keep_events=20)
    devices = DeviceStore(tmp_path / "app.db")
    code, _ = devices.new_code("42")
    token, _ = devices.redeem(code, "Pixel")
    auth = {"Authorization": f"Bearer {token}"}
    feat = ContractsFeature()
    feat.svc = svc
    app = FastAPI()
    app.include_router(app_api_router(AppChannel(log, "42"), devices, extra_routes=[feat.api_routes]))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        assert (await c.get("/api/v1/contracts")).status_code == 401
        r = await c.post("/api/v1/contracts", headers=auth, json={"name": "Gym", "amount": 30, "start": "2026-01-15",
                                                                    "min_term": "12 months", "notice": "1 month"})  # fmt: skip
        cid = r.json()["contract"]["id"]
        assert r.json()["contract"]["notice_by"] == "2026-12-15"
        assert (await c.post("/api/v1/contracts", headers=auth, json={"name": ""})).status_code == 400
        got = (await c.get("/api/v1/contracts", headers=auth)).json()
        assert len(got["contracts"]) == 1 and got["totals"][0]["monthly_cents"] == 3000
        assert {s["key"] for s in got["suggestions"]} == {"exp:netflix", "pw:7"}
        r = await c.patch(f"/api/v1/contracts/{cid}", headers=auth, json={"amount": 25, "cancelled": True})
        assert (
            r.json()["contract"]["amount_cents"] == 2500
            and r.json()["contract"]["cancelled_for"] == "2027-01-15"
        )
        assert (await c.patch("/api/v1/contracts/99", headers=auth, json={"name": "x"})).status_code == 404
        r = await c.post("/api/v1/contracts/suggestions/accept", headers=auth, json={"key": "exp:netflix"})
        assert r.json()["contract"]["name"] == "Netflix"
        assert (
            await c.post("/api/v1/contracts/suggestions/accept", headers=auth, json={"key": "exp:netflix"})
        ).status_code == 404
        await c.post("/api/v1/contracts/suggestions/dismiss", headers=auth, json={"key": "pw:7"})
        assert (await c.get("/api/v1/contracts", headers=auth)).json()["suggestions"] == []
        assert (await c.delete(f"/api/v1/contracts/{cid}", headers=auth)).json() == {"ok": True}
        assert (await c.delete(f"/api/v1/contracts/{cid}", headers=auth)).status_code == 404
    await asyncio.sleep(0)


def test_yearly_total_is_exact(svc):
    svc.add({"name": "Domain", "category": "software", "amount": 100, "interval": "yearly"})
    svc.add({"name": "Paper", "category": "news", "amount": 3, "interval": "weekly"})
    t = svc.totals()["totals"][0]
    assert t["yearly_cents"] == 10000 + 52 * 300
    assert {r["category"]: r["yearly_cents"] for r in t["by_category"]} == {"software": 10000, "news": 15600}


def test_a_contract_from_the_31st_keeps_its_day_after_a_short_month():
    end = lambda today: outlook(d("2026-01-31"), "", "", "monthly", d(today)).end  # noqa: E731
    assert [end(x) for x in ("2026-02-10", "2026-03-10", "2026-04-10", "2026-05-10")] == [
        d("2026-02-28"), d("2026-03-31"), d("2026-04-30"), d("2026-05-31"),
    ]  # fmt: skip
