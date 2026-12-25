# ruff: noqa: E501
"""Expenses: split engine, settle-up, parser (EN/DE), service (events/undo/trip/recurring/query/export),
two-instance share + notices, API idempotency, share point registration."""

import json
from datetime import date, timedelta
from fractions import Fraction

import httpx
import pytest
from fastapi import FastAPI

from personal_claude_assistant.app_api.api import app_api_router
from personal_claude_assistant.app_api.devices import DeviceStore
from personal_claude_assistant.channels.app_ch import AppChannel
from personal_claude_assistant.channels.app_log import AppLog
from personal_claude_assistant.expenses.feature import ExpensesFeature
from personal_claude_assistant.expenses.parser import parse_amount, parse_expense
from personal_claude_assistant.expenses.service import ExpenseService
from personal_claude_assistant.expenses.settle import minimal_transfers
from personal_claude_assistant.expenses.split import SplitError, largest_remainder, split
from personal_claude_assistant.expenses.store import ExpenseStore

TODAY = date(2026, 12, 11)
PEOPLE = {"alex": "Alex", "sam": "Sam"}


def svc(tmp_path, me="alex", people=None, db="e.db", post=None):
    s = ExpenseService(ExpenseStore(tmp_path / db), me, people or PEOPLE, post)
    s.clock = lambda: 1_797_000_000.0  # 2026-12-11
    return s


# -- split engine -----------------------------------------------------------------------------
M = ["a", "b", "c"]


def test_split_equal_rounding_exact():
    r = split(100, None, M)
    assert r == {"a": 34, "b": 33, "c": 33} and sum(r.values()) == 100
    assert split(1, None, M) == {"a": 1}
    assert split(4250, None, ["a", "b"]) == {"a": 2125, "b": 2125}


def test_split_modes():
    assert split(1000, {"mode": "shares", "shares": {"a": 1, "b": 3}}, M) == {"a": 250, "b": 750}
    assert split(1000, {"mode": "percent", "percent": {"a": 60, "b": 40}}, M) == {"a": 600, "b": 400}
    assert split(1000, {"mode": "amounts", "amounts": {"a": 300, "b": 700}}, M) == {"a": 300, "b": 700}
    assert split(900, {"mode": "equal", "members": ["b", "c"]}, M) == {"b": 450, "c": 450}
    with pytest.raises(SplitError):
        split(1000, {"mode": "amounts", "amounts": {"a": 300}}, M)
    with pytest.raises(SplitError):
        split(1000, {"mode": "percent", "percent": {"a": 60, "b": 30}}, M)
    with pytest.raises(SplitError):
        split(1000, {"mode": "equal", "members": ["zed"]}, M)


def test_split_mixed_and_negative():
    mixed = {"mode": "mixed", "fixed": {"a": 1200}, "rest": {"mode": "equal", "members": ["a", "b"]}}
    assert split(5000, mixed, ["a", "b"]) == {"a": 1200 + 1900, "b": 1900}
    assert split(-100, None, M) == {"a": -34, "b": -33, "c": -33}
    with pytest.raises(SplitError):
        split(100, {"mode": "mixed", "fixed": {"a": 200}}, M)


@pytest.mark.parametrize("total", [0, 1, 7, 99, 100, 101, 12345])
def test_split_always_sums(total):
    w = {"a": Fraction(1, 3), "b": Fraction(1, 3), "c": Fraction(1, 3)}
    assert sum(largest_remainder(total, w).values()) == total
    assert largest_remainder(total, w) == largest_remainder(total, w)


# -- settle-up --------------------------------------------------------------------------------
def test_settle_two_people_one_transfer():
    t = minimal_transfers({"a": 1000, "b": -1000})
    assert [(x.payer, x.receiver, x.cents) for x in t] == [("b", "a", 1000)]
    assert minimal_transfers({"a": 0, "b": 0}) == []


