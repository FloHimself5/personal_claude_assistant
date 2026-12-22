# ruff: noqa: E501
"""Expense cost analysis: query/aggregate layer, periods, recategorizer, tools, /money, dashboard page, app API."""

from datetime import date, datetime

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from personal_claude_assistant.app_api.api import app_api_router
from personal_claude_assistant.app_api.devices import DeviceStore
from personal_claude_assistant.channels.app_ch import AppChannel
from personal_claude_assistant.channels.app_log import AppLog
from personal_claude_assistant.config import Settings
from personal_claude_assistant.core.sessions import SessionStore
from personal_claude_assistant.dashboard.app import create_app
from personal_claude_assistant.dashboard.context import DashboardContext
from personal_claude_assistant.dashboard.health import LogBuffer
from personal_claude_assistant.delegation.store import JobStore
from personal_claude_assistant.expenses import analysis, insights
from personal_claude_assistant.expenses.analysis import Filters
from personal_claude_assistant.expenses.commands import run_money
from personal_claude_assistant.expenses.feature import ExpensesFeature
from personal_claude_assistant.expenses.periods import parse_period
from personal_claude_assistant.expenses.service import ExpenseService
from personal_claude_assistant.expenses.store import ExpenseStore
from personal_claude_assistant.expenses.tools_analysis import analysis_tools
from personal_claude_assistant.todos.store import TodoStore
from personal_claude_assistant.usage.events import UsageStore

TODAY = date(2026, 12, 11)
PEOPLE = {"alex": "Alex", "sam": "Sam"}
ROWS = [  # day, description, cents, payer, category
    ("2026-01-10", "Netflix 01/26", 1299, "alex", "fun"),
    ("2026-02-10", "Netflix 02/26", 1299, "alex", "fun"),
    ("2026-03-10", "Netflix 03/26", 1299, "alex", "fun"),
    ("2026-01-15", "Rewe Einkauf", 4000, "sam", "groceries"),
    ("2026-02-16", "Rewe Einkauf", 6000, "sam", "groceries"),
    ("2026-02-20", "Hotel Lisbon", 30000, "alex", "trip"),
    ("2026-03-05", "Zahnarzt", 8000, "sam", "other"),
    ("2026-03-06", "xyzzy thing", 500, "sam", "other"),
    ("2026-03-07", "Pizza =cmd()", 2000, "alex", "restaurant"),
]


@pytest.fixture
def s(tmp_path):
    svc = ExpenseService(ExpenseStore(tmp_path / "e.db"), "alex", PEOPLE, notify_others=False)
    svc.clock = lambda: datetime(2026, 12, 11, 12).timestamp()
    svc.store.upsert_group({"id": "old", "name": "Old", "kind": "trip", "archived": 1})
    svc.store.add_members("old", list(PEOPLE.items()))
    for day, desc, cents, payer, cat in ROWS:
        svc.add(desc, cents, day=day, payer=payer, category=cat, group="old", source="import")
    svc.add("Rent", 70000, day="2026-03-01", group="household", category="home")
    svc.add("Refund", 1000, day="2026-03-09", group="household", type="income", category="home")
    svc.mark_paid("sam", "alex", 500, group="household")
    return svc


def test_periods():
    p = lambda t: parse_period(t, TODAY)  # noqa: E731
    assert p("2025")[:2] == ("2025-01-01", "2025-12-31")
    assert p("last month")[:2] == ("2026-11-01", "2026-11-30")
    assert p("this year")[:2] == ("2026-01-01", "2026-12-31")
    assert p("jan-mar")[:2] == ("2026-01-01", "2026-03-31")
    assert p("Jan–Mär 2025")[:2] == ("2025-01-01", "2025-03-31")
    assert p("2025-03")[:2] == ("2025-03-01", "2025-03-31")
    assert p("letzten monat")[:2] == ("2026-11-01", "2026-11-30")
    assert p("q1")[:2] == ("2026-01-01", "2026-03-31")
    assert p("last 30 days")[:2] == ("2026-11-12", "2026-12-11")
    assert parse_period("last month", date(2026, 1, 5))[:2] == ("2025-12-01", "2025-12-31")
    assert p("gibberish") is None and p("") is None


