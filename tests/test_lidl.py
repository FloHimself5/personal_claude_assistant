"""Lidl Plus receipt sync: parsing, kitchen mapping + review list, expense confirm card, idempotency, failure
card + stop, in-app login endpoints, /connections entry, secrets never logged. Fakes only: the Lidl API is an
httpx.MockTransport, no real network, no real credentials."""

import base64
import json
import logging
import os
import stat
import sys
from datetime import UTC, datetime
from urllib.parse import parse_qs, urlparse
from zoneinfo import ZoneInfo

import httpx
import pytest
from fastapi import APIRouter, FastAPI

from personal_claude_assistant.config import LidlConfig, Settings
from personal_claude_assistant.connections.api import add_routes
from personal_claude_assistant.connections.commands import CommandQueue
from personal_claude_assistant.connections.hue_pair import HuePairing
from personal_claude_assistant.connections.phone_calendar import PhoneCalendarStore
from personal_claude_assistant.connections.service import ConnectionsService
from personal_claude_assistant.connections.source import CalendarSource
from personal_claude_assistant.connections.store import ConnectionsStore
from personal_claude_assistant.core.feature import ApiDeps, FeatureContext
from personal_claude_assistant.expenses.service import ExpenseService
from personal_claude_assistant.expenses.store import ExpenseStore
from personal_claude_assistant.kitchen.service import KitchenService
from personal_claude_assistant.kitchen.store import KitchenStore
from personal_claude_assistant.lidl import token as tokmod
from personal_claude_assistant.lidl.auth import LoginError, PendingLogins
from personal_claude_assistant.lidl.client import LidlClient, code_from, mask_account
from personal_claude_assistant.lidl.feature import LidlFeature
from personal_claude_assistant.lidl.parse import LidlSchemaError, cents, parse_list, parse_ticket
from personal_claude_assistant.lidl.store import LidlStore
from personal_claude_assistant.lidl.sync import LidlSync, ledger_uuid

REFRESH = "fake-refresh-SECRET-1"
ROTATED = "fake-refresh-SECRET-2"
ACCESS = "fake-access-SECRET"
EMAIL = "someone@example.org"


def id_token(claims: dict) -> str:
    body = base64.urlsafe_b64encode(json.dumps(claims).encode()).rstrip(b"=").decode()
    return f"x.{body}.y"


def ticket(tid: str, day: str, lines: list[dict] | None = None, total: object = "7,47") -> dict:
    return {
        "id": tid,
        "date": f"{day}T18:12:00+01:00",
        "totalAmount": total,
        "store": {"name": "Lidl", "locality": "Sampletown"},
        "itemsLine": lines
        if lines is not None
        else [
            {
                "description": "Vollmilch 3,8% 1l",
                "quantity": "2",
                "originalAmount": "2,58",
                "isWeight": False,
            },
            {"description": "Bananen", "quantity": "0,692", "originalAmount": "0,82", "isWeight": True},
            {"description": "Zitronenkuchen", "quantity": "1", "originalAmount": "3,99", "isWeight": False},
            {"description": "Pfand 0,25", "quantity": "1", "originalAmount": "0,25", "isWeight": False},
            {"description": "Rabatt", "quantity": "1", "originalAmount": "-0,17", "isWeight": False},
        ],
    }


class FakeLidl:
    """Plays accounts.lidl.com + tickets.lidlplus.com."""

    def __init__(self, tickets: list[dict]) -> None:
        self.tickets = tickets
        self.token_status = 200
        self.api_status = 200
        self.list_body: object = None
        self.requests: list[httpx.Request] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        url = str(request.url)
        if url.startswith("https://accounts.lidl.com/connect/token"):
            if self.token_status != 200:
                return httpx.Response(self.token_status, json={"error": "invalid_grant"})
            return httpx.Response(
                200,
                json={
                    "access_token": ACCESS,
                    "expires_in": 3600,
                    "refresh_token": ROTATED,
                    "id_token": id_token({"email": EMAIL}),
                },
            )
        if self.api_status != 200:
            return httpx.Response(self.api_status, json={})
        if "/tickets?" in url:
            if self.list_body is not None:
                return httpx.Response(200, json=self.list_body)
            items = [{"id": t["id"], "date": t["date"]} for t in self.tickets]
            return httpx.Response(
                200, json={"tickets": items, "page": 1, "size": 25, "totalCount": len(items)}
            )
        tid = url.rsplit("/", 1)[-1]
        for t in self.tickets:
            if t["id"] == tid:
                return httpx.Response(200, json={"ticket": t})
        return httpx.Response(404, json={})


@pytest.fixture(autouse=True)
def no_keyring(monkeypatch):
    monkeypatch.setitem(sys.modules, "keyring", None)  # deterministic: the 0600 file fallback


