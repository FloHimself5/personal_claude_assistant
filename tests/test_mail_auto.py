# ruff: noqa: E501
"""Mail automations (A13-A18): trigger -> propose -> do -> undo through the autonomy service, levels and caps,
and that no mail text reaches the done-log or the audit log. Synthetic mail on a fake mail server only."""

from __future__ import annotations

import asyncio
import json
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from fakes import Clock, FakeNotify
from test_mail_triage import ME, FakeClaude, FakeServer, make, raw

from personal_claude_assistant.calendar_g.client import Cal, Event
from personal_claude_assistant.config import MailAutoConfig
from personal_claude_assistant.core import actions as act
from personal_claude_assistant.core import autonomy as au
from personal_claude_assistant.core import events as ev
from personal_claude_assistant.core.autonomy import Policy
from personal_claude_assistant.core.autonomy_service import Autonomy, set_autonomy
from personal_claude_assistant.core.donelog import DoneLog
from personal_claude_assistant.mail_auto import parse as P
from personal_claude_assistant.mail_auto import service as S
from personal_claude_assistant.mail_auto.feature import MailAutoFeature
from personal_claude_assistant.mail_auto.service import MailAuto
from personal_claude_assistant.mail_auto.store import AutoStore
from personal_claude_assistant.mail_listener.rules import match, parse_rules
from personal_claude_assistant.mail_triage.events import MailArrived, MailMoved
from personal_claude_assistant.paperwork.service import PaperworkService
from personal_claude_assistant.paperwork.store import PaperworkStore
from personal_claude_assistant.todos.store import TodoStore

LOCAL_NOW = datetime(2026, 12, 11, 9, 0)
TZ = ZoneInfo("Europe/Berlin")


class FakeCal:
    """Calendar client stand-in: records created bodies and deletes."""

    def __init__(self) -> None:
        self.tz = TZ
        self.created: list[dict] = []
        self.deleted: list[str] = []
        self.events: dict[str, Event] = {}

    async def resolve(self, name):
        return Cal("primary", "Main", True)

    def calendar_of(self, event_id):
        return "primary"

    async def create(self, cal_id, body):
        self.created.append(body)
        eid = f"ev{len(self.created)}"
        start = datetime.fromisoformat(body["start"]["dateTime"])
        self.events[eid] = Event(eid, cal_id, "Main", body["summary"], start, start + timedelta(hours=1))
        return self.events[eid]

    async def get(self, cal_id, event_id):
        return self.events[event_id]

    async def delete(self, cal_id, event_id):
        self.deleted.append(event_id)
        self.events.pop(event_id, None)


class Audit:
    def __init__(self) -> None:
        self.rows: list = []

    def record(self, actor, action, target="", detail=None, result=""):
        self.rows.append((actor, action, target, detail, result))


@pytest.fixture
def env(tmp_path, monkeypatch):
    clock = Clock()
    act.set_registry(act.ActionRegistry(clock=clock))
    ev.reset_bus()
    server = FakeServer()
    server.folders_["Bills"] = {}
    server.validity["Bills"] = 1
    claude = FakeClaude('{"title": "Massage", "date": "2026-12-15", "time": "15:00", "place": "[ADRESSE_1]"}')
    triage = make(tmp_path, server, claude)
    audit = Audit()
    notify = FakeNotify()
    auto = Autonomy(Policy(), DoneLog(clock=clock, audit=audit), notify)
    set_autonomy(auto)
    pw = PaperworkService(
        PaperworkStore(tmp_path / "pw.db"), tmp_path / "pending", library_root=tmp_path / "lib"
    )
    todos = TodoStore(tmp_path / "todos.db")
    cal = FakeCal()
    rules = tmp_path / "rules.md"
    rules.write_text(
        "# Rules\n\n| Sender | Folder | Exceptions |\n|---|---|---|\n| `shop.example` | Shopping | - |\n"
    )
    now = SimpleNamespace(t=LOCAL_NOW)
    svc = MailAuto(triage, AutoStore(), MailAutoConfig(), paperwork=pw, todos=todos, calendar=cal,
                   rules_file=rules, notify=notify, now=lambda: now.t)  # fmt: skip
    ev.bus().subscribe(MailArrived, svc.on_arrived)
    ev.bus().subscribe(MailMoved, svc.on_moved)
    e = SimpleNamespace(server=server, triage=triage, auto=auto, audit=audit, notify=notify, pw=pw,
                        todos=todos, cal=cal, rules=rules, svc=svc, claude=claude, now=now)  # fmt: skip
    yield e
    set_autonomy(None)
    for name in S.KINDS:
        au.unregister_kind(name)
    act.set_registry(None)
    ev.reset_bus()
    todos.close()


