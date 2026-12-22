# ruff: noqa: E501
"""Contracts logic: validated CRUD, totals per month/year and category, suggestions (recurring expenses,
contract letters), notice-deadline reminders and the action-inbox items. Never adds a suggestion by itself."""

from __future__ import annotations

import asyncio
import logging
import mimetypes
from collections import defaultdict
from collections.abc import Awaitable, Callable
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from ..paperwork.schema import iso_day, parse_period
from .calc import INTENTS, INTERVALS, RENEWALS, monthly_cents, outlook, yearly_cents
from .store import Contract, ContractStore

log = logging.getLogger("assistant")

Post = Callable[[str, int, str], Awaitable[None]]
LEADS = (30, 7)
GUESS = {
    "streaming": ("netflix", "disney", "prime", "dazn", "wow", "youtube", "apple tv", "paramount"),
    "music": ("spotify", "deezer", "apple music", "tidal"),
    "phone": ("mobilfunk", "telekom", "vodafone", "o2", "mobile", "handy"),
    "internet": ("internet", "dsl", "glasfaser", "fiber"),
    "insurance": ("versicherung", "insurance", "allianz", "huk"),
    "gym": ("gym", "fitness", "sport", "mcfit", "urban sports"),
    "energy": ("strom", "gas", "energie", "energy", "stadtwerke"),
    "software": ("icloud", "google one", "dropbox", "github", "adobe", "microsoft", "software"),
    "news": ("zeitung", "news", "spiegel", "times"),
}  # fmt: skip
SUGGEST_CADENCES = {"monthly": "monthly", "quarterly": "quarterly", "yearly": "yearly"}


class ContractError(ValueError):
    pass


def guess_category(text: str) -> str:
    low = (text or "").casefold()
    for cat, words in GUESS.items():
        if any(w in low for w in words):
            return cat
    return "other"


def _same(a: str, b: str) -> bool:
    a, b = (a or "").casefold().strip(), (b or "").casefold().strip()
    return bool(a and b and (a == b or a in b or b in a))


MAX_CENTS = 10**12
"""Ten billion per interval: far above any contract, far below what the database can store."""


def _cents(data: dict[str, Any]) -> int | None:
    if data.get("amount_cents") is not None:
        return int(data["amount_cents"])
    if data.get("amount") is not None:
        raw = str(data["amount"]).replace(",", ".")
        return round(float(raw) * 100)
    return None


def _text(v: Any, limit: int = 120) -> str:
    return " ".join(str(v or "").split())[:limit]


def clean(base: Contract, data: dict[str, Any]) -> Contract:
    """`base` with `data` applied and validated (unknown keys ignored)."""
    c = Contract(**base.json())
    try:
        if "name" in data:
            c.name = _text(data["name"], 80)
        for key in ("provider", "note", "doc", "source"):
            if key in data:
                setattr(c, key, _text(data[key], 200 if key in ("note", "doc") else 80))
        if "category" in data:
            c.category = _text(data["category"], 30).casefold() or "other"
        if "currency" in data:
            c.currency = _text(data["currency"], 8).upper() or "EUR"
        cents = _cents(data)
        if cents is not None:
            c.amount_cents = cents
        for key, allowed in (("interval", INTERVALS), ("renewal", RENEWALS)):
            if key in data:
                v = _text(data[key], 20).casefold()
                if v not in allowed:
                    raise ContractError(f"{key} must be one of {', '.join(allowed)}")
                setattr(c, key, v)
        for key in ("start", "cancelled_for"):
            if key in data:
                v = _text(data[key], 10)
                if v and iso_day(v) is None:
                    raise ContractError(f"{key} must be YYYY-MM-DD")
                setattr(c, key, v)
        for key in ("min_term", "notice"):
            if key in data:
                v = _text(data[key], 40)
                if v:
                    parse_period(v)
                setattr(c, key, v)
        if "intent" in data:
            v = _text(data["intent"], 20).casefold() or "keep"
            if v not in INTENTS:
                raise ContractError(f"intent must be one of {', '.join(INTENTS)}")
            c.intent = v
        if "end_of_month" in data:
            c.end_of_month = bool(data["end_of_month"])
        if "active" in data:
            c.active = bool(data["active"])
    except (TypeError, ValueError, OverflowError) as e:
        raise ContractError(str(e)) from None
    if not c.name:
        raise ContractError("a contract needs a name")
    if c.amount_cents < 0:
        raise ContractError("the amount cannot be negative")
    if c.amount_cents > MAX_CENTS:
        raise ContractError("the amount is too large")
    return c