def test_query_sort_filter_paging_and_default_scope(s):
    f = Filters()
    top = analysis.query_entries(s.store, f, "amount", True, 3)
    assert [r["description"] for r in top["rows"]] == ["Rent", "Hotel Lisbon", "Zahnarzt"]
    assert top["total"] == 11 and top["more"] == 8 and top["offset"] == 0  # transfer excluded, refund counted
    page2 = analysis.query_entries(s.store, f, "amount", True, 3, 3)
    assert page2["rows"][0]["description"] == "Rewe Einkauf"
    asc = analysis.query_entries(s.store, f, "amount", False, 1)
    assert (
        asc["rows"][0]["description"] == "Refund" and asc["rows"][0]["value"] == -1000
    )  # income is negative
    assert analysis.query_entries(s.store, Filters(type="transfer"), "date")["total"] == 1
    assert analysis.query_entries(s.store, Filters(type="any"), "date")["total"] == 12
    assert analysis.query_entries(s.store, Filters(group="household"), "date")["total"] == 2
    for f2, n in (
        (Filters(category="groceries"), 2), (Filters(payer="sam"), 4), (Filters(text="rewe einkauf"), 2),
        (Filters(text="NETFLIX"), 3), (Filters(since="2026-02-01", until="2026-02-28"), 3),
        (Filters(min_cents=30000), 2), (Filters(max_cents=500), 2), (Filters(text="%"), 0),
    ):  # fmt: skip
        assert analysis.query_entries(s.store, f2, "date")["total"] == n, f2
    with pytest.raises(ValueError):
        analysis.query_entries(s.store, f, "amount; DROP TABLE entries")
    with pytest.raises(ValueError):
        analysis.query_entries(s.store, Filters(type="bogus"))
    assert analysis.query_entries(s.store, Filters(text="x' OR '1'='1"), "date")["total"] == 0
    cat = analysis.query_entries(s.store, f, "category", False, 2)
    assert [r["category"] for r in cat["rows"]] == ["fun", "fun"] or cat["rows"][0]["category"] <= cat[
        "rows"
    ][1]["category"]


def test_member_share_and_paid_vs_consumed(s):
    mine = analysis.query_entries(s.store, Filters(member="alex"), "amount", True, 1)["rows"][0]
    assert mine["description"] == "Rent" and mine["value"] == 35000
    assert (
        analysis.aggregate(s.store, Filters(member="sam", category="home"), "category")[0]["sum_cents"]
        == 34500
    )
    rows = {r["member"]: r for r in analysis.paid_vs_consumed(s.store, Filters(group="household"))}
    assert rows["alex"]["paid_cents"] == 69000 and rows["alex"]["consumed_cents"] == 34500
    assert rows["alex"]["net_cents"] + rows["sam"]["net_cents"] == 0


def test_aggregate_all_dimensions(s):
    f = Filters()
    by = {r["key"]: r for r in analysis.aggregate(s.store, f, "category")}
    assert (
        by["groceries"]["sum_cents"] == 10000
        and by["groceries"]["count"] == 2
        and by["groceries"]["avg_cents"] == 5000
    )
    assert by["home"]["sum_cents"] == 69000  # rent minus refund
    assert analysis.aggregate(s.store, f, "category")[0]["key"] == "home"  # biggest first
    months = analysis.aggregate(s.store, f, "month")
    assert [r["key"] for r in months] == ["2026-01", "2026-02", "2026-03"]
    assert analysis.aggregate(s.store, f, "payer", "count")[0]["value"] == 7
    assert {r["key"] for r in analysis.aggregate(s.store, f, "weekday")} <= set(analysis.WEEKDAYS)
    desc = {r["key"]: r for r in analysis.aggregate(s.store, f, "description_normalized")}
    assert desc["netflix"]["count"] == 3
    avg = analysis.aggregate(s.store, f, "category", "avg")
    assert next(r for r in avg if r["key"] == "groceries")["value"] == 5000
    with pytest.raises(ValueError):
        analysis.aggregate(s.store, f, "bogus")
    with pytest.raises(ValueError):
        analysis.aggregate(s.store, f, "category", "median")


