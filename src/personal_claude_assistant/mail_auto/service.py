# ruff: noqa: E501
"""Mail automations: new and moved mail (core/events: MailArrived / MailMoved from mail_triage) become
autonomy proposals (core/autonomy_service). Levels come from the policy; defaults:

- ``mail.delivery`` (silent, A13): a shipping notice -> "Package from X · expected Thu" on My day; gone after
  the day (or when a "delivered" mail comes); undo dismisses it.
- ``mail.calendar_draft`` (ask, A14): an appointment confirmation -> a calendar event (never with guests);
  the local parser first, one redacted model call only when it can't read the date and time.
- ``mail.invoice_file`` (tell, A15): an invoice with a PDF -> a paperwork draft (to confirm as usual) and a
  todo "Pay <vendor> <amount> by <date>"; undo removes both. Jarvis never pays.
- ``mail.folder_rule`` (ask, A16): you moved N mails from one sender to one folder -> a rules.md row; undo
  removes it.
- ``mail.unsubscribe`` (ask, A17): no issue of a newsletter opened for N weeks -> the one-click unsubscribe.
- ``mail.reply_draft`` (ask, capped at ask: outside mail, A18): a needs-reply mail -> a reply draft (one
  redacted call) waiting in the Post tab. Never sent by Jarvis: the "I checked the draft" lock stays.

Proposal payloads and titles hold derived fields only (ids, a shop or vendor name, dates, an amount), never
the mail text or subject; parsing reads the text locally and keeps nothing."""

from __future__ import annotations

import asyncio
import logging
import re
import ssl
import tempfile
from collections.abc import Callable
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from ..core.autonomy import ActionKind, register_kind
from ..core.autonomy_service import autonomy
from ..mail_listener.rules import match, parse_rules
from ..mail_triage import unsubscribe as unsub
from ..mail_triage.events import MailArrived, MailMoved
from ..mail_triage.redact import redact_many, restore
from ..mail_triage.triage import BULK, REPLY, own_names
from ..util import atomic
from . import parse as P
from .store import AutoStore

log = logging.getLogger(__name__)

# A dropped connection while fetching a mail (the mail server closes idle or busy links now and then) is
# retried after these pauses (seconds) before the mail counts as not handled.
FETCH_RETRY_DELAYS: tuple[float, ...] = (3.0, 10.0)
_TRANSIENT = (ConnectionError, TimeoutError, ssl.SSLError)

DELIVERY = "mail.delivery"
CALENDAR = "mail.calendar_draft"
INVOICE = "mail.invoice_file"
RULE = "mail.folder_rule"
UNSUB = "mail.unsubscribe"
REPLY_DRAFT = "mail.reply_draft"

KINDS = {
    DELIVERY: ActionKind(DELIVERY, reversible=True, max_level="silent", default_level="silent",
                         title="Deliveries on My day"),
    CALENDAR: ActionKind(CALENDAR, reversible=True, max_level="tell", default_level="ask",
                         title="Appointments in mail -> calendar", max_per_day=10),
    INVOICE: ActionKind(INVOICE, reversible=True, max_level="tell", default_level="tell",
                        title="Invoice mails -> paperwork + pay-by todo", max_per_day=20),
    RULE: ActionKind(RULE, reversible=True, max_level="tell", default_level="ask",
                     title="Folder rules learned from your moves"),
    UNSUB: ActionKind(UNSUB, reversible=False, max_level="ask", default_level="ask",
                      title="Unsubscribe from ignored newsletters"),
    REPLY_DRAFT: ActionKind(REPLY_DRAFT, reversible=False, max_level="ask", default_level="ask",
                            risks=("send_external",), uses_model=True, max_per_day=20,
                            title="Reply drafts (never sent by Jarvis)"),
}  # fmt: skip