@pytest.fixture
def rig(tmp_path):
    cfg = LidlConfig(enabled=True, first_sync_days=30)
    api = FakeLidl([ticket("T2", "2026-12-10"), ticket("T1", "2026-12-08")])
    kstore = KitchenStore(tmp_path / "kitchen.db")
    kstore.ensure_product("Vollmilch")
    kitchen = KitchenService(kstore)
    expenses = ExpenseService(ExpenseStore(tmp_path / "e.db"), "alex", {"alex": "Alex"}, None)
    tokmod.save_token(tmp_path, REFRESH)
    admin: list[tuple[str, object]] = []
    cards: list[tuple[str, dict | None, object]] = []

    async def say_admin(text, card):
        admin.append((text, card))

    async def post_card(text, actions, card, notice):
        cards.append((text, actions, card))

    def make_client():
        tok = tokmod.load_token(tmp_path)
        return LidlClient(
            cfg.country,
            cfg.language,
            cfg.app_version,
            tok,
            lambda t: tokmod.save_token(tmp_path, t),
            transport=httpx.MockTransport(api.handler),
        )

    sync = LidlSync(
        cfg,
        LidlStore(tmp_path / "lidl.db"),
        make_client,
        kitchen=kitchen,
        expenses=expenses,
        say_admin=say_admin,
        post_card=post_card,
        clock=lambda: datetime(2026, 12, 11, 2, 0, tzinfo=UTC),
    )
    return sync, api, kstore, expenses, admin, cards


# -- parse ------------------------------------------------------------------------------------------


def test_parse_items_line_ticket():
    r = parse_ticket({"ticket": ticket("T1", "2026-12-08")})
    assert (r.id, r.date, r.store, r.total_cents) == ("T1", "2026-12-08", "Lidl Sampletown", 747)
    milk, banana = r.items[0], r.items[1]
    assert (milk.name, milk.qty, milk.unit, milk.price_cents) == ("Vollmilch 3,8% 1l", 2.0, None, 258)
    assert (banana.qty, banana.unit, banana.price_cents) == (0.692, "kg", 82)
    assert cents("1.234,56") == 123456 and cents(1.29) == 129 and cents("-0,50") == -50


def test_parse_html_ticket_and_total_fallback():
    html = (
        '<span class="article" data-art-description="Apfel Elstar" data-unit-price="1,99" '
        'data-art-quantity="2">Apfel Elstar</span>'
        '<span class="article" data-art-description="Kartoffeln" data-unit-price="1,20" '
        'data-art-quantity="1.5">Kartoffeln</span>'
        '<span class="article" data-art-description="Kartoffeln" data-unit-price="1,20">1,5 kg x 1,20</span>'
    )
    r = parse_ticket(
        {"id": "H1", "date": "2026-12-01T10:00:00Z", "totalAmount": 0, "htmlPrintedReceipt": html}
    )
    assert [(i.name, i.qty, i.unit) for i in r.items] == [
        ("Apfel Elstar", 2.0, None),
        ("Kartoffeln", 1.5, "kg"),
    ]
    assert r.total_cents == 398 + 180


def test_schema_mismatch_raises():
    with pytest.raises(LidlSchemaError):
        parse_ticket({"id": "X", "date": "2026-12-01T10:00:00Z", "lines": []})
    with pytest.raises(LidlSchemaError):
        parse_list({"items": []})
    ids, more = parse_list(
        {"tickets": [{"id": "a", "date": "2026-12-01T00:00:00Z"}], "size": 1, "totalCount": 3}
    )
    assert ids == [("a", "2026-12-01")] and more


def test_code_from_and_masking():
    assert code_from("com.lidlplus.app://callback?code=ABC&scope=openid&state=s") == "ABC"
    assert code_from("ABC") == "ABC"
    with pytest.raises(ValueError):
        code_from("com.lidlplus.app://callback?error=access_denied&x code")
    assert mask_account(id_token({"email": EMAIL})) == "s***@e***.org"
    assert mask_account("garbage") is None


# -- sync -------------------------------------------------------------------------------------------


async def test_sync_maps_to_kitchen_and_reviews_unknown(rig):
    sync, api, kstore, _, admin, cards = rig
    assert await sync.run_once() == "Lidl sync ok: 2 new receipt(s)."
    milk = kstore.find_product("Vollmilch")
    assert milk is not None and kstore.total(milk.id, kstore.stock_of(milk.id)[0].unit) == 4  # 2 receipts x 2
    assert sync.store.review() == []  # bananas / cake are recognised locally; deposit + discount skipped
    assert not admin
    banana = kstore.find_product("Bananen")
    assert banana is not None and banana.category == "fruit"
    assert kstore.stock_of(banana.id)[0].unit == "g"  # kg is kept in the base unit
    assert kstore.find_product("Zitronenkuchen").category == "bakery"