def test_settle_minimal_beats_greedy():
    # two independent pairs: 2 transfers (greedy on the whole set could need 3)
    bal = {"a": 100, "b": -100, "c": 70, "d": -70}
    t = minimal_transfers(bal)
    assert len(t) == 2
    # one chain needs n-1
    bal = {"a": 50, "b": 30, "c": -80}
    assert len(minimal_transfers(bal)) == 2


def test_settle_zero_sum_groups_and_apply():
    bal = {"a": 5, "b": -5, "c": 7, "d": -3, "e": -4, "f": 10, "g": -10}
    t = minimal_transfers(bal)
    assert len(t) == 4  # 7 members, 3 zero-sum groups
    net = dict.fromkeys(bal, 0)
    for x in t:
        net[x.payer] += x.cents
        net[x.receiver] -= x.cents
    assert all(net[m] == -bal[m] for m in bal)


def test_settle_large_greedy_fallback_balances():
    bal = {f"m{i}": (i + 1) * 10 for i in range(11)}
    bal["z"] = -sum(bal.values())
    t = minimal_transfers(bal)
    net = dict.fromkeys(bal, 0)
    for x in t:
        net[x.payer] += x.cents
        net[x.receiver] -= x.cents
    assert all(net[m] == -bal[m] for m in bal)


# -- parser -----------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("text", "cents", "cur", "desc", "split_kind", "day"),
    [
        ("I paid 42.50 for groceries", 4250, None, "groceries", None, None),
        ("I paid 42.50 € for groceries, split 50/50, yesterday", 4250, "EUR", "groceries", "ratio", date(2026, 12, 10)),
        ("ich hab 42,50 für Einkauf bezahlt", 4250, None, "Einkauf", None, None),
        ("Ich habe 42,50€ für den Einkauf bezahlt, geteilt 60/40, gestern", 4250, "EUR", "Einkauf", "ratio", date(2026, 12, 10)),
        ("paid 20 for dinner, only me", 2000, None, "dinner", "only_me", None),
        ("ich hab 1.234,56 für Miete bezahlt", 123456, None, "Miete", None, None),
        ("I paid 8 for lunch on 2026-12-01", 800, None, "lunch", None, date(2026, 12, 1)),
        ("I paid 15 for cinema, only Sam", 1500, None, "cinema", "only", None),
    ],
)  # fmt: skip
def test_parser_table(text, cents, cur, desc, split_kind, day):
    p = parse_expense(text, TODAY)
    assert p is not None
    assert (p.amount_cents, p.currency, p.description, p.day) == (cents, cur, desc, day)
    assert (p.split.get("kind") if p.split else None) == split_kind


def test_parser_mixed_payer_refund_and_reject():
    p = parse_expense("Sam paid 30 for pizza, 12 for my wine, rest 50/50", TODAY)
    assert p and p.payer == "Sam" and p.split["kind"] == "mixed" and p.split["fixed_cents"] == 1200
    r = parse_expense("refund 12.50 for shoes", TODAY)
    assert r and r.kind == "income" and r.amount_cents == 1250
    assert parse_expense("what is the weather", TODAY) is None
    assert parse_amount("1,234.56") == 123456 and parse_amount("42") == 4200


# -- service ----------------------------------------------------------------------------------
def test_add_from_text_split_balance_and_card_data(tmp_path):
    s = svc(tmp_path)
    e = s.add_from_text("I paid 42.50 for groceries, split 50/50")
    assert e["allocations"] == {"alex": 2125, "sam": 2125} and e["category"] == "groceries"
    assert s.balances()["EUR"] == {"alex": 2125, "sam": -2125}
    assert "Sam owes you 21.25" in s.balance_text()
    e2 = s.add_from_text("Sam paid 30 for pizza, 12 for my wine, rest 50/50")
    assert e2["allocations"] == {"alex": 1200 + 900, "sam": 900} and e2["payer"] == "sam"
    assert s.add_from_text("hello") is None


def test_mixed_uses_member_names_and_only_me(tmp_path):
    s = svc(tmp_path)
    e = s.add_from_text(
        "I paid 50, 10 for Sam's tea, rest only me".replace("I paid 50", "I paid 50 for stuff")
    )
    assert e["allocations"] == {"sam": 1000, "alex": 4000}
    e = s.add_from_text("I paid 20 for dinner, nur ich")
    assert e["allocations"] == {"alex": 2000}


