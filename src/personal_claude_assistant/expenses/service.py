# ruff: noqa: E501
"""Expense logic over the store: add/edit/delete/undo (with events), splits, balances, settle-up, recurring
entries, trips, aggregates for questions, CSV export, quiet notices to the other members.

Privacy: the model only sees what a tool call returns (single entries, aggregates); there is no ledger dump."""

from __future__ import annotations

import asyncio
import csv
import json
import logging
import re
import time
import uuid
from collections.abc import Awaitable, Callable
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from ..core.notify import NOTICE_RETRY
from .categories import categorize
from .parser import Parsed, parse_expense
from .settle import Transfer, minimal_transfers
from .split import EQUAL, SplitError, largest_remainder, ratio_spec, split  # noqa: F401
from .store import ExpenseStore

log = logging.getLogger(__name__)

HOUSEHOLD = "household"
NS = uuid.UUID("6f1c2f0e-6a52-4d57-9a43-2d6d0f7b3a10")
SOURCES = ("chat", "receipt", "kitchen", "tile", "import", "recurring", "app")
TRIP_SOURCES = ("chat", "receipt", "kitchen", "tile", "app")
ENTRY_COLS = (
    "id,date,description,category,type,payer,amount,currency,original_amount,original_currency,"
    "exchange_rate,attachment,import_ref"
).split(",")
ALLOC_COLS = "entry_id,member,share,currency".split(",")
SYMBOLS = {"EUR": "€", "USD": "$", "GBP": "£"}
MAX_CATCHUP = 24
Post = Callable[[str], Awaitable[None]]


def money(cents: int, currency: str = "EUR") -> str:
    sign = "-" if cents < 0 else ""
    txt = f"{sign}{abs(cents) // 100}.{abs(cents) % 100:02d}"
    sym = SYMBOLS.get(currency)
    return f"{txt} {sym}" if sym == "€" else (f"{sym}{txt}" if sym else f"{txt} {currency}")


def dec(cents: int | None) -> str:
    return "" if cents is None else str(Decimal(cents).scaleb(-2).quantize(Decimal("0.01")))


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.casefold()).strip("-") or "group"


def safe_dir(name: str) -> str:
    return re.sub(r'[\\/:*?"<>|]+', "_", name).strip() or "group"


def parse_cents(value: Any) -> int:
    """'42.50' / '42,50' / 42.5 -> 4250."""
    from .parser import parse_amount

    if isinstance(value, int | float):
        return int((Decimal(str(value)) * 100).quantize(Decimal(1)))
    s = str(value).strip().lstrip("-")
    neg = str(value).strip().startswith("-")
    c = parse_amount(s)
    return -c if neg else c