async def test_expense_card_needs_confirmation(rig):
    sync, _, _, expenses, _, cards = rig
    await sync.run_once()
    assert len(cards) == 2 and expenses.store.entry(ledger_uuid("T1")) is None  # nothing booked yet
    text, actions, card = cards[0]
    assert text.startswith("Receipt: Lidl") and ("7,47" in text or "7.47" in text)
    assert "2026-12-08" in card.subtitle and "groceries" in card.subtitle and "Sampletown" in card.subtitle
    assert "Vollmilch" not in text + card.subtitle  # only amount, date, store reach the chat
    assert set(actions) == {"Save", "Discard"}
    assert sync.store.expense_status("T1") == "proposed"
    await actions["Save"]()
    await actions["Save"]()  # a double tap books once
    entry = expenses.store.entry(ledger_uuid("T1"))
    assert sync.store.expense_status("T1") == "saved"
    assert (
        entry["amount_cents"] == 747 and entry["category"] == "groceries" and entry["description"] == "Lidl"
    )
    assert entry["date"] == "2026-12-08"
    saved_cards = [c for c in cards if c[1] is None]
    assert len(saved_cards) == 1
    await cards[1][1]["Discard"]()
    assert sync.store.expense_status("T2") == "discarded"


async def test_auto_confirm_saves_without_card(rig):
    sync, _, _, expenses, _, cards = rig
    sync.cfg = sync.cfg.model_copy(update={"auto_confirm_expenses": True})
    await sync.run_once()
    assert cards == []
    assert sync.store.expense_status("T1") == "saved" and sync.store.expense_status("T2") == "saved"
    assert sync.save_expense("T1") is None  # never twice


async def test_quiet_hours_hold_cards_until_later(rig):
    sync, _, _, _, _, cards = rig
    sync.quiet = lambda: True
    await sync.run_once()
    assert cards == [] and sync.store.with_expense("pending") == ["T1", "T2"]
    sync.quiet = lambda: False
    assert await sync.propose_pending() == 2


async def test_idempotent_second_run(rig):
    sync, _, kstore, _, _, cards = rig
    await sync.run_once()
    milk = kstore.find_product("Vollmilch")
    before = kstore.stock_of(milk.id)[0].qty
    assert await sync.run_once() == "Lidl sync ok: 0 new receipt(s)."
    assert kstore.stock_of(milk.id)[0].qty == before and len(cards) == 2 and sync.store.count() == 2
    assert not sync.store.add(sync.store.receipt("T1"))  # the store refuses a double too


async def test_first_sync_only_recent_days(rig):
    sync, api, *_ = rig
    api.tickets.append(ticket("OLD", "2025-01-01"))
    await sync.run_once()
    assert not sync.store.has("OLD")


async def test_auth_failure_posts_one_card_and_stops(rig):
    sync, api, _, _, admin, cards = rig
    api.token_status = 400
    out = await sync.run_once()
    assert out.startswith("Lidl sync stopped: login rejected")
    assert len(admin) == 1 and "share the receipt screenshot as 'Lidl receipt'" in admin[0][0]
    assert sync.store.count() == 0 and cards == []
    assert not any("/tickets" in str(r.url) for r in api.requests)  # stopped for the night
    await sync.run_once()
    assert len(admin) == 1  # same reason: no second card
    ok, detail = sync.health(True)
    assert not ok and "login rejected" in detail
    api.token_status = 200
    await sync.run_once()
    assert sync.health(True)[0] and sync.store.meta("failure_posted") is None


async def test_api_change_stops_with_reason(rig):
    sync, api, _, _, admin, _ = rig
    api.api_status = 426
    await sync.run_once()
    assert "lidl.app_version" in admin[0][0]
    api.api_status = 200
    api.list_body = {"receipts": []}  # schema changed
    await sync.run_once()
    assert len(admin) == 2 and "without 'tickets'" in admin[1][0]
    assert sync.store.count() == 0


async def test_app_version_header_from_config(rig):
    sync, api, *_ = rig
    sync.cfg = sync.cfg.model_copy(update={"app_version": "99.1.0"})
    client = sync.make_client()
    client.app_version = sync.cfg.app_version
    await client.tickets(1)
    await client.aclose()
    assert api.requests[-1].headers["App-Version"] == "99.1.0"


async def test_token_file_mode_and_never_logged(rig, tmp_path, caplog):
    sync, api, *_ = rig
    caplog.set_level(logging.DEBUG)
    api.token_status = 401
    out_fail = await sync.run_once()
    api.token_status = 200
    out_ok = await sync.run_once()
    mode = stat.S_IMODE(os.stat(tmp_path / tokmod.FILE).st_mode)
    assert mode == 0o600 and stat.S_IMODE(os.stat(tmp_path / "lidl.db").st_mode) == 0o600
    assert tokmod.load_token(tmp_path) == ROTATED  # rotated refresh token kept
    text = caplog.text + out_fail + out_ok + "".join(str(a) for a in sync.store.review())
    for secret in (REFRESH, ROTATED, ACCESS, EMAIL):
        assert secret not in text