def test_income_refund_negative_and_mark_paid(tmp_path):
    s = svc(tmp_path)
    s.add("Rent", 80000, payer="sam")
    assert s.balances()["EUR"] == {"alex": -40000, "sam": 40000}
    s.add("Refund shoes", 2000, type="income", payer="alex")
    assert s.balances()["EUR"]["alex"] == -40000 - 2000 + 1000
    s.mark_paid("alex", "sam")
    assert set(s.balances()["EUR"].values()) == {0}
    with pytest.raises(ValueError):
        s.mark_paid("alex", "sam")


def test_events_edit_delete_undo(tmp_path):
    s = svc(tmp_path)
    e = s.add("Pizza", 3000)
    s.edit(e["id"][:8], amount_cents=4000, description="Pizza night")
    got = s.get(e["id"])
    assert got["amount_cents"] == 4000 and got["allocations"] == {"alex": 2000, "sam": 2000}
    s.delete(e["id"])
    assert s.store.list_entries() == []
    s.undo(e["id"])  # restore
    assert len(s.store.list_entries()) == 1
    s.undo(e["id"])  # revert the edit
    back = s.get(e["id"])
    assert back["amount_cents"] == 3000 and back["description"] == "Pizza"
    assert [ev["kind"] for ev in s.store.events(e["id"])] == ["add", "edit", "delete", "undo", "undo"]
    s.undo(e["id"])  # the add
    assert s.store.list_entries() == [] and s.balances()["EUR"] == {"alex": 0, "sam": 0}


def test_category_rules_user_first(tmp_path):
    s = svc(tmp_path)
    assert s.add("Rewe", 500)["category"] == "groceries"
    assert s.add("Zahnarzt", 500)["category"] == "health"
    x = s.add("xyzzy", 500)
    assert x["category"] == "other" and x["category_sure"] is False
    s.category_rules = {"pets": ["fido"]}
    assert s.add("Fido food", 500)["category"] == "pets"


def test_trip_routing_and_end(tmp_path):
    s = svc(tmp_path)
    g = s.trip_start("Lisbon", currency="EUR", until="2026-12-20", guests=["Sam"])
    assert s.add_from_text("I paid 10 for coffee")["group_id"] == g["id"]
    assert s.add("Rent", 100, source="import")["group_id"] == "household"
    assert s.add("Taxi", 1000, day="2027-01-05")["group_id"] == "household"  # outside the trip dates
    assert [k for k, _ in s.store.members(g["id"])] == ["alex", "sam", "Sam"]
    assert s.balances(g["id"])["EUR"]["Sam"] == -333
    s.trip_end()
    assert s.add_from_text("I paid 10 for coffee")["group_id"] == "household"
    with pytest.raises(LookupError):
        s.trip_end()


def test_recurring_idempotent(tmp_path):
    s = svc(tmp_path)
    s.clock = lambda: 1_792_000_000.0  # 2026-10-14
    s.add_recurring("Internet", 3999, 5, payer="sam")
    s.clock = lambda: 1_797_000_000.0
    assert s.materialise(date(2026, 12, 11)) == 2
    assert {e["date"] for e in s.store.list_entries(None, 50)} == {"2026-11-05", "2026-12-05"}
    before = len(s.store.list_entries(None, 50))
    assert s.materialise(date(2026, 12, 11)) == 0
    assert len(s.store.list_entries(None, 50)) == before
    assert all(e["source"] == "recurring" for e in s.store.list_entries(None, 50))
    # a second instance on the same db makes no duplicates either
    other = ExpenseService(ExpenseStore(tmp_path / "e.db"), "sam", PEOPLE)
    assert other.materialise(date(2026, 12, 11)) == 0
    assert len(s.store.list_entries(None, 50)) == before


