"""Receipts of shared expenses: stored in the shared folder, served by entry id to either partner."""

import json
from types import SimpleNamespace

import httpx
from fastapi import FastAPI

from personal_claude_assistant.app_api.api import app_api_router
from personal_claude_assistant.app_api.devices import DeviceStore
from personal_claude_assistant.channels.app_ch import AppChannel
from personal_claude_assistant.channels.app_log import AppLog
from personal_claude_assistant.expenses import receipts
from personal_claude_assistant.expenses.feature import ExpensesFeature
from personal_claude_assistant.expenses.service import ExpenseService
from personal_claude_assistant.expenses.store import ExpenseStore
from personal_claude_assistant.lidl.parse import Item, Receipt
from personal_claude_assistant.lidl.store import LidlStore
from personal_claude_assistant.lidl.sync import LidlSync, ledger_uuid

PEOPLE = {"alex": "Alex", "sam": "Sam"}


def _svc(db, me):
    return ExpenseService(ExpenseStore(db), me, PEOPLE, None)


def _app(tmp_path, s, name):
    f = ExpensesFeature()
    f.svc = s
    ch = AppChannel(AppLog(tmp_path / f"{name}.db", keep_events=20), "42")
    devices = DeviceStore(tmp_path / f"{name}.db")
    app = FastAPI()
    app.include_router(app_api_router(ch, devices, features={"expenses": True}, extra_routes=[f.api_routes]))
    code, _ = devices.new_code("42")
    token, _ = devices.redeem(code, "Pixel")
    return app, {"Authorization": f"Bearer {token}"}


async def test_receipt_attached_by_partner_is_served_to_me(tmp_path):
    db = tmp_path / "shared" / "expenses.db"
    alex, sam = _svc(db, "alex"), _svc(db, "sam")
    e = sam.add("Rewe", 4250)
    receipts.attach(sam.store, e["id"], "bon.jpg", b"\xff\xd8jpegbytes")
    app, auth = _app(tmp_path, alex, "alex")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        rows = (await c.get("/api/v1/money/entries", headers=auth)).json()["entries"]
        assert rows[0]["receipts"] == [{"name": "bon.jpg", "mime": "image/jpeg", "size": 11}]
        r = await c.get(f"/api/v1/money/entries/{e['id']}/receipts/bon.jpg", headers=auth)
        assert r.status_code == 200 and r.content == b"\xff\xd8jpegbytes"
        assert (await c.get(f"/api/v1/money/entries/{e['id']}/receipts/bon.jpg")).status_code == 401
        assert (
            await c.get(f"/api/v1/money/entries/{e['id']}/receipts/..%2Fx", headers=auth)
        ).status_code == 404
        up = await c.post(
            f"/api/v1/money/entries/{e['id']}/receipts?name=extra.pdf", headers=auth, content=b"%PDF"
        )
        assert up.status_code == 200 and len(up.json()["entry"]["receipts"]) == 2
    assert (receipts.entry_dir(sam.store, e["id"]) / "extra.pdf").read_bytes() == b"%PDF"  # sam sees it too


async def test_missing_receipt_file_is_reported(tmp_path):
    s = _svc(tmp_path / "e.db", "alex")
    e = s.add("Rewe", 100, attachment="gone.pdf")
    app, auth = _app(tmp_path, s, "a")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        row = (await c.get("/api/v1/money/entries", headers=auth)).json()["entries"][0]
        assert row["receipts"] == [] and row["receipts_missing"] == 1
        r = await c.get(f"/api/v1/money/entries/{e['id']}/receipts/gone.pdf", headers=auth)
        assert r.status_code == 404 and "missing" in r.json()["detail"]


def test_migrate_legacy_copies_instance_files_once(tmp_path):
    other = tmp_path / "instances" / "sam" / "scan.pdf"
    other.parent.mkdir(parents=True)
    other.write_bytes(b"%PDF-1")
    s = _svc(tmp_path / "shared" / "expenses.db", "alex")
    e = s.add("Strom", 9000, attachment=f"{other};/nope/missing.png")
    assert receipts.migrate_legacy(s.store) == 1
    entry = s.store.entry(e["id"])
    assert receipts.names_of(entry) == ["scan.pdf", "/nope/missing.png"]
    assert receipts.receipt_path(s.store, entry, "scan.pdf").read_bytes() == b"%PDF-1"
    assert receipts.migrate_legacy(s.store) == 0  # idempotent