# -- in-app login, /connections ---------------------------------------------------------------------


def test_pending_logins_expire_and_are_single_use():
    now = [0.0]
    p = PendingLogins(clock=lambda: now[0])
    start = p.start("DE", "de")
    q = parse_qs(urlparse(start["auth_url"]).query)
    assert q["redirect_uri"] == ["com.lidlplus.app://callback"] and q["code_challenge_method"] == ["S256"]
    assert q["state"] == [start["state"]] and "code_verifier" not in start["auth_url"]
    code, verifier = p.take(start["state"], "com.lidlplus.app://callback?code=C1")
    assert code == "C1" and verifier
    with pytest.raises(LoginError):
        p.take(start["state"], "com.lidlplus.app://callback?code=C1")  # used up
    late = p.start("DE", "de")
    now[0] = 601
    with pytest.raises(LoginError):
        p.take(late["state"], "com.lidlplus.app://callback?code=C2")


@pytest.fixture
def app_rig(tmp_path):
    tz = ZoneInfo("Europe/Berlin")

    def clock():
        return datetime(2026, 12, 11, 8, 0, tzinfo=tz).timestamp()

    async def _noop_discover():
        return None

    async def _noop_post(host, body):
        return []

    async def _nosleep(s):
        return None

    settings = Settings(data_dir=tmp_path)
    phone = PhoneCalendarStore(tmp_path / "calendar_phone.db", tz, clock)
    source = CalendarSource(phone, None, tz, "auto", 6, clock)
    pairing = HuePairing(tmp_path / "hue.json", _noop_discover, _noop_post, seconds=6, poll=2, sleep=_nosleep)
    conn = ConnectionsService(
        settings, ConnectionsStore(tmp_path / "connections.json", clock), source,
        CommandQueue(tmp_path / "connections.db", 3600, clock), pairing,
    )  # fmt: skip
    ctx = FeatureContext(settings, {}, tmp_path, services={"connections": conn})
    feature = LidlFeature()
    api = FakeLidl([ticket("T1", "2026-12-10")])
    feature.transport = httpx.MockTransport(api.handler)
    assert feature.build(ctx, LidlConfig(enabled=True)) is not None
    # pinned: the first sync skips older receipts, and the sample receipt has a fixed date
    feature.sync.clock = lambda: datetime(2026, 12, 11, 8, 0, tzinfo=UTC)

    class D:
        name = "Phone"

    app = FastAPI()
    router = APIRouter(prefix="/api/v1")
    add_routes(router, lambda: D(), conn)
    feature.api_routes(router, ApiDeps(auth=lambda: D()))
    app.include_router(router)
    http = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")
    return feature, conn, http, api


async def test_app_login_flow_and_disconnect(app_rig, tmp_path, caplog):
    feature, conn, http, api = app_rig
    caplog.set_level(logging.DEBUG)
    st = (await http.get("/api/v1/connections")).json()["connections"]["lidl"]
    assert st["state"] == "off"
    start = (await http.get("/api/v1/connections/lidl/auth")).json()
    assert start["auth_url"].startswith("https://accounts.lidl.com/connect/authorize?") and start["state"]
    bad = await http.post("/api/v1/connections/lidl/callback", json={"state": "nope", "url": "x?code=1"})
    assert bad.status_code == 400
    r = await http.post(
        "/api/v1/connections/lidl/callback",
        json={"state": start["state"], "url": f"com.lidlplus.app://callback?code=C9&state={start['state']}"},
    )
    assert r.status_code == 200 and r.json() == {"connected": True, "account": "s***@e***.org"}
    sent = [q for q in api.requests if "connect/token" in str(q.url)][0]
    form = parse_qs(sent.content.decode())
    assert (
        form["code"] == ["C9"] and form["code_verifier"][0] and form["grant_type"] == ["authorization_code"]
    )
    assert tokmod.load_token(tmp_path) == ROTATED
    await feature.sync.run_once()
    st = (await http.get("/api/v1/connections")).json()["connections"]["lidl"]
    assert st["state"] == "on" and st["last_sync"] and "1 new receipt" in st["last_sent_summary"]
    assert st["settings"]["account"] == "s***@e***.org" and st["settings"]["receipts"] == 1
    gone = (await http.delete("/api/v1/connections/lidl")).json()
    assert "Lidl login" in gone["deleted"] and "Lidl receipts" in gone["deleted"]
    assert tokmod.load_token(tmp_path) is None and feature.sync.store.count() == 0
    assert gone["status"]["state"] == "off"
    for secret in (ROTATED, ACCESS, EMAIL):
        assert secret not in caplog.text and secret not in r.text