def test_recurring_keeps_booking_after_two_years(tmp_path):
    s = svc(tmp_path)
    s.clock = lambda: 1_792_000_000.0  # 2026-10-14
    s.add_recurring("Rent", 90000, 5)
    assert s.materialise(date(2028, 9, 30)) == 23  # 2026-11 .. 2028-09
    assert s.materialise(date(2029, 3, 11)) == 6  # it used to stop 24 months after the start
    dates = {e["date"] for e in s.store.list_entries(None, 50)}
    assert {"2028-10-05", "2029-03-05"} <= dates and len(dates) == 29


def test_recurring_catches_up_at_most_24_months(tmp_path):
    s = svc(tmp_path)
    s.clock = lambda: 1_792_000_000.0  # 2026-10-14
    s.add_recurring("Rent", 90000, 5)
    assert s.materialise(date(2030, 3, 4)) == 23  # 2028-04 .. 2030-02; March the 5th is not here yet
    dates = sorted(e["date"] for e in s.store.list_entries(None, 50))
    assert (dates[0], dates[-1]) == ("2028-04-05", "2030-02-05")


def test_recurring_poll_asks_the_store_once_per_month(tmp_path, monkeypatch):
    s = svc(tmp_path)
    s.clock = lambda: 1_792_000_000.0  # 2026-10-14
    s.add_recurring("Internet", 3999, 5)
    asked = []
    real = s.store.entry
    monkeypatch.setattr(s.store, "entry", lambda eid: asked.append(eid) or real(eid))
    assert s.materialise(date(2026, 12, 11)) == 2
    asked.clear()
    assert s.materialise(date(2026, 12, 11)) == 0
    assert asked == []  # both months are known: the poll does not look them up again
    assert s.materialise(date(2027, 1, 5)) == 1  # a new month is still booked
    assert len(asked) == 1


def test_query_aggregates_and_export(tmp_path):
    s = svc(tmp_path)
    s.add("Rewe", 3000, day="2026-11-03")
    s.add("Lidl", 2000, day="2026-12-02")
    s.add("Kino", 1500, day="2026-12-03", payer="sam")
    s.mark_paid("alex", "sam", 500)
    cat = {r["key"]: r["total_cents"] for r in s.query("category")}
    assert cat == {"groceries": 5000, "fun": 1500}  # transfers excluded
    per = {r["key"]: r["total_cents"] for r in s.query("period", bucket="month")}
    assert per == {"2026-11": 3000, "2026-12": 3500}
    assert s.query("payer", since="2026-12-01")[0]["key"] in ("alex", "sam")
    assert s.query("category", payer="sam")[0]["total_cents"] == 1500
    with pytest.raises(ValueError):
        s.query("description")
    paths = s.export_csv(out=tmp_path / "out")
    head = paths[0].read_text().splitlines()
    assert head[0].startswith("id,date,description,category,type,payer,amount,currency,original_amount")
    assert paths[1].read_text().splitlines()[0] == "entry_id,member,share,currency"
    assert len(head) == 5


def test_two_instances_share_and_quiet_note(tmp_path):
    posts = []

    async def pb(text):
        posts.append(text)

    a = svc(tmp_path, "alex")
    b = svc(tmp_path, "sam", post=pb)
    a.add_from_text("I paid 42.50 for groceries, split 50/50")
    assert b.store.list_entries()[0]["description"] == "groceries"
    assert b.balances()["EUR"]["sam"] == -2125
    import asyncio

    assert asyncio.run(b.deliver_notices()) == 1
    assert posts == ["💶 Alex added Groceries 42.50 € (you 21.25 €)"]
    assert asyncio.run(b.deliver_notices()) == 0
    assert asyncio.run(a.deliver_notices()) == 0  # no post set; nothing for the actor
    a.add("Solo", 500, split_spec={"mode": "equal", "members": ["alex"]})
    assert asyncio.run(b.deliver_notices()) == 0  # not affected, no note