async def sync(e) -> None:
    """One triage sync in a worker thread; waits until the mail events were handled."""
    e.triage._loop = asyncio.get_running_loop()
    await asyncio.to_thread(e.triage.sync)
    for f in e.triage.published:
        await asyncio.wrap_future(f)


def rows(e, kind: str = "") -> list[dict]:
    """Done-log rows (of one kind; personal test mail also gets a reply-draft ask)."""
    return [r for r in e.auto.log.recent(100) if not kind or r["kind"] == kind]


def assert_no_content(e, *texts: str) -> None:
    """Neither the done-log (titles, payloads) nor the audit log carry mail text."""
    blob = json.dumps(rows(e), ensure_ascii=False) + json.dumps(e.audit.rows, ensure_ascii=False, default=str)
    for t in texts:
        assert t not in blob


def mail_with_pdf(sender: str, subject: str, body: str, mid: str) -> bytes:
    from email.message import EmailMessage

    m = EmailMessage()
    m["From"], m["To"], m["Subject"], m["Message-ID"] = sender, ME, subject, mid
    m["Date"] = "Thu, 10 Dec 2026 08:41:00 +0100"
    m.set_content(body)
    m.add_attachment(b"%PDF-1.4 fake", maintype="application", subtype="pdf", filename="Rechnung.pdf")
    return m.as_bytes().replace(b"\n", b"\r\n")


# ---- A13 deliveries -------------------------------------------------------------------------------

SHIP_BODY = (
    "Hallo,\nIhre Sendung von Buchladen ist unterwegs.\nSendungsnummer: 00340434161234567890\n"
    "Voraussichtliche Zustellung: Donnerstag, 17.12.2026\nGEHEIMER-TEXT im Paketschein\n"
)


async def test_delivery_silent_on_my_day_undo_and_expiry(env):
    env.server.put(
        "INBOX", 1, raw(sender="DHL Paket <noreply@dhl.de>", subject="Ihr Paket kommt", body=SHIP_BODY)
    )
    await sync(env)
    (row,) = rows(env)
    assert (row["kind"], row["level"], row["state"]) == ("mail.delivery", "silent", "done")
    assert row["title"] == "Package from Buchladen · expected Thu 17.12."
    assert env.notify.sent == []  # silent: only the "Jarvis did" feed
    (item,) = env.svc.today_items(LOCAL_NOW)
    assert item["title"] == "Package from Buchladen" and item["detail"] == "expected Thu 17.12."
    assert env.svc.week_items(date(2026, 12, 12), 7)[0]["date"] == "2026-12-17"
    assert_no_content(env, "GEHEIMER", "00340434161234567890", "Ihr Paket kommt")
    # the same parcel again: no second item; undo dismisses it
    env.server.put(
        "INBOX",
        2,
        raw(sender="DHL Paket <noreply@dhl.de>", subject="Paket unterwegs", body=SHIP_BODY, mid="<m2@x>"),
    )
    await sync(env)
    assert len(rows(env)) == 1
    assert await env.auto.undo(row["id"]) == "undone"
    assert env.svc.today_items(LOCAL_NOW) == []