async def test_lidl_command_and_doctor(app_rig):
    feature, *_ = app_rig
    handler = feature.commands()["lidl"]
    assert "Lidl sync: not ok (not logged in)" in await handler(None, "status")
    check = await feature.doctor_checks()["Lidl sync: last ok"]()
    assert check.name == "Lidl sync: last ok" and not check.ok
    assert "app" in await handler(None, "login")


def test_lidl_is_built_after_connections():
    """Lidl registers itself with the connections service at build time, so it must come later."""
    from personal_claude_assistant.core.features_registry import BUILTIN

    order = [entry.split(":")[0] for entry in BUILTIN]
    assert order.index("lidl.feature") > order.index("connections.feature")


def test_html_receipt_counts_each_article_once():
    """A printed line is several spans (name, gaps, price, tax); a weighed article adds a weight line."""
    from personal_claude_assistant.lidl.parse import _html_items

    def line(n, art, qty, unit, parts, name):
        return "".join(
            f'<span id="purchase_list_line_{n}" class="article" data-art-id="{art}" data-art-quantity="{qty}"'
            f' data-unit-price="{unit}" data-art-description="{name}">{p}</span>'
            for p in parts
        )

    html = (
        line(1, "001", "0,394", "2,49", ["Fennel", "   ", "0,98", "A"], "Fennel")
        + line(2, "001", "0,394", "2,49", ["  ", "0,394", " kg x ", "2,49"], "Fennel")
        + line(3, "002", "1", "2,99", ["Eggs 10", "  ", "2,99", "A"], "Eggs 10")
        + line(
            4, "002", "1", "2,99", ["Eggs 10", "  ", "2,99", "A"], "Eggs 10"
        )  # bought twice: two real lines
    )
    items = _html_items(html)
    assert [(i.name, i.price_cents) for i in items] == [
        ("Fennel", 98),
        ("Eggs 10", 299),
        ("Eggs 10", 299),
    ]


# -- normalizer + matching ---------------------------------------------------------------------------

from personal_claude_assistant.lidl.match import decide, match_existing, reprocess_review  # noqa: E402
from personal_claude_assistant.lidl.normalize import normalize  # noqa: E402

NORM_CASES = [
    ("H-Milch 1,5%", "Milch", "dairy"),
    ("Jasmin Reis", "Jasmin Reis", "pantry"),
    ("Bioland Eier OKT 6er", "Eier", "eggs"),
    ("Del.Kochhinterschin.", "Delikatess Kochhinterschinken", "meat"),
    ("Naturjoghurt mild", "Naturjoghurt", "dairy"),
    ("Passierte Tomaten", "Passierte Tomaten", "pantry"),
    ("Gelderl. Käse 48%", "Gelderländer Käse", "dairy"),
    ("Norweg. Lachsfilet 250g", "Lachsfilet", "fish"),
    ("Frischk. Natur", "Frischkäse Natur", "dairy"),
    ("Bio Bananen", "Bananen", "fruit"),
    ("Zucchini 500g", "Zucchini", "vegetables"),
    ("Vollkorntoast", "Vollkorntoast", "bakery"),
    ("TK Rahmspinat 450g", "TK Rahmspinat", "frozen"),
    ("Milchschokolade 100g", "Milchschokolade", "sweets"),
    ("Mineralwasser 1,5l", "Mineralwasser", "drinks"),
    ("Spülmittel Zitrone", "Spülmittel Zitrone", "household"),
    ("Zahncreme", "Zahncreme", "hygiene"),
    ("Puzzle 100 Teile", "Puzzle Teile", "toys"),
    ("Kokosmilch 400ml", "Kokosmilch", "pantry"),
    ("Eiernudeln 500g", "Eiernudeln", "pantry"),
    ("Bio Äpfel 1kg", "Äpfel", "fruit"),
    ("Butter 250g", "Butter", "dairy"),
    ("Hähnchenbrust 1kg", "Hähnchenbrust", "meat"),
    ("Mozzar. 125g", "Mozzarella", "dairy"),
    ("Xyzzy Plonk", "Xyzzy Plonk", None),
    # cheeses
    ("Parmigiano Reggiano 200g", "Parmigiano Reggiano", "dairy"),
    ("Parmesan gerieb. 100g", "Parmesan gerieben", "dairy"),
    ("Mozza.gerieb. 200g", "Mozzarella gerieben", "dairy"),
    ("Gouda Scheiben 400g", "Gouda Scheiben", "dairy"),
    ("Hirtenk. 200g", "Hirtenkäse", "dairy"),
    # spices and baking
    ("Ceylon Zimt 50g", "Ceylon Zimt", "pantry"),
    ("Kurkuma gemahlen 40g", "Kurkuma gemahlen", "pantry"),
    ("Muskatnuss 30g", "Muskatnuss", "pantry"),
    ("Pfeffer schwarz 50g", "Pfeffer Schwarz", "pantry"),
    ("Vanillinzucker 5x8g", "Vanillinzucker", "pantry"),
    ("Meersalz fein 500g", "Meersalz", "pantry"),
    # seafood
    ("Miesmuscheln 1kg", "Miesmuscheln", "fish"),
    ("Riesengarnelen 200g", "Riesengarnelen", "fish"),
    # dried fruit and nuts
    ("Cranberries getrock. 200g", "Cranberries getrocknet", "pantry"),
    ("Mandeln 200g", "Mandeln", "pantry"),
    # drinks
    ("Glühwein rot 1l", "Glühwein Rot", "drinks"),
    ("Sekt trocken 0,75l", "Sekt Trocken", "drinks"),
    ("Wintertee 20 Btl", "Wintertee", "drinks"),
    ("heißer Winterapf. 0,2l", "Heißer Winterapfel", "drinks"),
    # salads and vegetables
    ("Mini Romana 2 St.", "Romana", "vegetables"),
    ("Röschentriologie 400g", "Röschentriologie", "vegetables"),
    # ready meals
    ("Teriyaki Bowl 380g", "Teriyaki Bowl", "meals"),
    # household and decor: non-food (skipped, not reviewed)
    ("Amaryllis im Topf", "Amaryllis im Topf", "household"),
    ("Geschenkschleife 3er", "Geschenkschleife", "household"),
    ("Dessertteller 4er", "Dessertteller", "household"),
    ("Folienrollen Set", "Folienrollen Set", "household"),
    ("Standmixer 1000W", "Standmixer", "household"),
    ("Vakuumierer", "Vakuumierer", "household"),
    ("Digitale Löffelwaage", "Digitale Löffelwaage", "household"),
    ("WC Rein. Gel 750ml", "WC Rein Gel", "household"),
]