def test_recurring_mom_top(s):
    rec = analysis.recurring_like(s.store, Filters())
    assert (
        [r["key"] for r in rec] == ["netflix"]
        and rec[0]["cadence"] == "monthly"
        and rec[0]["sum_cents"] == 3897
    )
    assert analysis.recurring_like(s.store, Filters(), min_count=2)[0]["key"] in ("netflix", "rewe einkauf")
    mom = analysis.month_over_month(s.store, Filters(group="old"))
    assert (
        mom[0]["delta_cents"] is None and mom[1]["delta_cents"] == mom[1]["sum_cents"] - mom[0]["sum_cents"]
    )
    assert mom[1]["delta_pct"] is not None
    assert [r["description"] for r in analysis.top_expenses(s.store, Filters(), 2)] == [
        "Rent",
        "Hotel Lisbon",
    ]


def test_make_filters(s):
    f = insights.make_filters(
        s, period="jan-mar", payer="Sam", member=True, min_amount="12,50", group="old", category="Fun"
    )
    assert (f.since, f.until, f.payer, f.member, f.min_cents, f.group) == (
        "2026-01-01",
        "2026-03-31",
        "sam",
        "alex",
        1250,
        "old",
    )
    assert insights.make_filters(s, group="all").group is None
    with pytest.raises(ValueError):
        insights.make_filters(s, period="whenever")
    with pytest.raises(ValueError):
        insights.make_filters(s, since="01.02.2026")
    with pytest.raises(LookupError):
        insights.make_filters(s, payer="nobody")


def test_recategorize_preview_apply_and_undo(s):
    plan = insights.recategorize_plan(s)
    assert {p["description"]: p["new"] for p in plan} == {"Zahnarzt": "health"}  # xyzzy stays unsure
    assert s.store.entry(plan[0]["id"])["category"] == "other"  # dry run wrote nothing
    assert insights.apply_recategorize(s, plan) == 1
    e = s.store.entry(plan[0]["id"])
    assert e["category"] == "health" and [ev["kind"] for ev in s.store.events(e["id"])][-1] == "edit"
    assert s.store.pending_notices("sam") == []  # quiet
    assert s.undo(e["id"])["category"] == "other"
    assert insights.recategorize_plan(s)  # back in the plan
    assert "would move" in insights.recat_summary(plan, False) and "moved" in insights.recat_summary(
        plan, True
    )
    assert insights.recat_summary([], False) == "Nothing to re-categorise."


def test_category_rules_extended():
    from personal_claude_assistant.expenses.categories import categorize

    for text, cat in (
        ("Mensa Mittag", "restaurant"), ("Zalando Schuhe", "shopping"), ("Vodafone Handyvertrag", "home"),
        ("Flixbus Berlin", "transport"), ("Ferienwohnung Anzahlung", "trip"), ("Tierarzt Kater", "health"),
        ("Reisekasse", "trip"), ("Sparkasse Gebühr", "other"),
    ):  # fmt: skip
        assert categorize(text)[0] == cat, text


async def call(tools, name, args):
    t = next(t for t in tools if t.name == name)
    return (await t.handler(args))["content"][0]["text"]