async def test_delivery_expires_and_delivered_mail_removes_it(env):
    env.server.put(
        "INBOX", 1, raw(sender="DHL Paket <noreply@dhl.de>", subject="Ihr Paket kommt", body=SHIP_BODY)
    )
    await sync(env)
    env.now.t = datetime(2026, 12, 18, 8, 0)  # the day after the expected day
    assert env.svc.today_items(env.now.t) == []
    # a second parcel, then the "delivered" mail
    env.now.t = LOCAL_NOW
    body = SHIP_BODY.replace("00340434161234567890", "00340434169999999999")
    env.server.put(
        "INBOX",
        2,
        raw(sender="DHL Paket <noreply@dhl.de>", subject="Paket unterwegs", body=body, mid="<m2@x>"),
    )
    await sync(env)
    assert len(env.svc.today_items(LOCAL_NOW)) == 1
    env.server.put(
        "INBOX",
        3,
        raw(
            sender="DHL Paket <noreply@dhl.de>", subject="Ihr Paket wurde zugestellt", body=body, mid="<m3@x>"
        ),
    )
    await sync(env)
    assert env.svc.today_items(LOCAL_NOW) == []


async def test_delivery_off_reads_nothing(env):
    env.auto.policy.levels = {"mail.*": "off"}
    env.server.put(
        "INBOX", 1, raw(sender="DHL Paket <noreply@dhl.de>", subject="Ihr Paket kommt", body=SHIP_BODY)
    )
    await sync(env)
    assert rows(env) == [] and env.server.fetched == []  # off: not even the text is read


def test_parse_delivery_rules():
    today = date(2026, 12, 11)
    d = P.parse_delivery(
        "shipment@shop.example",
        "Shop",
        "Your order has shipped",
        "Tracking number: 1Z999AA10123456784\nEstimated delivery: tomorrow",
        today,
    )
    assert d is not None and d.expected == "2026-12-12"
    assert (
        P.parse_delivery("friend@gmail.com", "Pat", "Paket für dich?", "Hast du mein Paket bekommen?", today)
        is None
    )
    assert not P.delivery_candidate("friend@gmail.com", "Hallo")


# ---- A14 appointments -------------------------------------------------------------------------------

APPT_SUBJECT = "=?utf-8?q?Terminbest=C3=A4tigung=3A_Kontrolle?="  # "Terminbestätigung: Kontrolle"
APPT_BODY = (
    "Hallo Alex,\nhiermit bestätigen wir Ihren Termin am 15.12.2026 um 10:30 Uhr.\n"
    "Ort: Hauptstraße 5, Musterstadt\nBitte bringen Sie VERSICHERTENKARTE-XYZ mit.\n"
)


async def test_appointment_ask_do_and_undo(env):
    env.server.put(
        "INBOX",
        1,
        raw(sender="Praxis Beispiel <praxis@praxis.example>", subject=APPT_SUBJECT, body=APPT_BODY),
    )
    await sync(env)
    (row,) = rows(env, "mail.calendar_draft")
    assert (row["kind"], row["level"], row["state"]) == ("mail.calendar_draft", "ask", "pending")
    assert row["title"] == "Add to calendar: Kontrolle, Tue 15.12. 10:30 @ Hauptstraße 5, Musterstadt"
    assert any(set(a or ()) == {"Do it", "Skip"} and t == row["title"] for t, a, _ in env.notify.sent)
    assert env.cal.created == []
    assert env.claude.prompts == []  # read locally, no model call
    assert await env.auto.approve(row["id"]) == "done"
    (body,) = env.cal.created
    assert body["summary"] == "Kontrolle" and body["start"]["dateTime"].startswith("2026-12-15T10:30")
    assert body["location"] == "Hauptstraße 5, Musterstadt" and "attendees" not in body  # never invites
    assert await env.auto.undo(row["id"]) == "undone"
    assert env.cal.deleted == ["ev1"]
    assert_no_content(env, "VERSICHERTENKARTE", "Terminbestätigung: Kontrolle")


async def test_appointment_skip_adds_nothing(env):
    env.server.put(
        "INBOX",
        1,
        raw(sender="Praxis Beispiel <praxis@praxis.example>", subject=APPT_SUBJECT, body=APPT_BODY),
    )
    await sync(env)
    (row,) = rows(env, "mail.calendar_draft")
    assert await env.auto.deny(row["id"]) == "denied"
    assert env.cal.created == []