@pytest.mark.parametrize(("raw", "name", "cat"), NORM_CASES)
def test_normalize(raw, name, cat):
    n = normalize(raw)
    assert (n.name, n.category) == (name, cat)


def test_match_existing_exact_tokens_fuzzy():
    class P:
        def __init__(self, name, aliases=()):
            self.name, self.aliases = name, list(aliases)

    prods = [P("Vollmilch"), P("Rote Linsen"), P("Hinterschinken", ["Schinken"])]
    assert match_existing("vollmilch", prods) == "Vollmilch"
    assert match_existing("Linsen Rote", prods) == "Rote Linsen"
    assert match_existing("Hinterschinke", prods) == "Hinterschinken"
    assert match_existing("Milch", prods) is None


def test_decide_order(tmp_path):
    ks = KitchenStore(tmp_path / "k.db")
    ks.ensure_product("Milch")
    st = LidlStore(tmp_path / "l.db")
    cfg = LidlConfig(item_map={"Spülmittel Zitrone": "Spüli", "Xyzzy Plonk": ""})
    assert decide("H-Milch 1,5%", st, ks, cfg).name == "Milch"  # (b) existing product
    st.map("H-Milch 1,5%", "Drink")
    assert decide("H-Milch 1,5%", st, ks, cfg) == decide("H-Milch 1,5%", st, ks, cfg)
    assert decide("H-Milch 1,5%", st, ks, cfg).name == "Drink"  # (a) learned map wins
    assert decide("Spülmittel Zitrone", st, ks, cfg).name == "Spüli"  # (a) config map wins over non-food
    assert decide("Xyzzy Plonk", st, ks, cfg).kind == "ignore"
    assert decide("Bio Bananen", st, ks, cfg).kind == "new"  # (c)
    assert decide("Zahncreme", st, ks, cfg).kind == "ignore"  # (d)
    assert decide("Zahncreme", st, ks, LidlConfig(stock_nonfood=True)).kind == "new"
    assert decide("Xyzzy Plonk", st, ks, LidlConfig()).kind == "review"  # (e)
    for decor in ("Amaryllis im Topf", "Dessertteller 4er", "WC Rein. Gel 750ml", "Standmixer 1000W"):
        assert decide(decor, st, ks, cfg).kind == "ignore"  # household and decor: skipped, not reviewed
    assert decide("Teriyaki Bowl 380g", st, ks, cfg).kind == "new"


async def test_sync_new_items_nonfood_and_review(rig):
    sync, api, kstore, *_ = rig
    lines = [
        {"description": "Bioland Eier OKT 6er", "quantity": "1", "originalAmount": "2,29", "isWeight": False},
        {"description": "Zahncreme", "quantity": "1", "originalAmount": "1,29", "isWeight": False},
        {"description": "Xyzzy Plonk", "quantity": "1", "originalAmount": "1,00", "isWeight": False},
        {"description": "Bio Bananen", "quantity": "0,692", "originalAmount": "0,82", "isWeight": True},
    ]
    api.tickets[:] = [ticket("T9", "2026-12-10", lines)]
    await sync.run_once()
    eggs = kstore.find_product("Eier")
    assert eggs.category == "eggs" and kstore.stock_of(eggs.id)[0].qty == 1
    assert kstore.find_product("Zahncreme") is None
    assert [r["name"] for r in sync.store.review()] == ["Xyzzy Plonk"]
    assert kstore.stock_of(kstore.find_product("Bananen").id)[0].unit == "g"  # kg is kept in the base unit