RULES_HEADING = "## Learned from your moves (Jarvis)"
_RULE_FOLDER = re.compile(r"[A-Za-z0-9_-]+")
_NOT_RULE_FOLDERS = {"inbox", "trash", "papierkorb", "junk", "spam", "archive", "archiv", "drafts", "sent"}
BODY_TO_MODEL = 4000
STALE_DAYS = 7
"""A parcel without an expected day leaves My day after this many days."""
PDF_CACHE = 20


def _wd(iso: str, today: date) -> str:
    if not iso:
        return "soon"
    d = date.fromisoformat(iso)
    if d == today:
        return "today"
    if d == today + timedelta(days=1):
        return "tomorrow"
    return f"{d:%a %d.%m.}"


def rule_line(sender: str, folder: str) -> str:
    return f"| `{sender}` | {folder} | - |"


def add_rule(path: Path, line: str) -> bool:
    """Adds `line` under the learned-rules heading (created when missing); False when it was there."""
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    lines = text.splitlines()
    if line in (ln.strip() for ln in lines):
        return False
    if RULES_HEADING not in lines:
        if lines and lines[-1].strip():
            lines.append("")
        lines += [RULES_HEADING, "", "| Sender | Folder | Exceptions |", "|---|---|---|", line]
    else:  # after the last table row under the heading
        last = i = lines.index(RULES_HEADING)
        while i + 1 < len(lines) and (not lines[i + 1].strip() or lines[i + 1].lstrip().startswith("|")):
            i += 1
            if lines[i].lstrip().startswith("|"):
                last = i
        lines.insert(last + 1, line)
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic.write_text(path, "\n".join(lines) + "\n")
    return True


def remove_rule(path: Path, line: str) -> bool:
    if not path.exists():
        return False
    lines = path.read_text(encoding="utf-8").splitlines()
    kept = [ln for ln in lines if ln.strip() != line]
    if len(kept) == len(lines):
        return False
    atomic.write_text(path, "\n".join(kept) + "\n")
    return True


def _pdf_text(data: bytes) -> str:
    from ..media.documents import pdf_text

    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "invoice.pdf"
        p.write_bytes(data)
        try:
            return pdf_text(p, 20_000)
        except Exception:  # noqa: BLE001 - a broken PDF: fall back to the mail text
            return ""