async def test_appointment_model_fallback_is_redacted(env):
    body = "Hallo Alex Example,\nwir freuen uns auf Sie nächste Woche, wie besprochen.\nTel 0170 1234567\nMusterweg 12\n"
    env.server.put(
        "INBOX", 1, raw(sender="Spa <team@spa.example>", subject="Ihre Buchung ist bestätigt", body=body)
    )
    await sync(env)
    (prompt,) = env.claude.prompts
    assert "0170 1234567" not in prompt and "Alex" not in prompt and "Musterweg" not in prompt
    (row,) = rows(env)
    assert (
        row["title"] == "Add to calendar: Massage, Tue 15.12. 15:00 @ Musterweg 12"
    )  # placeholder filled back locally
    assert_no_content(env, "0170 1234567", "freuen uns")


async def test_appointment_model_call_masks_the_name_from_the_to_line(env):
    body = "Robin Beispiel\nKundennr. 12\n\nWir freuen uns auf Sie nächste Woche, wie besprochen.\n"
    mail = raw(
        sender="Spa <team@spa.example>",
        to=f"Robin Beispiel <{ME}>",
        subject="Ihre Buchung ist bestätigt",
        body=body,
    )
    env.server.put("INBOX", 1, mail)
    await sync(env)
    (prompt,) = env.claude.prompts
    assert "Robin" not in prompt and "Beispiel" not in prompt and "nächste Woche" in prompt


async def test_appointment_model_off_or_over_budget(env):
    env.svc.cfg = MailAutoConfig(appointment_model=False)
    body = "Wir freuen uns auf Sie nächste Woche.\n"
    env.server.put(
        "INBOX", 1, raw(sender="Spa <team@spa.example>", subject="Ihre Buchung ist bestätigt", body=body)
    )
    await sync(env)
    assert env.claude.prompts == [] and rows(env) == []
    env.svc.cfg = MailAutoConfig()
    env.auto.policy.budget = lambda: SimpleNamespace(reached=lambda: True)
    env.server.put(
        "INBOX",
        2,
        raw(sender="Spa <team@spa.example>", subject="Ihre Buchung ist bestätigt", body=body, mid="<m2@x>"),
    )
    await sync(env)
    assert env.claude.prompts == []


# ---- A15 invoices -------------------------------------------------------------------------------------


async def test_invoice_tell_files_draft_and_todo_undo_removes_both(env, monkeypatch):
    monkeypatch.setattr(
        S,
        "_pdf_text",
        lambda data: (
            "Rechnungsdatum: 10.12.2026\nRechnungsbetrag: 49,90 €\nZahlbar bis 24.12.2026\nKundennummer GEHEIM-4711"
        ),
    )
    env.server.put(
        "INBOX",
        1,
        mail_with_pdf(
            "Stromwerk Rechnungsservice <rechnung@stromwerk.example>",
            "Ihre Rechnung Dezember",
            "Anbei Ihre Rechnung.",
            "<inv1@x>",
        ),
    )
    await sync(env)
    (row,) = rows(env)
    assert (row["kind"], row["level"], row["state"]) == ("mail.invoice_file", "tell", "done")
    assert "Pay Stromwerk 49.90 EUR by 2026-12-24" in row["title"]
    text, actions, _ = env.notify.sent[0]
    assert list(actions) == ["Undo"]
    (draft,) = env.pw.store.drafts()
    assert draft.origin == "mail" and draft.fields.amount == 49.9 and draft.fields.type == "invoice"
    assert draft.fields.deadlines[0].date == "2026-12-24"
    (todo,) = env.todos.list(inbox=True)
    assert todo.text == "Pay Stromwerk 49.90 EUR by 2026-12-24" and todo.due == "2026-12-24"
    assert_no_content(env, "GEHEIM-4711", "Anbei Ihre Rechnung")
    assert await env.auto.undo(row["id"]) == "undone"
    assert env.pw.store.drafts() == [] and env.todos.list(inbox=True) == []


async def test_invoice_without_pdf_is_ignored_and_cap_is_tell(env):
    env.server.put(
        "INBOX",
        1,
        raw(sender="Shop <rechnung@shop2.example>", subject="Ihre Rechnung", body="Rechnungsbetrag 10,00 €"),
    )
    await sync(env)
    assert rows(env) == []
    pol = Policy(levels={"mail.*": "silent"})
    assert pol.level_of("mail.invoice_file") == "tell"  # raising stops at the cap
    assert all("pay" not in k.never and "pay" not in k.name for k in au.kinds() if k.name.startswith("mail."))