async def test_reprocess_moves_rows_out_of_review(rig):
    sync, _, kstore, *_ = rig
    from personal_claude_assistant.lidl.parse import Item

    for n in ("H-Milch 1,5%", "Zahncreme", "Naturjoghurt mild", "Xyzzy Plonk"):
        sync.store.review_add("T0", Item(n, 2, None))
    out = await reprocess_review(sync.store, sync.kitchen, sync.cfg)
    assert out == {"stocked": 2, "ignored": 1, "still_review": 1}
    assert [r["name"] for r in sync.store.review()] == ["Xyzzy Plonk"]
    assert kstore.find_product("Naturjoghurt").category == "dairy"
    assert await sync.reprocess_review() == {"stocked": 0, "ignored": 0, "still_review": 1}


async def test_model_fallback_off_by_default_and_names_only(rig):
    sync, api, kstore, *_ = rig
    assert LidlConfig().model_normalize is False
    prompts: list[str] = []

    async def oneshot(p):
        prompts.append(p)
        return '{"Xyzzy Plonk": ["Plonk Saft", "drinks"]}'

    lines = [{"description": "Xyzzy Plonk", "quantity": "1", "originalAmount": "1,00", "isWeight": False}]
    api.tickets[:] = [ticket("T8", "2026-12-10", lines)]
    sync.oneshot = oneshot
    await sync.run_once()  # off: no call
    assert prompts == [] and [r["name"] for r in sync.store.review()] == ["Xyzzy Plonk"]
    sync.store.clear()
    sync.cfg = sync.cfg.model_copy(update={"model_normalize": True})
    api.tickets[:] = [ticket("T7", "2026-12-10", lines)]
    await sync.run_once()
    assert len(prompts) == 1 and "Xyzzy Plonk" in prompts[0]
    for secret in ("1,00", "2026", "Sampletown", "T7"):
        assert secret not in prompts[0]
    assert kstore.find_product("Plonk Saft").category == "drinks" and sync.store.review() == []


async def test_discarded_receipt_cannot_be_saved(rig):
    sync, *_ = rig
    await sync.run_once()
    sync.store.set_expense("T1", "discarded")
    assert sync.save_expense("T1") is None


async def test_old_receipts_get_no_card_on_first_sync(rig):
    sync, *_, cards = rig
    sync.cfg = sync.cfg.model_copy(update={"first_sync_days": 0})
    await sync.run_once()  # receipts are from 12-10 / 12-08, clock is 12-11
    assert cards == [] and sync.store.expense_status("T1") == "off"


async def test_sync_now_endpoint_and_cooldown(app_rig, tmp_path):
    feature, conn, http, api = app_rig
    now = [1000.0]
    feature.clock = lambda: now[0]
    tokmod.save_token(tmp_path, REFRESH)
    r = await http.post("/api/v1/connections/lidl/sync")
    assert r.status_code == 200
    assert set(r.json()) == {"ok", "needs_review", "new_receipts", "proposed", "to_stock", "to_review"}
    assert r.json()["new_receipts"] == 1
    again = await http.post("/api/v1/connections/lidl/sync")
    assert again.status_code == 429 and int(again.headers["Retry-After"]) >= 1
    now[0] += 61
    ok = await http.post("/api/v1/connections/lidl/sync")
    assert ok.status_code == 200 and ok.json()["new_receipts"] == 0


async def test_sync_now_conflicts_while_running_and_status_has_last_ok(app_rig, tmp_path):
    feature, _, http, _ = app_rig
    tokmod.save_token(tmp_path, REFRESH)
    await feature.sync_lock.acquire()
    try:
        r = await http.post("/api/v1/connections/lidl/sync")
        assert r.status_code == 409 and "already running" in r.json()["detail"]
    finally:
        feature.sync_lock.release()
    assert (await http.post("/api/v1/connections/lidl/sync")).json()["ok"] is True
    st = (await http.get("/api/v1/connections")).json()["connections"]["lidl"]["settings"]
    assert st["last_ok"] and st["syncing"] is False


async def test_sync_now_reports_failure(app_rig):
    feature, _, http, api = app_rig  # no token: the run stops with a reason
    r = await http.post("/api/v1/connections/lidl/sync")
    assert r.status_code == 502 and "not logged in" in r.json()["detail"]


async def test_lidl_commands_work_on_user_instances(app_rig):
    from personal_claude_assistant.core.interfaces import is_admin_only

    feature, *_ = app_rig
    handler = feature.commands()["lidl"]
    assert not is_admin_only(handler)
    assert "reprocess" in await handler(None, "help")
    assert "0 still to review" in await handler(None, "reprocess")