class MailAuto:
    def __init__(
        self,
        triage: Any,  # mail_triage.service.MailTriage
        store: AutoStore,
        cfg: Any,  # config.MailAutoConfig
        *,
        paperwork: Any = None,
        todos: Any = None,
        calendar: Any = None,
        rules_file: Path | None = None,
        notify: Any = None,
        now: Callable[[], datetime] = datetime.now,
    ) -> None:
        self.triage, self.store, self.cfg = triage, store, cfg
        self.paperwork, self.todos, self.calendar = paperwork, todos, calendar
        self.rules_file, self.notify, self.now = rules_file, notify, now
        self._pdfs: dict[int, list[tuple[str, bytes]]] = {}
        triage.prepared = store.drafts  # prepared reply drafts survive a restart
        handlers = {
            DELIVERY: (self._delivery_do, self._delivery_undo),
            CALENDAR: (self._calendar_do, self._calendar_undo),
            INVOICE: (self._invoice_do, self._invoice_undo),
            RULE: (self._rule_do, self._rule_undo),
            UNSUB: (self._unsub_do, None),
            REPLY_DRAFT: (self._reply_do, None),
        }
        for name, (do, undo) in handlers.items():
            register_kind(KINDS[name], do, undo)

    # ---- helpers -----------------------------------------------------------------------------
    @staticmethod
    def _on(kind: str) -> bool:
        auto = autonomy()
        return auto is not None and auto.policy.level_of(kind) != "off"

    async def _propose(self, kind: str, payload: dict[str, Any], title: str, source: str) -> Any:
        auto = autonomy()
        if auto is None:
            return None
        return await auto.propose(kind, payload, title=title, source=source)

    def _names(self, row: dict[str, Any], raw: bytes = b"") -> list[str]:
        """Names always masked: the sender, the configured ones and what this mail calls the user."""
        own = own_names(raw, getattr(self.triage, "me", set())) if raw else []
        return [n for n in [row["name"], *self.triage.cfg.redact_names, *own] if n and "@" not in n]

    async def _fetch_raw(self, row: dict[str, Any]) -> bytes:
        """The raw mail; transient connection errors are retried after FETCH_RETRY_DELAYS, others propagate."""
        for attempt, pause in enumerate((*FETCH_RETRY_DELAYS, None)):
            try:
                return await asyncio.to_thread(self.triage._fetch, row)
            except _TRANSIENT as e:
                if pause is None:
                    raise
                log.warning(
                    "mail auto: fetching mail %s failed (%s), retry %d",
                    row.get("id"),
                    type(e).__name__,
                    attempt + 1,
                )
                await asyncio.sleep(pause)
        raise AssertionError("unreachable")  # pragma: no cover

    # ---- triggers ------------------------------------------------------------------------------
    async def on_arrived(self, e: MailArrived) -> None:
        for mail_id in e.ids:
            row = self.triage.store.get(mail_id)
            if row is None:
                continue
            try:
                await self.handle(row)
            except Exception:  # noqa: BLE001 - one odd mail never stops the others
                log.exception("mail auto: mail %d not handled", mail_id)

    async def handle(self, row: dict[str, Any]) -> None:
        if autonomy() is None:
            return
        sender, name, subject, mid = row["sender"], row["name"], row["subject"], row["id"]
        source = f"mail:{mid}"
        if row["category"] == REPLY and self._on(REPLY_DRAFT) and self.store.mark(f"reply:{mid}"):
            who = name or sender
            await self._propose(REPLY_DRAFT, {"mail_id": mid}, f"Draft a reply to {who}?", source)
        want_delivery = self._on(DELIVERY) and P.delivery_candidate(sender, subject)
        want_appt = self.calendar is not None and self._on(CALENDAR) and P.appointment_candidate(subject)
        want_invoice = (
            (self.paperwork is not None or self.todos is not None)
            and self._on(INVOICE)
            and P.invoice_candidate(subject)
        )
        if not (want_delivery or want_appt or want_invoice):
            return
        from ..mail_triage.service import TriageError, body_text

        try:
            raw = await self._fetch_raw(row)
        except TriageError:
            return
        text = body_text(raw)
        today = self.now().date()
        if want_delivery and (d := P.parse_delivery(sender, name, subject, text, today)) is not None:
            await self._delivery(d, source, today)
            return
        if want_invoice and await self._invoice(row, raw, text, source):
            return
        if want_appt:
            await self._appointment(row, text, source, raw)

    async def _delivery(self, d: P.Delivery, source: str, today: date) -> None:
        cur = self.store.delivery(d.key)
        if d.delivered:
            if cur is not None:
                self.store.set_delivery(d.key, state="delivered")
            self.store.mark(f"delivery:{d.key}")  # a mail that comes after it does not bring it back
            return
        if cur is not None:  # a later mail about the same parcel: keep the newest expected day
            if d.expected and d.expected != cur["expected"]:
                self.store.set_delivery(d.key, expected=d.expected)
            return
        if d.expected and d.expected < today.isoformat():  # an old mail: that day is over
            return
        if not self.store.mark(f"delivery:{d.key}"):
            return
        payload = {"key": d.key, "shop": d.shop, "expected": d.expected}
        await self._propose(
            DELIVERY, payload, f"Package from {d.shop} · expected {_wd(d.expected, today)}", source
        )

    async def _appointment(self, row: dict[str, Any], text: str, source: str, raw: bytes = b"") -> None:
        key = f"appt:{row['message_id'] or row['id']}"
        if not self.store.mark(key):
            return
        now = self.now()
        appt = P.parse_appointment(row["subject"], row["name"], text, now)
        if appt is None:
            appt = await self._appointment_by_model(row, text, now, raw)
        if appt is None:
            return
        payload = {"title": appt.title, "start": appt.start, "location": appt.place}
        where = f" @ {appt.place}" if appt.place else ""
        title = f"Add to calendar: {appt.title}, {_wd(appt.day, now.date())} {appt.at}{where}"
        await self._propose(CALENDAR, payload, title, source)

    async def _appointment_by_model(
        self, row: dict[str, Any], text: str, now: datetime, raw: bytes = b""
    ) -> P.Appointment | None:
        """One redacted call, only for a confirmation the local parser couldn't read."""
        auto = autonomy()
        oneshot = getattr(self.triage, "oneshot", None)
        if not self.cfg.appointment_model or oneshot is None or auto is None:
            return None
        if not P.confirms(row["subject"], text) or not auto.policy.decide(CALENDAR):
            return None
        if auto.policy.model_blocked():
            return None
        (subject, body), mapping = redact_many([row["subject"], text[:BODY_TO_MODEL]], self._names(row, raw))
        prompt = P.APPOINTMENT_PROMPT.replace("{today}", now.date().isoformat())
        try:
            answer = await oneshot(f"{prompt}Subject: {subject}\n\n{body}", f"appointment {row['id']}")
        except Exception as e:  # noqa: BLE001 - no model now: no proposal
            log.info("mail auto: appointment call failed (%s)", type(e).__name__)
            return None
        return P.appointment_from_model(restore(answer or "", mapping), row["subject"], row["name"], now)

    async def _invoice(self, row: dict[str, Any], raw: bytes, text: str, source: str) -> bool:
        pdfs = P.pdf_attachments(raw)
        if not pdfs or not self.store.mark(f"invoice:{row['message_id'] or row['id']}"):
            return bool(pdfs)
        pdf_text = await asyncio.to_thread(_pdf_text, pdfs[0][1])
        inv = P.parse_invoice(row["name"], row["sender"], pdf_text.strip() or text, row["date"])
        self._remember_pdfs(row["id"], pdfs)
        payload = {
            "mail_id": row["id"], "vendor": inv.vendor, "amount": inv.amount, "currency": inv.currency,
            "due": inv.due, "date": inv.date, "debit": inv.debit,
        }  # fmt: skip
        what = "direct debit, nothing to pay" if inv.debit else f"todo: {inv.todo_text()}"
        await self._propose(INVOICE, payload, f"Invoice from {inv.vendor} filed in paperwork; {what}", source)
        return True

    def _remember_pdfs(self, mail_id: int, pdfs: list[tuple[str, bytes]]) -> None:
        self._pdfs[mail_id] = pdfs
        while len(self._pdfs) > PDF_CACHE:
            self._pdfs.pop(next(iter(self._pdfs)))

    async def on_moved(self, e: MailMoved) -> None:
        path, sender, folder = self.rules_file, e.sender.strip().lower(), e.dst
        if path is None or "@" not in sender or not self._on(RULE):
            return
        if not _RULE_FOLDER.fullmatch(folder) or folder.lower() in _NOT_RULE_FOLDERS:
            return
        if self.store.add_move(e.mail_id, sender, folder) < self.cfg.rule_after_moves:
            return
        rules = parse_rules(path.read_text(encoding="utf-8")) if path.exists() else []
        if match(rules, sender) is not None or not self.store.mark(f"rule:{sender}:{folder}"):
            return
        await self._propose(
            RULE, {"sender": sender, "folder": folder}, f"Always move mail from {sender} to {folder}?", "mail"
        )

    # ---- newsletters (A17) ---------------------------------------------------------------------
    def _refresh_seen(self, rows: list[dict[str, Any]]) -> None:
        """Updates the read flag of unread bulk entries from the mail server (headers only)."""
        groups: dict[tuple[str, int], list[dict[str, Any]]] = {}
        for r in rows:
            if r["unread"]:
                groups.setdefault((r["folder"], r["validity"]), []).append(r)
        if not groups:
            return
        s = self.triage.connect()
        try:
            for (folder, validity), items in groups.items():
                try:
                    if s.select(folder, readonly=True) != validity:
                        continue
                except Exception:  # noqa: BLE001 - folder gone
                    continue
                heads = s.headers([r["uid"] for r in items])
                for r in items:
                    if r["uid"] in heads and heads[r["uid"]][1]:
                        self.triage.store.update(r["id"], unread=0)
                        r["unread"] = 0
        finally:
            s.logout()

    async def check_newsletters(self) -> int:
        """Proposes unsubscribing from senders whose last issues stayed unread for `newsletter_weeks`."""
        if not self._on(UNSUB) or not self.triage.cfg.unsubscribe:
            return 0
        rows = [r for r in self.triage.store.by_category(BULK) if r["unsub"]]
        try:
            await asyncio.to_thread(self._refresh_seen, rows)
        except Exception as e:  # noqa: BLE001 - mail server away: try next round
            log.info("mail auto: newsletter flags not refreshed (%s)", type(e).__name__)
            return 0
        by_sender: dict[str, list[dict[str, Any]]] = {}
        for r in rows:
            by_sender.setdefault(r["sender"], []).append(r)
        cutoff = (self.triage.now() - timedelta(weeks=self.cfg.newsletter_weeks)).isoformat(
            timespec="seconds"
        )
        n = 0
        for sender, rs in by_sender.items():
            newest = rs[0]
            u = unsub.parse(newest["unsub"], newest["unsub_post"])
            if u is None or u.kind != unsub.ONE_CLICK or len(rs) < self.cfg.newsletter_min_issues:
                continue
            if any(not r["unread"] for r in rs) or min(r["date"] for r in rs) > cutoff:
                continue
            if not self.store.mark(f"unsub:{sender}"):
                continue
            who = newest["name"] or sender
            title = f"Unsubscribe from {who}? {len(rs)} issues unread in {self.cfg.newsletter_weeks} weeks"
            await self._propose(UNSUB, {"mail_id": newest["id"]}, title, "mail")
            n += 1
        return n

    # ---- handlers ------------------------------------------------------------------------------
    def _delivery_do(self, p: dict[str, Any]) -> dict[str, Any]:
        self.store.put_delivery(p["key"], p["shop"], p.get("expected") or "", self.now().isoformat())
        return {"undo": {"key": p["key"]}}

    def _delivery_undo(self, p: dict[str, Any]) -> None:
        self.store.drop_delivery(p["key"])

    async def _calendar_do(self, p: dict[str, Any]) -> dict[str, Any]:
        from ..tools.calendar import calendar_add

        args = {"title": p["title"], "start": p["start"], "confirm": True}  # never attendees
        if p.get("location"):
            args["location"] = p["location"]
        out = await calendar_add(self.calendar, args, None)
        if out.startswith("Error"):
            raise RuntimeError(out)
        m = re.search(r"\[([^\]]+)\]", out)
        return {"undo": {"id": m.group(1) if m else ""}}

    async def _calendar_undo(self, p: dict[str, Any]) -> None:
        from ..tools.calendar import calendar_delete

        if not p.get("id"):
            raise RuntimeError("event id unknown")
        out = await calendar_delete(self.calendar, {"id": p["id"], "confirm": True}, None)
        if out.startswith("Error"):
            raise RuntimeError(out)

    async def _pdfs_of(self, mail_id: int) -> list[tuple[str, bytes]]:
        if (cached := self._pdfs.get(mail_id)) is not None:
            return cached
        row = self.triage.store.get(mail_id)
        if row is None:
            return []
        return P.pdf_attachments(await self._fetch_raw(row))

    async def _invoice_do(self, p: dict[str, Any]) -> dict[str, Any]:
        from ..paperwork.schema import Deadline, Fields

        inv = P.Invoice(p["vendor"], p.get("amount"), p.get("currency") or "EUR", p.get("due") or "",
                        p.get("date") or "", bool(p.get("debit")))  # fmt: skip
        undo: dict[str, Any] = {"draft": "", "todo": 0}
        if self.paperwork is not None:
            pdfs = await self._pdfs_of(int(p["mail_id"]))
            if pdfs:
                fields = Fields(
                    sender=inv.vendor, type="invoice", date=inv.date,
                    deadlines=[Deadline(inv.due, "payment")] if inv.due and not inv.debit else [],
                    amount=inv.amount, currency=inv.currency, summary=f"Invoice from {inv.vendor} (from mail).",
                    action="" if inv.debit else "payment",
                )  # fmt: skip
                undo["draft"] = (await asyncio.to_thread(self.paperwork.draft_local, pdfs[:1], fields)).id
        if self.todos is not None and not inv.debit:
            t, dup = self.todos.add_checked(inv.todo_text(), due=inv.due or None, source="mail_auto")
            undo["todo"] = 0 if dup else t.id  # one that was there before is not ours to take back
        self._pdfs.pop(int(p["mail_id"]), None)
        return {"undo": undo}

    def _invoice_undo(self, p: dict[str, Any]) -> None:
        if p.get("draft") and self.paperwork is not None:
            try:
                self.paperwork.discard(p["draft"])
            except LookupError:
                pass  # saved or discarded already
        if p.get("todo") and self.todos is not None:
            self.todos.delete(int(p["todo"]))

    def _rule_do(self, p: dict[str, Any]) -> dict[str, Any]:
        if self.rules_file is None:
            raise RuntimeError("no rules file")
        add_rule(self.rules_file, rule_line(p["sender"], p["folder"]))
        return {"undo": {"sender": p["sender"], "folder": p["folder"]}}

    def _rule_undo(self, p: dict[str, Any]) -> None:
        if self.rules_file is not None:
            remove_rule(self.rules_file, rule_line(p["sender"], p["folder"]))

    async def _unsub_do(self, p: dict[str, Any]) -> None:
        out = await self.triage.unsubscribe(int(p["mail_id"]), True)
        if not out.get("done"):
            raise RuntimeError(str(out.get("error") or "not unsubscribed"))

    async def _reply_do(self, p: dict[str, Any]) -> None:
        """Prepares the draft only. It waits in the Post tab; sending stays with the user (reviewed lock)."""
        mail_id = int(p["mail_id"])
        out = await self.triage.draft(mail_id)
        self.triage.prepared[mail_id] = out["draft"]
        if self.notify is not None:
            row = self.triage.store.get(mail_id) or {}
            who = row.get("name") or row.get("sender") or "the mail"
            await self.notify.send(
                f"Reply draft for {who} is ready in Post. Check it there; it is sent only after you tick "
                "'I checked the draft'.",
                None, kind="nudge", tier="for_you", open="post", title="Reply draft",
            )  # fmt: skip

    # ---- My day ----------------------------------------------------------------------------------
    def expire(self) -> int:
        today = self.now().date()
        stale = (self.now() - timedelta(days=STALE_DAYS)).isoformat()
        return self.store.expire(today.isoformat(), stale)

    def today_items(self, now: datetime) -> list[dict[str, Any]]:
        self.expire()
        today = now.date()
        return [
            {"time": "", "kind": "delivery", "title": f"Package from {d['shop']}",
             "detail": f"expected {_wd(d['expected'], today)}", "done": False}
            for d in self.store.open_deliveries()
        ]  # fmt: skip

    def week_items(self, start: date, days: int) -> list[dict[str, Any]]:
        end = (start + timedelta(days=max(days, 0) - 1)).isoformat()
        return [
            {"date": d["expected"], "time": None, "kind": "delivery", "title": f"Package from {d['shop']}",
             "detail": "expected"}
            for d in self.store.open_deliveries()
            if d["expected"] and start.isoformat() <= d["expected"] <= end
        ]  # fmt: skip

    async def run(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            try:
                self.expire()
                await self.check_newsletters()
            except Exception:  # noqa: BLE001 - retried next round
                log.exception("mail auto: check failed")
            try:
                await asyncio.wait_for(stop.wait(), timeout=self.cfg.check_hours * 3600)
            except TimeoutError:
                pass