class ContractService:
    def __init__(
        self,
        store: ContractStore,
        post: Post | None = None,
        clock: Callable[[], datetime] = datetime.now,
        hour: int = 9,
        leads: tuple[int, ...] = LEADS,
        recurring: Callable[[int], list[dict[str, Any]]] | None = None,
        letters: Callable[[], list[Any]] | None = None,
        min_count: int = 3,
    ) -> None:
        self.store, self.post, self.clock, self.hour = store, post, clock, hour
        self.leads = tuple(sorted(set(leads), reverse=True))
        self.recurring, self.letters, self.min_count = recurring, letters, min_count
        self.auto_pass: Callable[[], Awaitable[Any]] | None = None
        """Daily automation pass (contracts/automations.py)."""

    def today(self) -> date:
        return self.clock().date()

    # -- CRUD -----------------------------------------------------------------------------------
    def add(self, data: dict[str, Any]) -> Contract:
        base = Contract(0, "", start=self.today().isoformat())
        return self.store.insert(clean(base, data), self.clock())

    def update(self, cid: int, data: dict[str, Any]) -> Contract:
        c = self.get(cid)
        new = clean(c, data)
        self.store.save(new)
        return new

    def get(self, cid: int) -> Contract:
        c = self.store.get(int(cid))
        if c is None:
            raise LookupError(f"no contract #{cid}")
        return c

    def remove(self, cid: int) -> None:
        if not self.store.delete(int(cid)):
            raise LookupError(f"no contract #{cid}")

    def find(self, text: str) -> Contract | None:
        text = (text or "").strip()
        if text.lstrip("#").isdigit():
            return self.store.get(int(text.lstrip("#")))
        for c in self.store.all(False):
            if _same(c.name, text) or _same(c.provider, text):
                return c
        return None

    def cancel(self, cid: int, undo: bool = False) -> Contract:
        """Record that notice was given for the current term end (no more reminders for it)."""
        c = self.get(cid)
        if undo:
            c.cancelled_for = ""
        else:
            o = self.look(c)
            if o["end"] is None:
                raise ContractError("this contract has no term end to cancel for")
            c.cancelled_for = o["end"]
        self.store.save(c)
        return c

    # -- views ----------------------------------------------------------------------------------
    def look(self, c: Contract, today: date | None = None) -> dict[str, Any]:
        today = today or self.today()
        start = iso_day(c.start) or today
        o = outlook(
            start,
            c.min_term,
            c.notice,
            c.renewal,
            today,
            end_of_month=c.end_of_month,
            cancelled_for=iso_day(c.cancelled_for),
        )
        return {
            "end": o.end.isoformat() if o.end else None,
            "notice_by": o.notice_by.isoformat() if o.notice_by else None,
            "days_left": o.days_left,
            "renews": o.renews,
            "ended": o.ended,
        }

    def doc_file(self, c: Contract) -> Path | None:
        """The shared document file of a contract (``doc`` = ``shared:<name>``), if it is there."""
        from .merge import doc_path

        path = getattr(self.store, "path", None)
        return doc_path(Path(path), c.doc) if path else None

    def view(self, c: Contract) -> dict[str, Any]:
        f = self.doc_file(c)
        return {
            **c.json(),
            "doc_file": {
                "name": f.name,
                "mime": mimetypes.guess_type(f.name)[0] or "application/octet-stream",
            }
            if f
            else None,
            "monthly_cents": monthly_cents(c.amount_cents, c.interval),
            "yearly_cents": yearly_cents(c.amount_cents, c.interval),
            **self.look(c),
        }

    def views(self) -> list[dict[str, Any]]:
        return [self.view(c) for c in self.store.all()]

    def totals(self) -> dict[str, Any]:
        """Per currency: monthly and yearly total and per category (ended contracts are left out)."""
        acc: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
        year: dict[str, dict[str, int]] = defaultdict(
            lambda: defaultdict(int)
        )  # exact, not 12 x a rounded month
        for c in self.store.all():
            if self.look(c)["ended"]:
                continue
            acc[c.currency][c.category] += monthly_cents(c.amount_cents, c.interval)
            year[c.currency][c.category] += yearly_cents(c.amount_cents, c.interval)
        out = []
        for cur, cats in sorted(acc.items()):
            month = sum(cats.values())
            rows = [
                {"category": k, "monthly_cents": v, "yearly_cents": year[cur][k]}
                for k, v in sorted(cats.items(), key=lambda kv: -kv[1])
            ]
            out.append(
                {
                    "currency": cur,
                    "monthly_cents": month,
                    "yearly_cents": sum(year[cur].values()),
                    "by_category": rows,
                }
            )
        return {"totals": out}

    @staticmethod
    def money(cents: int, cur: str) -> str:
        return f"{cents / 100:.2f} {cur}"

    def overview_text(self) -> str:
        """ "What do I pay for?": the list, then totals per month/year and category."""
        items = self.views()
        if not items:
            return "No subscriptions or contracts saved yet."
        lines = []
        for v in items:
            if v["ended"]:
                continue
            per = {"weekly": "week", "monthly": "month", "quarterly": "quarter", "yearly": "year"}[
                v["interval"]
            ]
            when = f"; cancel by {v['notice_by']} to leave {v['end']}" if v["notice_by"] else ""
            if v["cancelled_for"]:
                when = f"; cancelled for {v['cancelled_for']}"
            lines.append(
                f"#{v['id']} {v['name']} ({v['category']}): {self.money(v['amount_cents'], v['currency'])}"
                f"/{per}{when}"
            )
        for t in self.totals()["totals"]:
            cats = ", ".join(f"{r['category']} {r['monthly_cents'] / 100:.2f}" for r in t["by_category"])
            lines.append(
                f"Total {t['currency']}: {t['monthly_cents'] / 100:.2f}/month, {t['yearly_cents'] / 100:.2f}/year"
                f" ({cats} per month)"
            )
        return "\n".join(lines)

    def upcoming(self, days: int = 90) -> list[dict[str, Any]]:
        """Open notice deadlines within `days`, soonest first."""
        out = [
            v
            for v in self.views()
            if v["notice_by"] and v["days_left"] is not None and v["days_left"] <= days
        ]
        return sorted(out, key=lambda v: v["notice_by"])

    # -- suggestions ----------------------------------------------------------------------------
    def _known(self, name: str, doc: str = "") -> bool:
        for c in self.store.all(False):
            if _same(c.name, name) or _same(c.provider, name) or (doc and c.doc == doc):
                return True
        return False

    def suggestions(self) -> list[dict[str, Any]]:
        """Confirmable candidates; nothing is added before `accept`. Dismissed and known ones are left out."""
        gone = self.store.dismissed()
        out: list[dict[str, Any]] = []
        today = self.today()
        for r in self.recurring(self.min_count) if self.recurring else []:
            interval = SUGGEST_CADENCES.get(str(r.get("cadence")))
            key = f"exp:{r['key']}"
            if interval is None or key in gone or self._known(str(r["key"])):
                continue
            lo, hi = int(r.get("min_cents") or r["avg_cents"]), int(r.get("max_cents") or r["avg_cents"])
            last = iso_day(str(r.get("last") or ""))
            if lo <= 0 or hi > lo * 1.15:
                continue  # a subscription charges (almost) the same every time
            if last is None or (today - last) > timedelta(
                days=45 if interval == "monthly" else 130 if interval == "quarterly" else 400
            ):
                continue  # not charged lately: probably already cancelled
            name = str(r["key"]).title()
            out.append({
                "key": key, "source": "expenses", "name": name, "provider": name,
                "category": guess_category(name), "amount_cents": int(r["avg_cents"]),
                "currency": r["currency"], "interval": interval, "start": str(r.get("first") or ""),
                "text": f"Looks like a {interval} subscription: {name} {int(r['avg_cents']) / 100:.2f} {r['currency']}",
            })  # fmt: skip
        for letter in self.letters() if self.letters else []:
            f = letter.fields
            key, doc = f"pw:{letter.id}", f"paperwork:{letter.id}"
            if f.type != "contract" or key in gone or self._known(f.sender, doc):
                continue
            out.append({
                "key": key, "source": "paperwork", "name": f.sender or "Contract", "provider": f.sender,
                "category": guess_category(f.sender + " " + f.summary), "interval": "monthly",
                "amount_cents": round((f.amount or 0) * 100), "currency": f.currency,
                "start": f.date, "min_term": f.term, "notice": f.notice, "doc": doc,
                "renewal": "monthly",
                "text": f"Contract letter from {f.sender or 'unknown'}"
                + (f", term {f.term}" if f.term else "") + (f", notice {f.notice}" if f.notice else ""),
            })  # fmt: skip
        return out

    def suggestion(self, key: str) -> dict[str, Any]:
        for s in self.suggestions():
            if s["key"] == key:
                return s
        raise LookupError("that suggestion is gone (added or dismissed already)")

    def accept(self, key: str, edits: dict[str, Any] | None = None) -> Contract:
        s = self.suggestion(key)
        data = {k: v for k, v in s.items() if k not in ("key", "text")}
        data.update(edits or {})
        return self.add(data)

    def dismiss(self, key: str) -> None:
        self.store.dismiss(key, self.clock())

    # -- reminders ------------------------------------------------------------------------------
    def due_reminders(self, today: date) -> list[tuple[str, int, dict[str, Any]]]:
        """(sent key, lead, view) per reminder due today and not sent yet: the smallest lead reached."""
        out = []
        for v in self.views():
            left = v["days_left"]
            if left is None or v["cancelled_for"]:
                continue
            reached = [n for n in self.leads if left <= n]
            if not reached:
                continue
            lead = min(reached)
            key = f"{v['id']}|{v['end']}|{lead}"
            if not self.store.was_sent(key):
                out.append((key, lead, v))
        return out

    @staticmethod
    def reminder_text(v: dict[str, Any]) -> str:
        left = v["days_left"]
        when = "today" if left == 0 else "tomorrow" if left == 1 else f"in {left} days"
        by = iso_day(v["notice_by"])
        day = f" ({by:%a %d %b})" if by else ""
        return f"Cancel {v['name']} by {v['notice_by']}{day}, that is {when}, to leave at {v['end']}."

    async def check(self, now: datetime | None = None) -> int:
        now = now or self.clock()
        if now.hour < self.hour:
            return 0
        if self.auto_pass is not None:
            try:
                await self.auto_pass()
            except Exception:
                log.exception("contracts: automation pass failed")
        if self.post is None:
            return 0
        sent = 0
        for key, lead, v in self.due_reminders(now.date()):
            await self.post(self.reminder_text(v), lead, "Contract notice")
            self.store.mark_sent(key, now)  # after the post: one that failed is tried again
            sent += 1
        return sent

    async def run(self, stop: asyncio.Event, every: float = 900.0) -> None:
        while not stop.is_set():
            try:
                await self.check()
            except Exception:
                log.exception("contracts: reminder pass failed")
            try:
                await asyncio.wait_for(stop.wait(), every)
            except TimeoutError:
                pass

    # -- action inbox ---------------------------------------------------------------------------
    def inbox_items(self) -> list[dict[str, Any]]:
        items = [
            {
                "id": f"contracts:notice:{v['id']}:{v['end']}",
                "kind": "money",
                "title": f"Cancel {v['name']} by {v['notice_by']}",
                "body": f"to leave at {v['end']} ({v['days_left']} days left)",
                "open": "money",
            }
            for v in self.upcoming(max(self.leads))
            if not v["cancelled_for"]
        ]
        for s in self.suggestions():
            items.append({
                "id": f"contracts:suggest:{s['key']}",
                "kind": "money",
                "title": f"Add {s['name']} to your subscriptions?",
                "body": s["text"],
                "open": "money",
            })  # fmt: skip
        return items