async def test_save_card_buttons_are_durable_and_survive_a_restart(rig, tmp_path):
    from personal_claude_assistant.core import actions as A

    old = A._registry
    A.set_registry(A.ActionRegistry(tmp_path / "actions.db"))
    try:
        sync, _, _, expenses, _, cards = rig
        await sync.run_once()
        text, actions, card = cards[0]
        ids = A.durable_ids(actions)
        assert set(ids) == {"Save", "Discard"}
        rid = A.registry().get(ids["Save"])["payload"]["receipt"]
        A.set_registry(A.ActionRegistry(tmp_path / "actions.db"))  # restart: only the stored action is left
        assert await A.registry().run(ids["Save"]) == "ok"
        assert sync.store.expense_status(rid) == "saved"
        assert A.registry().state(ids["Discard"]) == "used"
    finally:
        A.set_registry(old)


# -- the same Lidl account on two instances ---------------------------------------------------------


def test_account_fingerprint_is_stable_and_not_the_account():
    from personal_claude_assistant.lidl.accounts import fingerprint

    a = fingerprint(id_token({"sub": "abc-123", "email": EMAIL}))
    assert a and a == fingerprint(id_token({"sub": "abc-123"})) and "abc" not in a
    assert fingerprint(id_token({"email": EMAIL})) != a and fingerprint("nope") is None


def test_account_registry_first_one_keeps_syncing(tmp_path):
    from personal_claude_assistant.lidl.accounts import AccountRegistry

    path = tmp_path / "shared" / "lidl" / "accounts.json"
    alice = AccountRegistry(path, "alice", clock=lambda: 100.0)
    bob = AccountRegistry(path, "bob", clock=lambda: 200.0)
    alice.claim("fp1")
    bob.claim("fp2")
    assert alice.others() == [] and bob.others() == []
    bob.claim("fp1")
    assert alice.others() == ["bob"] and bob.others() == ["alice"]
    assert bob.is_later() and not alice.is_later()
    bob.claim("fp1", since=50.0)  # unchanged account: keeps its first time
    assert bob.is_later()
    bob.release()
    assert alice.others() == []
    assert AccountRegistry(None, "x").others() == []  # not managed: nothing to compare


async def test_duplicate_account_warns_and_the_later_instance_skips(app_rig, tmp_path):
    from personal_claude_assistant.lidl.accounts import SKIPPED, WARNING, AccountRegistry, fingerprint

    feature, conn, http, api = app_rig
    path = tmp_path / "shared" / "lidl" / "accounts.json"
    feature.accounts = AccountRegistry(path, "bob")
    AccountRegistry(path, "alice", clock=lambda: 1.0).claim(fingerprint(id_token({"email": EMAIL})))
    start = (await http.get("/api/v1/connections/lidl/auth")).json()
    url = f"com.lidlplus.app://callback?code=C9&state={start['state']}"
    r = await http.post("/api/v1/connections/lidl/callback", json={"state": start["state"], "url": url})
    assert r.status_code == 200
    st = (await http.get("/api/v1/connections")).json()["connections"]["lidl"]
    assert st["settings"]["warning"] == WARNING and st["settings"]["duplicate"]["skipped"] is True
    assert await feature.sync.run_once() == SKIPPED and feature.sync.store.count() == 0
    assert not any("/tickets" in str(q.url) for q in api.requests)
    synced = (await http.post("/api/v1/connections/lidl/sync")).json()
    assert synced["skipped"] == "duplicate"
    await http.delete("/api/v1/connections/lidl")
    assert AccountRegistry(path, "alice").others() == []  # disconnect removes this instance from the list


def test_keyring_entry_is_per_instance(tmp_path):
    from personal_claude_assistant.lidl.token import _account

    assert _account(tmp_path / "a") != _account(tmp_path / "b")


async def test_chat_tool_sync_status_gate_and_cooldown(app_rig, tmp_path, monkeypatch):
    from personal_claude_assistant.lidl import tools as T

    feature, *_ = app_rig
    seen = {}
    monkeypatch.setattr(
        T, "create_sdk_mcp_server", lambda name, tools: seen.update({t.name: t for t in tools})
    )
    _, names = feature.mcp_servers()["lidl"]
    assert names == ["mcp__lidl__lidl"] and feature.prompt()

    async def call(**a):
        return (await seen["lidl"].handler(a))["content"][0]["text"]

    assert "not connected" in await call(action="sync")
    tokmod.save_token(tmp_path, ROTATED)
    now = [1000.0]
    feature.clock = lambda: now[0]
    out = await call(action="sync")
    assert "1 new receipts" in out and "T1" not in out and ROTATED not in out
    assert "try again" in await call(action="sync")
    now[0] += 61
    async with feature.sync_lock:
        assert "already running" in await call(action="sync")
    assert "1 receipts" in await call(action="status") and "Error" in await call(action="x")