def test_parse_invoice_debit_and_within_days():
    inv = P.parse_invoice(
        "Telco Billing",
        "billing@telco.example",
        "Datum: 01.12.2026\nGesamtbetrag 1.234,56 EUR\nZahlbar innerhalb von 14 Tagen",
        "",
    )
    assert (inv.vendor, inv.amount, inv.due) == ("Telco", 1234.56, "2026-12-15")
    debit = P.parse_invoice(
        "",
        "billing@telco.example",
        "Summe 20,00 €. Der Betrag wird per Lastschrift abgebucht.",
        "2026-12-01T00:00:00",
    )
    assert debit.debit and debit.vendor == "Telco" and debit.due == ""


# ---- A16 folder rules -----------------------------------------------------------------------------


async def test_three_moves_propose_rule_do_and_undo(env):
    sender = "billing@telco.example"
    for uid in (1, 2, 3, 4):
        env.server.put(
            "INBOX", uid, raw(sender=f"Telco <{sender}>", subject=f"Info {uid}", mid=f"<t{uid}@x>")
        )
    env.server.put("INBOX", 5, raw(sender="Shop <news@shop.example>", subject="Info", mid="<s5@x>"))
    await sync(env)

    async def move(uid: int) -> None:
        data = env.server.folders_["INBOX"].pop(uid)
        env.server.folders_["Bills"][max(env.server.folders_["Bills"], default=0) + 1] = data
        await sync(env)

    await move(1)
    await move(2)
    assert rows(env, "mail.folder_rule") == []
    await move(3)
    (row,) = rows(env, "mail.folder_rule")
    assert (row["kind"], row["level"], row["state"]) == ("mail.folder_rule", "ask", "pending")
    await move(4)  # proposed once only
    assert len(rows(env, "mail.folder_rule")) == 1
    assert await env.auto.approve(row["id"]) == "done"
    hit = match(parse_rules(env.rules.read_text()), sender)
    assert hit is not None and hit[0].folder == "Bills"
    assert "## Learned from your moves" in env.rules.read_text()
    assert await env.auto.undo(row["id"]) == "undone"
    assert match(parse_rules(env.rules.read_text()), sender) is None
    assert "| `shop.example` | Shopping | - |" in env.rules.read_text()  # other rules untouched


async def test_sender_with_a_rule_gets_no_proposal(env):
    for i in (1, 2, 3):
        await env.svc.on_moved(MailMoved(i, "news@shop.example", "INBOX", "Bills"))
    assert rows(env) == []


def test_add_rule_inserts_under_heading(tmp_path):
    p = tmp_path / "r.md"
    assert S.add_rule(p, S.rule_line("a@b.example", "X"))
    p.write_text(p.read_text() + "\n## Other\ntext\n")
    assert S.add_rule(p, S.rule_line("c@d.example", "Y"))
    assert not S.add_rule(p, S.rule_line("c@d.example", "Y"))
    lines = p.read_text().splitlines()
    assert lines.index("| `c@d.example` | Y | - |") == lines.index("| `a@b.example` | X | - |") + 1


# ---- A17 newsletters --------------------------------------------------------------------------------

ONE_CLICK = (
    "List-Unsubscribe: <https://news.example/u>\r\nList-Unsubscribe-Post: List-Unsubscribe=One-Click\r\n"
)


def newsletter(env, read_uid: int | None = None) -> None:
    for uid, day in ((1, "12 Nov 2026"), (2, "26 Nov 2026"), (3, "08 Dec 2026")):
        env.server.put("INBOX", uid, raw(sender="Weekly <letter@news.example>", subject=f"Issue {uid}", mid=f"<n{uid}@x>",
                                         date=f"Thu, {day} 08:00:00 +0000", extra=ONE_CLICK))  # fmt: skip
    if read_uid is not None:
        env.server.seen.add(("INBOX", read_uid))