async def test_tools_tables_capped_and_safe(s):
    tools = analysis_tools(s)
    out = await call(tools, "expenses_query", {"view": "top", "limit": 2})
    assert "Rent" in out.splitlines()[1] and "more" in out
    out = await call(tools, "expenses_query", {"text": "rewe", "sort_by": "amount", "limit": 1})
    assert out.startswith("2 match") and "1 more" in out
    assert "groceries" in await call(
        tools, "expenses_query", {"view": "breakdown", "by": "category", "period": "2026"}
    )
    assert "%" in await call(
        tools, "expenses_query", {"view": "breakdown", "extra": "month_over_month", "group": "old"}
    )
    assert "paid" in await call(tools, "expenses_query", {"view": "breakdown", "extra": "paid_vs_consumed"})
    assert "netflix" in await call(tools, "expenses_query", {"view": "recurring"})
    assert "Rent" in await call(tools, "expenses_query", {"view": "recent"})
    assert "groceries" in await call(
        tools, "expenses_query", {"view": "summary", "by": "category", "mine": True}
    )
    assert (await call(tools, "expenses_query", {"view": "bogus"})).startswith("Error")
    assert (await call(tools, "expenses_query", {"period": "never"})).startswith("Error")
    assert (await call(tools, "expenses_query", {"sort_by": "1; drop"})).startswith("Error")
    # cap: a huge limit is clamped to 50 rows
    for i in range(60):
        s.add(f"bulk {i}", 100 + i, day="2026-04-01", category="other", notify=False)
    out = await call(tools, "expenses_query", {"limit": 500})
    assert len(out.splitlines()) <= 52 and "more" in out


async def test_tool_set_category_and_recategorize(s):
    tools = analysis_tools(s)
    assert "would become" in await call(
        tools, "expense_set_category", {"pattern": "netflix", "category": "streaming"}
    )
    assert s.store.list_entries(None, 100)[0]["category"] != "streaming"
    assert "set on 3" in await call(
        tools, "expense_set_category", {"pattern": "netflix", "category": "Streaming", "confirm": True}
    )
    assert analysis.aggregate(s.store, Filters(category="streaming"), "category")[0]["count"] == 3
    one = insights.find_entries(s, "zahnarzt")[0]["id"]
    assert "set on 1" in await call(tools, "expense_set_category", {"id": one[:8], "category": "health"})
    assert "Error" in await call(tools, "expense_set_category", {"category": "x"})
    assert "would move" not in await call(tools, "expense_recategorize", {})  # nothing left to move


def test_money_subcommands(s):
    assert run_money(s, "top 2").splitlines()[1].count("|") == 4
    assert "Rent" in run_money(s, "top 1 2026-03") or "Rent" in run_money(s, "top 1 jan-mar")
    assert "home" in run_money(s, "by category 2026")
    assert "2026-03" in run_money(s, "by month this year") and "paid" in run_money(s, "by person")
    assert "Hotel" in run_money(s, "find hotel") and "No matching" in run_money(s, "find nothingmatches")
    assert "netflix" in run_money(s, "recurring")
    assert run_money(s, "by").startswith("Usage") and run_money(s, "top 3 whenever").startswith("Error")
    assert "would move" in run_money(s, "recategorize") and "moved" in run_money(s, "recategorize apply")


@pytest.fixture
def dash(s, tmp_path):
    db = tmp_path / "state.db"
    ctx = DashboardContext(
        settings=Settings(data_dir=tmp_path), usage_store=UsageStore(db), job_store=JobStore(db), registry={},
        todo_store=TodoStore(db), session_store=SessionStore(db), health=LogBuffer(), token="tok",
        started_at=datetime.now().astimezone(),
    )  # fmt: skip
    app = create_app(ctx)
    f = ExpensesFeature()
    f.svc = s
    f.dashboard_routes(app)
    with TestClient(app) as c:
        yield c