class ExpenseService:
    def __init__(
        self,
        store: ExpenseStore,
        me: str,
        people: dict[str, str] | None = None,
        post: Post | None = None,
        *,
        currency: str = "EUR",
        category_rules: dict[str, list[str]] | None = None,
        export_dir: Path | None = None,
        tz: Any = None,
        poll_seconds: float = 10.0,
        notify_others: bool = True,
        extra_words: dict[str, str] | None = None,
    ) -> None:
        self.store = store
        self.me = me
        self.people = dict(people or {me: me.capitalize()})
        self.people.setdefault(me, me.capitalize())
        self.post = post
        self.currency = currency
        self.category_rules = category_rules or {}
        self.export_dir = export_dir
        self.tz = tz
        self.poll_seconds = poll_seconds
        self.notify_others = notify_others
        self.extra_words = extra_words or {}
        self.clock: Callable[[], float] = time.time
        self.on_added: Callable[[ExpenseService, dict[str, Any]], None] | None = None
        """Trigger for automations (expenses/automations.py): called with every new non-import entry."""
        self._booked: set[str] = set()  # ids of recurring entries known to exist (rows are never removed)
        self._not_booked: set[int] = set()
        self._notices_after = 0.0  # monotonic; later after one that reached no channel
        self.ensure_household()

    # -- basics ----------------------------------------------------------------------------------
    def today(self) -> date:
        return datetime.fromtimestamp(self.clock(), self.tz).date()

    def ensure_household(self) -> None:
        if self.store.group(HOUSEHOLD) is None:
            self.store.upsert_group(
                {"id": HOUSEHOLD, "name": "Household", "default_currency": self.currency, "kind": "household"}
            )
        self.store.add_members(HOUSEHOLD, list(self.people.items()))

    def display(self, group: str, key: str) -> str:
        return dict(self.store.members(group)).get(key) or self.people.get(key) or key

    def member_keys(self, group: str) -> list[str]:
        keys = [k for k, _ in self.store.members(group)]
        return sorted(keys, key=lambda k: (k != self.me, keys.index(k)))  # me first

    def resolve_member(self, name: str | None, group: str) -> str:
        n = (name or "").strip().casefold()
        if n in ("", "me", "i", "ich", "mich", "mir", "myself"):
            return self.me
        for k, d in self.store.members(group):
            if n in (k.casefold(), d.casefold()):
                return k
        raise LookupError(f"{name!r} is not a member of {self.group(group)['name']}")

    def group(self, ref: str | None = None) -> dict[str, Any]:
        if not ref:
            return self.store.group(HOUSEHOLD)  # type: ignore[return-value]
        g = self.store.group(ref)
        if g is None:
            for cand in self.store.groups(True):
                if cand["name"].casefold() == ref.casefold():
                    return cand
            raise LookupError(f"no group {ref!r}")
        return g

    def active_trip(self, day: date | None = None) -> dict[str, Any] | None:
        day = day or self.today()
        iso = day.isoformat()
        for g in reversed(self.store.groups()):
            if g["kind"] == "trip" and g["start"] and g["start"] <= iso and (not g["end"] or iso <= g["end"]):
                return g
        return None

    def route_group(self, group: str | None, day: date, source: str) -> dict[str, Any]:
        if group:
            return self.group(group)
        if source in TRIP_SOURCES and (t := self.active_trip(day)) is not None:
            return t
        return self.group()

    # -- add / edit / delete / undo --------------------------------------------------------------
    def _spec(self, g: dict[str, Any], split_spec: dict | None) -> dict:
        if split_spec:
            return split_spec
        if g["default_split"]:
            return json.loads(g["default_split"])
        return dict(EQUAL)

    def spec_from_parsed(self, p: Parsed, group: str, payer: str) -> dict | None:
        """Turn the parser's abstract split into an engine spec for ``group``."""
        keys = self.member_keys(group)
        s = p.split
        if not s:
            return None
        if s["kind"] == "equal":
            return dict(EQUAL)
        if s["kind"] == "only_me":
            return {"mode": "equal", "members": [self.me]}
        if s["kind"] == "only":
            return {"mode": "equal", "members": [self.resolve_member(s["who"], group)]}
        if s["kind"] == "ratio":
            if len(s["values"]) != len(keys):
                raise SplitError(f"{len(s['values'])} parts for {len(keys)} members")
            return ratio_spec(s["values"], keys)
        if s["kind"] == "mixed":
            label = s.get("fixed_for", "").casefold()
            who = self.me
            for k in keys:
                if k.casefold() in label or self.display(group, k).casefold() in label:
                    who = k
            rest = self.spec_from_parsed(Parsed(0, None, "", split=s["rest"]), group, payer) or dict(EQUAL)
            return {"mode": "mixed", "fixed": {who: s["fixed_cents"]}, "rest": rest}
        return None

    def add(
        self,
        description: str,
        amount_cents: int,
        *,
        group: str | None = None,
        day: date | str | None = None,
        category: str | None = None,
        type: str = "expense",
        payer: str | None = None,
        currency: str | None = None,
        split_spec: dict | None = None,
        allocations: dict[str, int] | None = None,
        source: str = "chat",
        uuid_: str | None = None,
        attachment: str = "",
        import_ref: str = "",
        created_by: str | None = None,
        original: tuple[int, str, str] | None = None,
        notify: bool = True,
    ) -> dict[str, Any]:
        """Create an entry; returns it (``duplicate: True`` when ``uuid_`` already exists)."""
        if type not in ("expense", "income", "transfer"):
            raise ValueError("type must be expense, income or transfer")
        description = " ".join(description.split())
        if not description:
            raise ValueError("the expense needs a description")
        if amount_cents == 0 or (type != "expense" and amount_cents < 0):
            raise ValueError("the amount must be a non-zero number (negative only for refund-type expenses)")
        d = date.fromisoformat(day) if isinstance(day, str) else (day or self.today())
        g = self.route_group(group, d, source)
        eid = uuid_ or str(uuid.uuid4())
        if (old := self.store.entry(eid)) is not None:
            return {**old, "duplicate": True}
        payer_key = self.resolve_member(payer, g["id"])
        cur = (currency or g["default_currency"]).upper()
        sure = True
        if category is None:
            category, sure = categorize(description, self.category_rules, self.extra_words)
        spec = self._spec(g, split_spec)
        signed = -amount_cents if type == "income" else amount_cents
        if allocations is None:
            allocations = split(signed, spec, self.member_keys(g["id"]))
        elif sum(allocations.values()) != signed:
            raise SplitError("allocations do not add up to the amount")
        now = self.clock()
        e = {
            "id": eid, "group_id": g["id"], "date": d.isoformat(), "description": description,
            "category": category, "type": type, "payer": payer_key, "amount_cents": amount_cents,
            "currency": cur, "created_by": created_by or self.me, "created_at": now, "source": source,
            "attachment": attachment, "import_ref": import_ref, "split": json.dumps(spec, sort_keys=True),
            "original_amount_cents": original[0] if original else None,
            "original_currency": original[1] if original else "",
            "exchange_rate": original[2] if original else "", "updated_at": None, "deleted_at": None,
        }  # fmt: skip
        if not self.store.insert_entry(e, allocations):
            return {**(self.store.entry(eid) or e), "duplicate": True}
        e["allocations"] = allocations
        self.store.add_event(e["created_by"], eid, "add", None, self._snap(e), now)
        if notify and source != "import":
            self._notice("added", e)
        if self.on_added is not None and source != "import":
            try:
                self.on_added(self, e)
            except Exception:  # noqa: BLE001 - an automation must never break saving
                log.exception("expenses: on_added hook failed")
        e["category_sure"] = sure
        e["duplicate"] = False
        return e

    @staticmethod
    def _snap(e: dict[str, Any]) -> dict[str, Any]:
        keys = (
            "group_id",
            "date",
            "description",
            "category",
            "type",
            "payer",
            "amount_cents",
            "currency",
            "split",
        )
        return {**{k: e.get(k) for k in keys}, "allocations": dict(e.get("allocations") or {})}

    def get(self, ref: str) -> dict[str, Any]:
        e = self.store.entry(ref)
        if e is None:
            hits = self.store.find_entry_prefix(ref) if len(ref) >= 4 else []
            if len(hits) == 1:
                e = self.store.entry(hits[0])
        if e is None:
            raise LookupError(f"no expense {ref!r}")
        return e

    def edit(self, ref: str, who: str | None = None, **fields: Any) -> dict[str, Any]:
        """Change description, category, date, amount_cents, payer, currency, type or split_spec."""
        e = self.get(ref)
        if e["deleted_at"] is not None:
            raise ValueError("that expense was deleted (undo it first)")
        old = self._snap(e)
        new = dict(e)
        gid = e["group_id"]
        for k in ("description", "category", "currency"):
            if fields.get(k) is not None:
                new[k] = " ".join(str(fields[k]).split()) if k != "currency" else str(fields[k]).upper()
        if fields.get("day") is not None:
            new["date"] = date.fromisoformat(str(fields["day"])).isoformat()
        if fields.get("type") is not None:
            if fields["type"] not in ("expense", "income", "transfer"):
                raise ValueError("bad type")
            new["type"] = fields["type"]
        if fields.get("amount_cents") is not None:
            new["amount_cents"] = int(fields["amount_cents"])
        if fields.get("payer") is not None:
            new["payer"] = self.resolve_member(fields["payer"], gid)
        recompute = any(fields.get(k) is not None for k in ("amount_cents", "payer", "split_spec", "type"))
        alloc = None
        if fields.get("split_spec"):
            new["split"] = json.dumps(fields["split_spec"], sort_keys=True)
        if recompute and new["type"] != "transfer":
            signed = -new["amount_cents"] if new["type"] == "income" else new["amount_cents"]
            spec = json.loads(new["split"]) if new["split"] else dict(EQUAL)
            if (
                spec.get("mode") == "amounts"
                and not fields.get("split_spec")
                and signed != sum(e["allocations"].values())
            ):
                raise SplitError("the amount changed: give a new split")
            alloc = split(signed, spec, self.member_keys(gid))
        elif new["type"] == "transfer" and fields.get("amount_cents") is not None:
            (only,) = e["allocations"]
            alloc = {only: new["amount_cents"]}
        if fields.get("description") is not None and fields.get("category") is None:
            new["category"], _ = categorize(new["description"], self.category_rules, self.extra_words)
        if alloc == e["allocations"]:
            alloc = None  # recomputed to the same shares: nothing changed (keeps retried edits idempotent)
        cols = ("date", "description", "category", "type", "payer", "amount_cents", "currency", "split")
        upd = {k: new[k] for k in cols if new[k] != e[k]}
        if not upd and alloc is None:
            return e
        upd["updated_at"] = self.clock()
        self.store.replace_entry(e["id"], upd, alloc)
        out = self.store.entry(e["id"]) or e
        self.store.add_event(who or self.me, e["id"], "edit", old, self._snap(out), self.clock())
        self._notice("edited", out)
        return out

    def delete(self, ref: str, who: str | None = None) -> dict[str, Any]:
        e = self.get(ref)
        if e["deleted_at"] is not None:
            return e
        self.store.replace_entry(e["id"], {"deleted_at": self.clock()}, None)
        self.store.add_event(who or self.me, e["id"], "delete", self._snap(e), None, self.clock())
        self._notice("removed", e)
        return self.store.entry(e["id"]) or e

    def undo(self, ref: str, who: str | None = None) -> dict[str, Any]:
        """Revert the entry's latest step: an add is removed, a delete restored, an edit set back."""
        e = self.get(ref)
        steps: list[dict[str, Any]] = []  # what still counts: each undo took back the step before it
        for ev in self.store.events(e["id"]):
            if ev["kind"] != "undo":
                steps.append(ev)
            elif steps:
                steps.pop()
        if not steps:
            raise ValueError("nothing to undo")
        last = steps[-1]
        who = who or self.me
        if last["kind"] == "add":
            self.store.replace_entry(e["id"], {"deleted_at": self.clock()}, None)
        elif last["kind"] == "delete":
            self.store.replace_entry(e["id"], {"deleted_at": None}, None)
        else:
            old = json.loads(last["old"])
            alloc = old.pop("allocations")
            old.pop("group_id", None)
            self.store.replace_entry(
                e["id"], {**old, "updated_at": self.clock()}, {m: int(c) for m, c in alloc.items()}
            )
        out = self.store.entry(e["id"]) or e
        self.store.add_event(who, e["id"], "undo", {"of": last["kind"]}, self._snap(out), self.clock())
        return out

    def last_entry(self, mine: bool = True) -> dict[str, Any] | None:
        rows = [r for r in self.store.list_entries(None, 30) if not mine or r["created_by"] == self.me]
        return rows[0] if rows else None

    # -- notices ---------------------------------------------------------------------------------
    def _notice(self, verb: str, e: dict[str, Any]) -> None:
        if not self.notify_others or e["type"] == "transfer" and verb == "edited":
            return
        gid = e["group_id"]
        for key in dict(self.store.members(gid)):
            if key == self.me or key not in self.people:
                continue
            share = e["allocations"].get(key, 0)
            if key != e["payer"] and not share:
                continue
            who = self.people.get(self.me, self.me.capitalize())
            cur = e["currency"]
            if e["type"] == "transfer":
                text = f"💶 {who} marked {money(e['amount_cents'], cur)} as paid ({e['description']})"
            else:
                text = f"💶 {who} {verb} {e['description'][:1].upper() + e['description'][1:]} {money(e['amount_cents'], cur)}"
                if share or key == e["payer"]:
                    text += f" (you {money(share, cur)})"
            self.store.add_notice(key, text, self.clock())

    async def deliver_notices(self) -> int:
        if self.post is None:
            return 0
        n = 0
        for nid, text in self.store.pending_notices(self.me):
            try:
                await self.post(text)
            except Exception as e:  # noqa: BLE001 - it stays pending
                log.warning(
                    "expenses: notice not delivered, trying again later (%s: %s)", type(e).__name__, e
                )
                self._notices_after = time.monotonic() + NOTICE_RETRY
                break
            self.store.mark_delivered(nid)
            n += 1
        return n

    # -- balances / settle-up --------------------------------------------------------------------
    def balances(self, group: str | None = None) -> dict[str, dict[str, int]]:
        """currency -> member -> cents (> 0 is owed money, < 0 owes); every member listed."""
        g = self.group(group)
        paid, owed = self.store.paid_owed(g["id"])
        out: dict[str, dict[str, int]] = {g["default_currency"]: {}}
        for cur, _m in list(paid) + list(owed):
            out.setdefault(cur, {})
        for cur, d in out.items():
            for k in self.member_keys(g["id"]):
                d[k] = paid.get((cur, k), 0) - owed.get((cur, k), 0)
            for c, m in list(paid) + list(owed):  # ex-members still count
                if c == cur and m not in d:
                    d[m] = paid.get((c, m), 0) - owed.get((c, m), 0)
        return out

    def settle_plan(self, group: str | None = None) -> dict[str, list[Transfer]]:
        return {cur: minimal_transfers(b) for cur, b in self.balances(group).items()}

    def mark_paid(
        self, payer: str | None, receiver: str, cents: int | None = None, group: str | None = None,
        currency: str | None = None, source: str = "chat",
    ) -> dict[str, Any]:  # fmt: skip
        g = self.group(group)
        a, b = self.resolve_member(payer, g["id"]), self.resolve_member(receiver, g["id"])
        if a == b:
            raise ValueError("payer and receiver are the same person")
        cur = (currency or g["default_currency"]).upper()
        if cents is None:
            plan = [t for t in self.settle_plan(g["id"]).get(cur, []) if t.payer == a and t.receiver == b]
            if not plan:
                raise ValueError(
                    f"{self.display(g['id'], a)} does not owe {self.display(g['id'], b)} anything"
                )
            cents = plan[0].cents
        if cents <= 0:
            raise ValueError("the amount must be positive")
        return self.add(
            "Settle up", cents, group=g["id"], type="transfer", payer=a, currency=cur, category="transfer",
            allocations={b: cents}, source=source,
        )  # fmt: skip

    def balance_text(self, group: str | None = None) -> str:
        g = self.group(group)
        lines = []
        for cur, bal in self.balances(g["id"]).items():
            if not any(bal.values()):
                if cur == g["default_currency"]:
                    lines.append(f"All square in {g['name']} ({cur}).")
                continue
            lines.append(f"{g['name']} ({cur}):")
            for t in minimal_transfers(bal):
                p, r = self.display(g["id"], t.payer), self.display(g["id"], t.receiver)
                p = "You" if t.payer == self.me else p
                lines.append(
                    f"- {p} {'owe' if p == 'You' else 'owes'} {'you' if t.receiver == self.me else r} {money(t.cents, cur)}"
                )
        return "\n".join(lines) or "Nothing yet."

    # -- trips -----------------------------------------------------------------------------------
    def trip_start(
        self, name: str, currency: str | None = None, until: str | None = None, guests: list[str] | None = None,
        start: date | None = None,
    ) -> dict[str, Any]:  # fmt: skip
        name = " ".join(name.split())
        if not name:
            raise ValueError("the trip needs a name")
        if until:
            until = date.fromisoformat(until).isoformat()
        start = start or self.today()
        gid = f"trip-{slug(name)}-{start.strftime('%Y%m')}"
        if self.store.group(gid) is not None:
            raise ValueError(f"trip {name!r} already exists")
        self.store.upsert_group(
            {"id": gid, "name": name, "default_currency": (currency or self.currency).upper(), "kind": "trip",
             "start": start.isoformat(), "end": until or ""}
        )  # fmt: skip
        self.store.add_members(gid, [(k, self.display(HOUSEHOLD, k)) for k in self.member_keys(HOUSEHOLD)])
        self.store.add_members(gid, [(g.strip(), g.strip()) for g in guests or [] if g.strip()])
        return self.store.group(gid)  # type: ignore[return-value]

    def trip_end(self, name: str | None = None) -> dict[str, Any]:
        g = self.group(name) if name else self.active_trip()
        if g is None or g["kind"] != "trip":
            raise LookupError("no active trip")
        self.store.upsert_group({**g, "end": self.today().isoformat(), "archived": 1})
        return self.store.group(g["id"])  # type: ignore[return-value]

    # -- recurring -------------------------------------------------------------------------------
    def add_recurring(
        self, description: str, amount_cents: int, day: int, *, payer: str | None = None, group: str | None = None,
        split_spec: dict | None = None, category: str | None = None, currency: str | None = None,
    ) -> int:  # fmt: skip
        if not 1 <= day <= 31:
            raise ValueError("day of month must be 1-31")
        if amount_cents <= 0 or not description.strip():
            raise ValueError("needs a description and a positive amount")
        g = self.group(group)
        spec = split_spec or self._spec(g, None)
        split(amount_cents, spec, self.member_keys(g["id"]))  # one that never adds up would stop all bookings
        cat = category or categorize(description, self.category_rules, self.extra_words)[0]
        return self.store.add_recurring(
            {"group_id": g["id"], "description": description.strip(), "category": cat,
             "payer": self.resolve_member(payer, g["id"]), "amount_cents": amount_cents,
             "currency": (currency or g["default_currency"]).upper(),
             "split": json.dumps(spec, sort_keys=True), "day": day,
             "start": self.today().isoformat(), "created_by": self.me}
        )  # fmt: skip

    def materialise(self, today: date | None = None) -> int:
        """Create the due recurring entries (one per definition and month, idempotent by a derived id).
        Looks at the last ``MAX_CATCHUP`` months up to today, and asks the store about a month only
        until its entry is known to exist: this runs on every poll."""
        today = today or self.today()
        made = 0
        for r in self.store.recurring():
            try:
                made += self._materialise(r, today)
            except (ValueError, LookupError):  # one odd definition must not stop the others and the notices
                if r["id"] not in self._not_booked:  # said once, not on every poll
                    self._not_booked.add(r["id"])
                    log.exception("expenses: recurring entry %s cannot be booked", r["id"])
        return made

    def _materialise(self, r: dict[str, Any], today: date) -> int:
        this_month = today.year * 12 + today.month - 1
        made = 0
        start = date.fromisoformat(r["start"])
        first = max(start.year * 12 + start.month - 1, this_month - MAX_CATCHUP + 1)
        for index in range(first, this_month + 1):
            y, m = index // 12, index % 12 + 1
            last = (date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1)).day
            due = date(y, m, min(r["day"], last))
            if due > today:
                break
            if due < start:
                continue
            ref = f"rec:{r['id']}:{y:04d}-{m:02d}"
            eid = str(uuid.uuid5(NS, f"{r['group_id']}:{ref}"))
            if eid in self._booked:
                continue
            res = self.add(
                r["description"], r["amount_cents"], group=r["group_id"], day=due, category=r["category"],
                payer=r["payer"], currency=r["currency"], split_spec=json.loads(r["split"] or "null"),
                source="recurring", uuid_=eid, import_ref=ref, created_by=r["created_by"], notify=False,
            )  # fmt: skip
            self._booked.add(eid)
            made += 0 if res.get("duplicate") else 1
        return made

    # -- questions (E53), export (E50) -----------------------------------------------------------
    def query(self, by: str = "category", **kw: Any) -> list[dict[str, Any]]:
        ref = kw.pop("group", None)
        gid = self.group(ref)["id"] if ref else None
        if kw.get("payer"):
            kw["payer"] = self.resolve_member(kw["payer"], gid or HOUSEHOLD)
        return self.store.aggregate(by, gid=gid, **{k: v for k, v in kw.items() if v})

    def export_csv(self, group: str | None = None, out: Path | None = None) -> list[Path]:
        g = self.group(group)
        out = out or (self.export_dir or Path(".")) / "Finances" / safe_dir(g["name"])
        out.mkdir(parents=True, exist_ok=True)
        rows = self.store.list_entries(g["id"], 10**9)
        ep, ap = out / "entries.csv", out / "allocations.csv"
        with (
            ep.open("w", newline="", encoding="utf-8") as f,
            ap.open("w", newline="", encoding="utf-8") as fa,
        ):
            we, wa = csv.writer(f), csv.writer(fa)
            we.writerow(ENTRY_COLS)
            wa.writerow(ALLOC_COLS)
            for e in sorted(rows, key=lambda r: (r["date"], r["created_at"])):
                we.writerow([
                    e["id"], e["date"], e["description"], e["category"], e["type"], e["payer"],
                    dec(e["amount_cents"]), e["currency"], dec(e["original_amount_cents"]),
                    e["original_currency"], e["exchange_rate"], e["attachment"], e["import_ref"],
                ])  # fmt: skip
                sign = -1 if e["type"] == "income" else 1  # neutral format: magnitudes, direction via type
                for m, c in e["allocations"].items():
                    wa.writerow([e["id"], m, dec(c * sign), e["currency"]])
        return [ep, ap]

    # -- text helpers ----------------------------------------------------------------------------
    def describe(self, e: dict[str, Any]) -> str:
        who = "you" if e["payer"] == self.me else self.display(e["group_id"], e["payer"])
        mine = e["allocations"].get(self.me)
        bits = [f"{e['id'][:8]} {e['date']} {e['description']} {money(e['amount_cents'], e['currency'])}"]
        bits.append(f"[{e['category']}] paid by {who}")
        if e["type"] == "income":
            bits.append("(refund/income)")
        if mine is not None and e["type"] != "transfer":
            bits.append(f"your share {money(mine, e['currency'])}")
        if e["deleted_at"] is not None:
            bits.append("(deleted)")
        return " ".join(bits)

    def recent_text(self, group: str | None = None, limit: int = 10) -> str:
        g = self.group(group) if group else None
        rows = self.store.list_entries(g["id"] if g else None, limit)
        return "\n".join(self.describe(r) for r in rows) or "No expenses yet."

    # -- chat sentence ---------------------------------------------------------------------------
    def add_from_text(self, text: str, **kw: Any) -> dict[str, Any] | None:
        """Parse a sentence locally and add it; None when the parser does not understand it."""
        p = parse_expense(text, self.today())
        if p is None:
            return None
        day = p.day or self.today()
        g = self.route_group(kw.pop("group", None), day, kw.get("source", "chat"))
        payer = p.payer
        spec = self.spec_from_parsed(p, g["id"], payer or self.me)
        return self.add(
            p.description, p.amount_cents, group=g["id"], day=day, type=p.kind, payer=payer,
            currency=p.currency, split_spec=spec, **kw,
        )  # fmt: skip

    async def run(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            try:
                self.materialise()
                if time.monotonic() >= self._notices_after:
                    await self.deliver_notices()
            except Exception:  # noqa: BLE001
                log.exception("expenses: poll failed")
            try:
                await asyncio.wait_for(stop.wait(), self.poll_seconds)
            except TimeoutError:
                pass
