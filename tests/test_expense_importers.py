# ruff: noqa: E501
"""Importers: synthetic Tricount snapshot (made-up data) + CSV adapter."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from personal_claude_assistant.expenses.importers import (
    build_plan,
    load_csv,
    load_tricount,
    parse_map,
    read_neutral,
    run,
    write_neutral,
)
from personal_claude_assistant.expenses.importers.csv_adapter import guess_columns, parse_amount
from personal_claude_assistant.expenses.importers.neutral import balances, to_cents

A, B = "uuid-a", "uuid-b"


def _alloc(uuid: str, value: str, local: str | None = None, cur: str = "CZK") -> dict:
    d = {"membership_uuid": uuid, "amount": {"value": value, "currency": "EUR"}, "type": "AMOUNT"}
    if local:
        d["amount_local"] = {"value": local, "currency": cur}
    return d


def _entry(uid: str, desc: str, typ: str, value: str, owner: str, allocs: list, **kw) -> dict:
    e = {
        "uuid": uid, "id": 1, "description": desc, "type_transaction": typ, "status": "ACTIVE",
        "amount": {"value": value, "currency": "EUR"}, "membership_uuid_owner": owner,
        "allocations": allocs, "date": "2025-03-04 12:00:00.000000", "category": "GROCERIES",
    }  # fmt: skip
    return {"RegistryEntry": {**e, **kw}}


def snapshot() -> dict:
    return {
        "id": 4242, "title": "Household", "currency": "EUR",
        "memberships": [
            {"RegistryMembership": {"uuid": A, "alias": {"display_name": "Alex"}}},
            {"RegistryMembership": {"uuid": B, "alias": {"display_name": "Bea"}}},
        ],
        "all_registry_entry": [
            _entry("e1", "Groceries", "NORMAL", "-30.00", A, [_alloc(A, "-15.00"), _alloc(B, "-15.00")]),
            _entry(
                "e2", "Coffee Prague", "NORMAL", "-20.00", B,
                [_alloc(A, "-5.00", "-125"), _alloc(B, "-15.00", "-375")],
                amount_local={"value": "-500", "currency": "CZK"}, exchange_rate="25",
                category_custom="Coffee ☕", date="2025-03-05 09:00:00.000000",
            ),
            _entry("e3", "Refund", "INCOME", "10.00", A, [_alloc(A, "5.00"), _alloc(B, "5.00")],
                   date="2025-03-06 09:00:00.000000"),
            _entry("e4", "Paid back", "BALANCE", "7.00", B, [_alloc(A, "7.00")], date="2025-03-07 09:00:00.000000"),
            _entry("e5", "Deleted", "NORMAL", "-1.00", A, [_alloc(A, "-1.00")], status="INACTIVE"),
        ],
        "_snapshot": {"attachments": {"e1": ["att/e1-0.jpg"]}},
    }  # fmt: skip


@pytest.fixture
def snap_file(tmp_path: Path) -> Path:
    (tmp_path / "att").mkdir()
    (tmp_path / "att" / "e1-0.jpg").write_bytes(b"img")
    p = tmp_path / "tricount-4242.json"
    p.write_text(json.dumps(snapshot()))
    return p


class MemSink:
    def __init__(self) -> None:
        self.rows: dict[str, tuple] = {}

    def existing_refs(self, group: str) -> set[str]:
        return set(self.rows)

    def add_entry(self, group, ref, entry, members, attachments) -> None:
        self.rows[ref] = (entry, attachments)


def test_conversion_and_types(snap_file: Path) -> None:
    g = load_tricount(snap_file)
    assert len(g.entries) == 4 and len(g.skipped) == 1
    e1, e2, e3, e4 = g.entries
    assert (e1.type, e1.cents, e1.category) == ("expense", 3000, "groceries")
    assert (e3.type, e3.cents) == ("income", 1000)  # signed + -> magnitude
    assert (e4.type, e4.payer) == ("transfer", B)
    assert e2.original_cents == 50000 and e2.original_currency == "CZK" and e2.exchange_rate == "25"
    assert [a.cents for a in e2.allocations] == [500, 1500]  # uneven
    assert e2.allocations[0].original_cents == 12500
    assert e2.category == "coffee"


def test_to_cents_signs_and_zero_decimals() -> None:
    assert to_cents("-12.345") == -1235
    assert to_cents("1500", "JPY") == 1500
    assert to_cents("0.1") + to_cents("0.2") == 30


def test_balance_check_matches_and_mismatch(snap_file: Path) -> None:
    g = load_tricount(snap_file)
    assert balances(g.entries) == {A: -200, B: 200}
    ok = build_plan(g, "House", parse_map("Alex=alex,Bea=bea"), {"alex": -200, "bea": 200})
    assert ok.balance_ok is True and not ok.problems and ok.currencies == {"EUR": 3, "CZK": 1}
    assert ok.attachments == 1 and ok.missing_attachments == 0
    bad = build_plan(g, "House", parse_map("Alex=alex,Bea=bea"), {"alex": -201, "bea": 201})
    assert bad.balance_ok is False and "MISMATCH" in bad.render()


def test_inconsistent_entry_listed(snap_file: Path) -> None:
    data = snapshot()
    data["all_registry_entry"][0]["RegistryEntry"]["allocations"][0]["amount"]["value"] = "-14.99"
    p = snap_file.parent / "bad.json"
    p.write_text(json.dumps(data))
    plan = build_plan(load_tricount(p), "H", parse_map("Alex=a,Bea=b"))
    assert any("Groceries" in x for x in plan.problems)


def test_idempotent_apply(snap_file: Path, tmp_path: Path, capsys) -> None:
    sink = MemSink()
    lib = tmp_path / "lib"
    args = [str(snap_file), "--group", "House", "--map", "Alex=alex,Bea=bea", "--expect", "alex=-2.00,bea=2.00",
            "--library-dir", str(lib), "--apply"]  # fmt: skip
    assert run(args, sink) == 0
    assert len(sink.rows) == 4 and (lib / "Finances" / "House" / "e1-0.jpg").exists()
    entry, att = sink.rows["tricount:4242:e1"]
    assert entry.payer == "alex" and att
    assert run(args, sink) == 0 and len(sink.rows) == 4
    assert '"imported": 0' in capsys.readouterr().out


def test_apply_refused_on_mismatch_or_unmapped(snap_file: Path) -> None:
    sink = MemSink()
    assert (
        run(
            [str(snap_file), "--group", "H", "--map", "Alex=a,Bea=b", "--expect", "a=1,b=-1", "--apply"], sink
        )
        == 1
    )
    assert run([str(snap_file), "--group", "H", "--map", "Alex=a", "--apply"], sink) == 1
    assert not sink.rows


def test_dry_run_writes_nothing(snap_file: Path, capsys) -> None:
    assert run([str(snap_file), "--group", "H", "--map", "Alex=a,Bea=b", "--dry-run"]) == 0
    assert "Import preview" in capsys.readouterr().out


def test_neutral_roundtrip(snap_file: Path, tmp_path: Path) -> None:
    g = load_tricount(snap_file)
    write_neutral(g, tmp_path / "neutral")
    back = read_neutral(tmp_path / "neutral")
    assert balances(back.entries) == balances(g.entries)
    assert back.entries[1].original_currency == "CZK" and back.entries[1].original_cents == 50000


def test_csv_header_guessing_and_amounts() -> None:
    cols = guess_columns(["Datum", "Titel", "Betrag", "Währung", "Bezahlt von", "Kategorie"])
    assert cols == {"date": "Datum", "title": "Titel", "amount": "Betrag", "currency": "Währung",
                    "payer": "Bezahlt von", "category": "Kategorie"}  # fmt: skip
    assert parse_amount("1.234,56 €") == parse_amount("1,234.56") == parse_amount("1234.56")
    assert parse_amount("-12,5") == parse_amount("-12.50")


def test_csv_paid_by_equal_split(tmp_path: Path) -> None:
    p = tmp_path / "bunq.csv"
    p.write_text(
        "Datum;Titel;Betrag;Währung;Bezahlt von\n03.03.2025;Pizza;20,00;EUR;Alex\n04.03.2025;Kino;11,00;EUR;Bea\n"
    )
    g = load_csv(p)
    assert [e.cents for e in g.entries] == [2000, 1100]
    assert balances(g.entries) == {"Alex": 450, "Bea": -450}
    assert sum(a.cents for a in g.entries[1].allocations) == 1100


def test_csv_splitwise_person_columns(tmp_path: Path) -> None:
    p = tmp_path / "sw.csv"
    p.write_text(
        "Date,Description,Category,Cost,Currency,Alex,Bea\n"
        "2025-03-01,Rent,Housing,100.00,EUR,60.00,-60.00\n"
        "2025-03-02,Settle,Payment,40.00,EUR,-40.00,40.00\n"
        "\n,Total balance, ,,EUR,20.00,-20.00\n"
    )
    g = load_csv(p)
    rent, pay = g.entries
    assert (rent.payer, [a.cents for a in rent.allocations]) == ("Alex", [4000, 6000])
    assert pay.type == "transfer"
    assert balances(g.entries) == {"Alex": 2000, "Bea": -2000}  # equals the file's "Total balance" row