def test_dashboard_page_sort_filter_export(dash):
    assert dash.get("/expenses").status_code == 401 and dash.get("/expenses/export.csv").status_code == 401
    assert dash.get("/login", params={"token": "tok"}, follow_redirects=False).status_code == 303
    r = dash.get("/expenses?sort=amount&order=desc")
    assert r.status_code == 200 and "<svg" in r.text and "Rent" in r.text and "By category" in r.text
    assert r.text.index("Rent") < r.text.index("Hotel Lisbon")
    r = dash.get("/expenses?sort=amount&order=asc&q=rewe")
    assert "Netflix" not in r.text and "Rewe Einkauf" in r.text
    assert "No entries" not in dash.get("/expenses?period=2026&payer=sam").text
    assert (
        "does not" not in dash.get("/expenses?period=whenever").text
        and "do not understand" in dash.get("/expenses?period=whenever").text
    )
    assert "<script" not in dash.get("/expenses?q=%3Cscript%3E").text
    stats = dash.get("/expenses/stats")
    assert stats.status_code == 200 and "Last 12 months" in stats.text and "Largest entries" in stats.text
    r = dash.get("/expenses/export.csv?q=pizza")
    assert (
        r.headers["content-type"].startswith("text/csv") and "attachment" in r.headers["content-disposition"]
    )
    lines = r.text.strip().splitlines()
    assert lines[0].startswith("date,description") and len(lines) == 2
    assert "'=cmd()" in lines[1] or "'Pizza" in lines[1] or "Pizza =cmd()" in lines[1]
    assert len(dash.get("/expenses/export.csv").text.strip().splitlines()) == 12
    assert dash.get("/expenses/export.csv?period=nope").status_code == 400
    assert 'href="/expenses"' in dash.get("/").text


async def test_app_api_query_breakdown_top(tmp_path, s):
    f = ExpensesFeature()
    f.svc = s
    log = AppLog(tmp_path / "app.db", keep_events=20)
    devices = DeviceStore(tmp_path / "app.db")
    app = FastAPI()
    app.include_router(
        app_api_router(
            AppChannel(log, "42"), devices, features={"expenses": True}, extra_routes=[f.api_routes]
        )
    )
    code, _ = devices.new_code("42")
    token, _ = devices.redeem(code, "Pixel")
    h = {"Authorization": f"Bearer {token}"}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        assert (await c.get("/api/v1/money/query")).status_code == 401
        q = (
            await c.get(
                "/api/v1/money/query", params={"sort": "amount", "limit": 2, "period": "2026"}, headers=h
            )
        ).json()
        assert (
            [r["description"] for r in q["rows"]] == ["Rent", "Hotel Lisbon"]
            and q["more"] == 9
            and q["rows"][0]["payer_name"]
        )
        b = (await c.get("/api/v1/money/breakdown", params={"by": "month"}, headers=h)).json()
        assert [r["key"] for r in b["rows"]] == ["2026-01", "2026-02", "2026-03"]
        assert (await c.get("/api/v1/money/breakdown", params={"mom": 1}, headers=h)).json()["months"]
        assert (await c.get("/api/v1/money/breakdown", params={"persons": 1}, headers=h)).json()["persons"]
        assert (await c.get("/api/v1/money/breakdown", params={"recurring": 1}, headers=h)).json()[
            "recurring"
        ][0]["key"] == "netflix"
        t = (await c.get("/api/v1/money/top", params={"n": 1}, headers=h)).json()
        assert len(t["rows"]) == 1 and t["rows"][0]["description"] == "Rent"
        assert (await c.get("/api/v1/money/query", params={"period": "nope"}, headers=h)).status_code == 400
        assert (await c.get("/api/v1/money/query", params={"payer": "zed"}, headers=h)).status_code == 404
        assert (await c.get("/api/v1/money/query", params={"sort": "x"}, headers=h)).status_code == 400


def test_month_names_without_a_year_mean_the_latest_one():
    jan = date(2027, 1, 2)
    assert parse_period("december", jan)[:2] == ("2026-12-01", "2026-12-31")
    assert parse_period("january", jan)[:2] == ("2027-01-01", "2027-01-31")
    assert parse_period("oct-dec", jan)[:2] == ("2026-10-01", "2026-12-31")
    assert parse_period("december 2027", jan)[:2] == ("2027-12-01", "2027-12-31")


def test_stats_page_sums_twelve_months_not_thirteen(tmp_path):
    from personal_claude_assistant.expenses.web import stats_view

    svc = ExpenseService(ExpenseStore(tmp_path / "s.db"), "alex", {"alex": "Alex"})
    for m in range(1, 13):
        svc.add("Rent", 10000, day=date(2026, m, 1))
    svc.add("Rent", 10000, day=date(2027, 1, 1))
    d = stats_view(svc, date(2027, 1, 15))
    assert d["year_count"] == 12 and "1200.00" in d["year_total"]