def test_lidl_receipt_text_lands_in_shared_ledger(tmp_path):
    ledger = _svc(tmp_path / "shared" / "expenses.db", "sam")
    store = LidlStore(tmp_path / "lidl.db")
    r = Receipt("T1", "2026-12-10", "Lidl", 350, [Item("Milk", 2, None, 250), Item("Bread", 1, None, 100)])
    store.add(r)
    ledger.add("Lidl", 350, day="2026-12-10", uuid_=ledger_uuid("T1"), import_ref="lidl:T1")
    fake = SimpleNamespace(expenses=ledger, store=store)
    assert LidlSync.attach_receipts(fake) == 1
    assert LidlSync.attach_receipts(fake) == 0
    e = ledger.store.entry(ledger_uuid("T1"))
    assert receipts.names_of(e) == ["receipt-2026-12-10.txt", "receipt-2026-12-10.json"]
    doc = json.loads(receipts.receipt_path(ledger.store, e, "receipt-2026-12-10.json").read_text())
    assert doc == {
        "v": 1, "store": "Lidl", "date": "2026-12-10", "currency": "EUR", "total_cents": 350,
        "items": [
            {"name": "Milk", "qty": 2, "total_cents": 250, "unit_cents": 125},
            {"name": "Bread", "qty": 1, "total_cents": 100},
        ],
    }  # fmt: skip
    text = receipts.receipt_path(ledger.store, e, "receipt-2026-12-10.txt").read_text()
    assert "Milk x2  2.50" in text and "Total  3.50 EUR" in text


async def test_receipt_photo_from_chat_is_attached_on_save(tmp_path):
    from fakes import FakeChannel

    from personal_claude_assistant.expenses.tools import propose_receipt

    s = _svc(tmp_path / "shared" / "expenses.db", "alex")
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    (inbox / "20261211_ab12_photo.jpg").write_bytes(b"jpegdata")
    ch = FakeChannel()
    a = {"shop": "Edeka", "amount": 12.5, "category": "home", "photo": "data/inbox/20261211_ab12_photo.jpg"}
    await propose_receipt(s, ch, "c", a, None, inbox)
    assert not [e for e in s.store.all_entries() if e["description"] == "Edeka"]  # nothing before Save
    await ch.on_action("Save")
    e = next(e for e in s.store.all_entries() if e["description"] == "Edeka")
    assert receipts.names_of(e) == ["20261211_ab12_photo.jpg"]
    assert receipts.receipt_path(s.store, e, "20261211_ab12_photo.jpg").read_bytes() == b"jpegdata"
    # a partner's service on the same shared db sees it
    other = _svc(tmp_path / "shared" / "expenses.db", "sam")
    e2 = other.store.entry(e["id"])
    assert receipts.list_receipts(other.store, e2)[0]["size"] == 8


def test_attach_photo_ignores_files_outside_the_inbox(tmp_path):
    s = _svc(tmp_path / "shared" / "expenses.db", "alex")
    e = s.add("Shop", 100)
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    (tmp_path / "secret.txt").write_text("x")
    assert receipts.attach_photo(s.store, e["id"], "../secret.txt", inbox) is None
    assert receipts.attach_photo(s.store, e["id"], "missing.jpg", inbox) is None
    assert receipts.attach_photo(s.store, e["id"], "x.jpg", None) is None


def test_lidl_json_backfilled_for_txt_only_entry(tmp_path):
    ledger = _svc(tmp_path / "shared" / "expenses.db", "sam")
    store = LidlStore(tmp_path / "lidl.db")
    store.add(Receipt("T2", "2026-12-09", "Shop", 100, [Item("Tea", 1, None, 100)]))
    e = ledger.add("Lidl", 100, day="2026-12-09", uuid_=ledger_uuid("T2"), import_ref="lidl:T2")
    receipts.attach(ledger.store, e["id"], "receipt-2026-12-09.txt", b"old")
    fake = SimpleNamespace(expenses=ledger, store=store)
    assert LidlSync.attach_receipts(fake) == 0
    names = receipts.names_of(ledger.store.entry(e["id"]))
    assert names == ["receipt-2026-12-09.txt", "receipt-2026-12-09.json"]
    LidlSync.attach_receipts(fake)
    assert receipts.names_of(ledger.store.entry(e["id"])) == names