async def test_ignored_newsletter_ask_then_unsubscribe(env):
    newsletter(env)
    await sync(env)
    env.auto.policy.levels = {"mail.unsubscribe": "silent"}  # can't be raised: no undo for an unsubscribe
    assert await env.svc.check_newsletters() == 1
    (row,) = rows(env)
    assert (row["kind"], row["level"], row["state"]) == ("mail.unsubscribe", "ask", "pending")
    assert row["title"] == "Unsubscribe from Weekly? 3 issues unread in 4 weeks"
    assert env.triage.posted == []
    assert await env.auto.approve(row["id"]) == "done"
    assert env.triage.posted == ["https://news.example/u"]
    assert await env.auto.undo(row["id"]) == "not_undoable"
    assert await env.svc.check_newsletters() == 0  # proposed once


async def test_opened_newsletter_is_kept(env):
    newsletter(env, read_uid=2)  # read later in the mail app: the flag is refreshed from the server
    await sync(env)
    assert await env.svc.check_newsletters() == 0
    assert rows(env) == []


# ---- A18 reply drafts -------------------------------------------------------------------------------


async def test_reply_draft_ask_never_sends_and_cannot_be_raised(env):
    env.auto.policy.levels = {"mail.reply_draft": "silent", "mail.*": "silent"}
    assert env.auto.policy.level_of("mail.reply_draft") == "ask"
    assert "send_external" in au.get_kind("mail.reply_draft").never
    env.claude.answer = "Hallo [NAME_1], passt gut. Viele Grüße"
    env.server.put(
        "INBOX",
        1,
        raw(
            sender="Sam Example <sam@gmail.com>",
            subject="Kurze Frage?",
            body="Hallo,\nhast du am Freitag Zeit? PRIVAT-NOTIZ\nSam",
        ),
    )
    await sync(env)
    (row,) = [r for r in rows(env) if r["kind"] == "mail.reply_draft"]
    assert (row["level"], row["state"]) == ("ask", "pending") and row[
        "title"
    ] == "Draft a reply to Sam Example?"
    assert env.claude.prompts == []  # nothing drafted (no model call) before you say Do it
    assert await env.auto.approve(row["id"]) == "done"
    (prompt,) = env.claude.prompts
    assert "Sam" not in prompt  # redacted
    mail_id = row["payload"]["mail_id"]
    d = await env.triage.detail(mail_id)
    assert d["draft"]["body"].startswith("Hallo Sam") and d["draft"]["to"] == "sam@gmail.com"
    note = env.notify.sent[-1]
    assert note[2]["open"] == "post" and note[1] is None
    with pytest.raises(Exception, match="checked the draft"):
        env.triage.send(mail_id, "sam@gmail.com", "Re: Kurze Frage?", d["draft"]["body"], None)
    out = env.triage.send(mail_id, "sam@gmail.com", "Re: Kurze Frage?", d["draft"]["body"], True)
    assert out["sent"] is False and out["mode"] == "mail_app" and mail_id in env.triage.prepared
    env.triage.set_replied(mail_id)  # "Sent?" - yes: now the prepared draft is done with
    assert mail_id not in env.triage.prepared
    assert_no_content(env, "PRIVAT-NOTIZ", "Kurze Frage", "passt gut")


def test_prepared_drafts_survive_a_restart_and_can_be_discarded(tmp_path):
    from personal_claude_assistant.mail_auto.store import AutoStore

    path = tmp_path / "mail_auto.db"
    a = AutoStore(path)
    a.drafts[7] = {"to": "x@example.org", "subject": "Re: Hi", "body": "Hello"}
    a.close()
    b = AutoStore(path)
    assert b.drafts[7]["body"] == "Hello" and list(b.drafts) == [7] and b.drafts.get(8) is None
    b.drafts.pop(7, None)
    assert len(b.drafts) == 0
    b.close()


# ---- wiring -------------------------------------------------------------------------------------------


def test_feature_needs_mail_triage(tmp_path):
    from personal_claude_assistant.config import Settings
    from personal_claude_assistant.core.feature import FeatureContext

    ctx = FeatureContext(Settings(), {}, tmp_path)
    assert MailAutoFeature().build(ctx, MailAutoConfig()) is None