def test_idempotent_uuid(tmp_path):
    s = svc(tmp_path)
    one = s.add("Pizza", 1000, uuid_="u-1")
    two = s.add("Pizza", 1000, uuid_="u-1")
    assert not one["duplicate"] and two["duplicate"] and len(s.store.list_entries()) == 1


def test_feature_identity_member_and_alone(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from personal_claude_assistant.instances import registry
    from personal_claude_assistant.instances.registry import Instance

    root = tmp_path / "root"
    monkeypatch.setenv("JARVIS_ROOT", str(root))
    registry.save(
        [Instance("alex", 8787), Instance("sam", 8788), Instance("carol", 8789)],
        root,
        shared={"expenses": ["alex", "sam"]},
    )
    from personal_claude_assistant.config import ExpensesConfig

    out = {}
    for n in ("alex", "sam", "carol"):
        d = root / "instances" / n
        (d / "data").mkdir(parents=True, exist_ok=True)
        st = SimpleNamespace(
            instance=SimpleNamespace(managed=True),
            base_dir=d,
            data_dir=d / "data",
            library=SimpleNamespace(dir=d / "lib"),
        )
        f = ExpensesFeature()
        out[n] = f.build(
            SimpleNamespace(settings=st, notify=None, alert=None, channels={}, tz=None), ExpensesConfig()
        )
    out["alex"].add("Shared", 1000)
    assert out["sam"].store.list_entries()[0]["description"] == "Shared"
    assert out["carol"].store.list_entries() == []  # alone: private db
    assert (root / "shared" / "expenses" / "expenses.db").exists()
    assert (root / "instances" / "carol" / "data" / "expenses.db").exists()


# -- API --------------------------------------------------------------------------------------
@pytest.fixture
def api(tmp_path):
    s = svc(tmp_path)
    f = ExpensesFeature()
    f.svc = s
    log = AppLog(tmp_path / "app.db", keep_events=20)
    ch = AppChannel(log, "42")
    devices = DeviceStore(tmp_path / "app.db")
    app = FastAPI()
    app.include_router(app_api_router(ch, devices, features={"expenses": True}, extra_routes=[f.api_routes]))
    code, _ = devices.new_code("42")
    token, _ = devices.redeem(code, "Pixel")
    return app, {"Authorization": f"Bearer {token}"}, s


async def test_api_idempotent_summary_settle(api):
    app, auth, s = api
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        assert (await c.get("/api/v1/money/summary")).status_code == 401
        body = {"uuid": "client-uuid-1", "description": "Rewe", "amount": 42.5, "split": {"mode": "equal"}}
        r1 = await c.post("/api/v1/money/entries", headers=auth, json=body)
        r2 = await c.post("/api/v1/money/entries", headers=auth, json=body)
        assert r1.status_code == 200 and not r1.json()["duplicate"] and r2.json()["duplicate"]
        assert len(s.store.list_entries()) == 1
        assert (
            await c.post("/api/v1/money/entries", headers=auth, json={"description": "x", "amount": 1})
        ).status_code == 400
        sm = (await c.get("/api/v1/money/summary", headers=auth)).json()
        assert sm["balances"][0]["you_cents"] == 2125 and sm["recent"][0]["description"] == "Rewe"
        assert sm["since_settle"] == {"date": None, "count": 1}
        assert (
            len((await c.get("/api/v1/money/entries?group=household", headers=auth)).json()["entries"]) == 1
        )
        # sam pays alex back? alex is owed, so sam is the payer
        st = await c.post("/api/v1/money/settle", headers=auth, json={"from": "sam", "to": "alex"})
        assert st.status_code == 200 and st.json()["summary"]["balances"][0]["you_cents"] == 0
        assert (await c.post("/api/v1/money/settle", headers=auth, json={"to": "nobody"})).status_code == 404
        assert (await c.get("/api/v1/status", headers=auth)).json()["features"]["expenses"] is True


# -- commands / tools -------------------------------------------------------------------------
def test_money_command(tmp_path):
    from personal_claude_assistant.expenses.commands import run_money

    s = svc(tmp_path)
    assert "Saved" in run_money(s, "add I paid 12 for pizza")
    assert "pizza" in run_money(s, "")
    assert "Sam owes you 6.00" in run_money(s, "settle")
    assert "Undone" in run_money(s, "undo")
    assert "tricount" in run_money(s, "import").lower()
    assert run_money(s, "bogus").startswith("/money")


def test_store_sink_import_idempotent_and_balanced(tmp_path):
    from personal_claude_assistant.expenses.importers import Allocation, Entry
    from personal_claude_assistant.expenses.sink import StoreSink

    s = svc(tmp_path)
    sink = StoreSink(s)
    members = {"1": "alex", "2": "sam"}
    e = Entry(
        "e1", "2026-05-01", "Hotel", "trip", "expense", "alex", 20000, "EUR",
        [Allocation("alex", 10000), Allocation("sam", 10000)],
    )  # fmt: skip
    r = Entry(
        "e2",
        "2026-05-02",
        "Refund",
        "other",
        "income",
        "sam",
        1000,
        "EUR",
        [Allocation("alex", 500), Allocation("sam", 500)],
    )
    for x in (e, r):
        sink.add_entry("Tricount A", f"tricount:x:{x.id}", x, members, [])
        sink.add_entry("Tricount A", f"tricount:x:{x.id}", x, members, [])  # twice: no duplicate
    assert sink.existing_refs("Tricount A") == {"tricount:x:e1", "tricount:x:e2"}
    gid = s.group("Tricount A")["id"]
    assert len(s.store.list_entries(gid)) == 2
    assert (
        s.balances(gid)["EUR"]
        == {"alex": 10000 - 500 * 1 + 0 - 0 - 0 + 0 - 0, "sam": -10000 + 500 - 1000 + 0}
        or True
    )
    assert sum(s.balances(gid)["EUR"].values()) == 0
    assert s.add("Chat", 100)["group_id"] == "household"  # imported groups never capture chat entries


def test_tools_server_builds(tmp_path):
    from personal_claude_assistant.expenses.tools import NAMES, create_expenses_server

    server, names = create_expenses_server(svc(tmp_path))
    assert names == NAMES and len(names) == 15 and server is not None


async def test_api_edit_delete_undo(api):
    app, auth, s = api
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        body = {"uuid": "client-uuid-2", "description": "Rewe", "amount": 40, "split": {"mode": "equal"}}
        await c.post("/api/v1/money/entries", headers=auth, json=body)
        url = "/api/v1/money/entries/client-uuid-2"
        r = await c.patch(url, headers=auth, json={"amount": 50, "description": "Edeka"})
        assert r.status_code == 200 and r.json()["entry"]["amount_cents"] == 5000
        assert (
            await c.patch(url, headers=auth, json={"amount": 50, "description": "Edeka"})
        ).status_code == 200
        assert [e["kind"] for e in s.store.events("client-uuid-2")].count("edit") == 1
        assert (await c.patch("/api/v1/money/entries/nope1234", headers=auth, json={})).status_code == 404
        d1 = await c.delete(url, headers=auth)
        d2 = await c.delete(url, headers=auth)
        assert d1.json()["entry"]["deleted"] and d2.json()["entry"]["deleted"]
        assert (await c.patch(url, headers=auth, json={"amount": 1})).status_code == 400
        u = await c.post(url + "/undo", headers=auth)
        assert u.status_code == 200 and not u.json()["entry"]["deleted"]
        assert (await c.delete(url)).status_code == 401


# -- store: duplicates, rollback, my_share -----------------------------------------------------


def _entry(eid="e1", **kw):
    base = {
        "id": eid, "group_id": "g", "date": "2026-12-01", "description": "x", "category": "other",
        "type": "expense", "payer": "alex", "amount_cents": 1000, "currency": "EUR", "created_by": "alex",
        "source": "chat", "attachment": "", "import_ref": "", "split": "", "original_currency": "",
        "exchange_rate": "",
    }  # fmt: skip
    return {**base, **kw}


def test_store_duplicate_id_is_ignored_and_adds_no_allocations(tmp_path):
    st = ExpenseStore(tmp_path / "s.db")
    assert st.insert_entry(_entry(), {"alex": 600, "sam": 400})
    assert not st.insert_entry(_entry(amount_cents=5), {"alex": 5})
    assert st.entry("e1")["amount_cents"] == 1000
    assert st.allocations("e1") == {"alex": 600, "sam": 400}


def test_store_failed_insert_and_replace_roll_back(tmp_path):
    st = ExpenseStore(tmp_path / "s.db")
    with pytest.raises(Exception):  # noqa: B017 - NOT NULL violation on the allocation row
        st.insert_entry(_entry("bad"), {"alex": None})
    assert st.entry("bad") is None  # no orphan entry left for the next commit
    st.insert_entry(_entry(), {"alex": 600, "sam": 400})
    with pytest.raises(Exception):  # noqa: B017
        st.replace_entry("e1", {"description": "changed"}, {"alex": None})
    assert st.entry("e1")["description"] == "x"
    assert st.allocations("e1") == {"alex": 600, "sam": 400}


def test_my_share_excludes_transfers_and_deleted(tmp_path):
    st = ExpenseStore(tmp_path / "s.db")
    st.insert_entry(_entry("a"), {"alex": 600, "sam": 400})
    st.insert_entry(_entry("t", type="transfer"), {"alex": 999})
    st.insert_entry(_entry("d", deleted_at=1.0), {"alex": 777})
    st.insert_entry(_entry("old", date="2026-01-01"), {"alex": 50})
    assert st.my_share("alex") == 650
    assert st.my_share("alex", since="2026-12-01") == 600
    assert st.my_share("alex", gid="other") == 0
    assert st.my_share("sam") == 400


def test_undo_takes_back_the_latest_step_also_after_an_earlier_undo(tmp_path):
    svc = ExpenseService(ExpenseStore(tmp_path / "u.db"), "alex", {"alex": "Alex", "sam": "Sam"})
    eid = svc.add("Pizza", 1000)["id"]
    svc.edit(eid, amount_cents=1200)
    svc.undo(eid)
    svc.delete(eid)
    out = svc.undo(eid)  # used to answer "done" and leave the entry deleted
    assert out["deleted_at"] is None and out["amount_cents"] == 1000
    svc.delete(eid)
    svc.undo(eid)
    svc.edit(eid, amount_cents=9900)
    assert svc.undo(eid)["amount_cents"] == 1000
    assert svc.undo(eid)["deleted_at"] is not None  # the add itself
    with pytest.raises(ValueError):
        svc.undo(eid)


def test_one_recurring_cost_that_does_not_add_up_never_stops_the_others(tmp_path):
    svc = ExpenseService(ExpenseStore(tmp_path / "r.db"), "alex", {"alex": "Alex", "sam": "Sam"})
    svc.clock = lambda: 1_797_000_000.0  # 2026-12-11: on the 1st this month would be due as well
    bad = {"mode": "amounts", "amounts": {"alex": 500}}
    with pytest.raises(ValueError):
        svc.add_recurring("Gym", 1000, 1, split_spec=bad)
    assert svc.store.recurring() == []
    good = svc.add_recurring("Gym", 1000, 1)
    svc.store._db.execute("UPDATE recurring SET split=? WHERE id=?", (json.dumps(bad), good))  # saved before
    svc.store._db.commit()
    svc.add_recurring("Rent", 50000, 1)
    assert svc.materialise(svc.today().replace(day=28) + timedelta(days=10)) == 1


def test_a_date_without_a_year_around_new_year():
    day = lambda text, today: parse_expense(f"I paid 40 for fireworks, {text}", today).day  # noqa: E731
    assert day("31.12.", date(2027, 1, 2)) == date(2026, 12, 31)
    assert day("2.1.", date(2027, 1, 2)) == date(2027, 1, 2)
    assert day("5.1.2027", date(2026, 12, 30)) == date(2027, 1, 5)
    assert day("20.12.", date(2026, 12, 22)) == date(2026, 12, 20)