async def test_events_carry_ids_only(env):
    seen: list = []
    ev.bus().subscribe("*", seen.append)
    env.server.put("INBOX", 1, raw(subject="Hallo"))
    await sync(env)
    (arrived,) = [e for e in seen if isinstance(e, MailArrived)]
    assert arrived.ids == (1,) and arrived.topic == "mail.arrived"


async def test_fetch_retries_a_dropped_connection_then_gives_up(monkeypatch):
    import ssl

    from personal_claude_assistant.mail_auto import service as svc_mod
    from personal_claude_assistant.mail_listener.bridge_client import BridgeError
    from personal_claude_assistant.mail_triage.service import TriageError

    monkeypatch.setattr(svc_mod, "FETCH_RETRY_DELAYS", (0.0, 0.0))
    svc = object.__new__(svc_mod.MailAuto)
    calls: list[int] = []

    def flaky(row):
        calls.append(1)
        if len(calls) == 1:
            raise BridgeError("IMAP login failed: ConnectionError: connect failed (SSLEOFError)")
        if len(calls) == 2:
            raise ssl.SSLEOFError("EOF")
        return b"raw mail"

    svc.triage = SimpleNamespace(_fetch=flaky)
    assert await svc._fetch_raw({"id": 212}) == b"raw mail" and len(calls) == 3

    calls.clear()
    svc.triage = SimpleNamespace(
        _fetch=lambda row: calls.append(1) or (_ for _ in ()).throw(BridgeError("down"))
    )
    with pytest.raises(BridgeError):
        await svc._fetch_raw({"id": 212})
    assert len(calls) == 3  # first try + two retries

    calls.clear()
    svc.triage = SimpleNamespace(
        _fetch=lambda row: calls.append(1) or (_ for _ in ()).throw(TriageError("gone"))
    )
    with pytest.raises(TriageError):
        await svc._fetch_raw({"id": 212})
    assert len(calls) == 1  # not transient: no retry


async def test_delayed_parcel_is_tracked_again_after_its_first_day(env):
    """The row goes when the day has passed; the note "seen already" must not keep the new day out."""

    async def mail(n: int, subject: str, day: str = "") -> None:
        body = "Sendungsnummer: 00340434161234567890\n" + (
            f"Voraussichtliche Zustellung: {day}\n" if day else ""
        )
        sender = "DHL Paket <noreply@dhl.de>"
        env.server.put("INBOX", n, raw(sender=sender, subject=subject, body=body, mid=f"<m{n}@x>"))
        await sync(env)

    await mail(1, "Ihr Paket kommt", "17.12.2026")
    env.now.t = datetime(2026, 12, 18, 8, 0)
    assert env.svc.today_items(env.now.t) == []
    await mail(2, "Ihr Paket kommt", "17.12.2026")  # an old mail that comes late: nothing to expect
    assert env.svc.today_items(env.now.t) == []
    await mail(3, "Ihr Paket verspätet sich", "21.12.2026")
    (item,) = env.svc.today_items(env.now.t)
    assert item["detail"] == "expected Mon 21.12."
    env.now.t = datetime(2026, 12, 22, 8, 0)
    assert env.svc.today_items(env.now.t) == []
    await mail(4, "Ihr Paket wurde zugestellt")
    await mail(5, "Ihr Paket: Wie war die Zustellung?")  # after "delivered" nothing brings it back
    assert env.svc.today_items(env.now.t) == []


async def test_dismissed_parcel_stays_away(env):
    sender = "DHL Paket <noreply@dhl.de>"
    env.server.put("INBOX", 1, raw(sender=sender, subject="Ihr Paket kommt", body=SHIP_BODY))
    await sync(env)
    assert await env.auto.undo(rows(env)[0]["id"]) == "undone"
    env.now.t = datetime(2026, 12, 18, 8, 0)
    env.svc.expire()
    body = SHIP_BODY.replace("17.12.2026", "21.12.2026")
    env.server.put("INBOX", 2, raw(sender=sender, subject="Paket verspätet", body=body, mid="<m2@x>"))
    await sync(env)
    assert env.svc.today_items(env.now.t) == []
