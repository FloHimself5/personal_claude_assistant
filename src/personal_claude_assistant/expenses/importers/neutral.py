# ruff: noqa: E501
"""Neutral import format (E43): entries + allocations, integer cents, plus balance maths.

Convention inside this format: all cents are POSITIVE magnitudes; the direction comes from
`type` (expense | income | transfer). Source adapters (Tricount: signed strings, expense
negative) convert on the way in.

Balance semantics (positive = the group owes that member):
  expense / transfer: payer +amount, every allocated member -share
  income:             payer -amount (holds money that belongs to the group), members +share
"""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

TYPES = ("expense", "income", "transfer")
ZERO_DECIMAL = {"JPY", "KRW", "VND", "CLP", "ISK"}
THREE_DECIMAL = {"KWD", "BHD", "OMR", "JOD", "TND"}


def minor_digits(currency: str) -> int:
    c = currency.upper()
    return 0 if c in ZERO_DECIMAL else 3 if c in THREE_DECIMAL else 2


def to_cents(value: str | float | int | Decimal, currency: str = "EUR") -> int:
    """Signed decimal string in full units -> signed integer minor units (half-up)."""
    d = Decimal(str(value).strip() or "0")
    return int((d * (10 ** minor_digits(currency))).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def fmt_cents(cents: int, currency: str = "EUR") -> str:
    n = minor_digits(currency)
    return f"{Decimal(cents).scaleb(-n):.{n}f}"


@dataclass
class Allocation:
    member: str
    cents: int
    original_cents: int | None = None


@dataclass
class Entry:
    id: str
    date: str
    description: str
    category: str
    type: str  # expense | income | transfer
    payer: str
    cents: int
    currency: str
    allocations: list[Allocation] = field(default_factory=list)
    original_cents: int | None = None
    original_currency: str | None = None
    exchange_rate: str | None = None
    attachments: list[Path] = field(default_factory=list)


@dataclass
class Group:
    source: str  # "tricount" | "csv"
    source_id: str  # import_ref prefix, e.g. tricount registry id
    title: str
    currency: str
    members: dict[str, str]  # source key -> display name
    entries: list[Entry] = field(default_factory=list)
    app_balances: dict[str, int] | None = None  # source member key -> cents, if the source gave them
    skipped: list[str] = field(default_factory=list)

    def import_ref(self, e: Entry) -> str:
        return f"{self.source}:{self.source_id}:{e.id}"


def entry_deltas(e: Entry) -> dict[str, int]:
    sign = -1 if e.type == "income" else 1
    out: dict[str, int] = {e.payer: sign * e.cents}
    for a in e.allocations:
        out[a.member] = out.get(a.member, 0) - sign * a.cents
    return out


def balances(entries: list[Entry]) -> dict[str, int]:
    total: dict[str, int] = {}
    for e in entries:
        for k, v in entry_deltas(e).items():
            total[k] = total.get(k, 0) + v
    return total


def inconsistent_entries(entries: list[Entry]) -> list[str]:
    """Entries whose allocations do not add up to the amount (to the cent)."""
    bad = []
    for e in entries:
        s = sum(a.cents for a in e.allocations)
        if s != e.cents:
            bad.append(f"{e.date[:10]} {e.description!r}: amount {e.cents} vs shares {s} ({s - e.cents:+d})")
    return bad


ENTRY_COLS = [
    "id", "date", "description", "category", "type", "payer", "amount", "currency",
    "original_amount", "original_currency", "exchange_rate", "attachment",
]  # fmt: skip
ALLOC_COLS = ["entry_id", "member", "share", "currency", "original_share", "original_currency"]


def write_neutral(group: Group, directory: Path) -> None:
    """Write entries.csv + allocations.csv (amounts as decimal strings, magnitudes)."""
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / "entries.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(ENTRY_COLS)
        for e in group.entries:
            oc = e.original_currency
            w.writerow([
                e.id, e.date, e.description, e.category, e.type, e.payer,
                fmt_cents(e.cents, e.currency), e.currency,
                fmt_cents(e.original_cents, oc or e.currency) if e.original_cents is not None else "",
                oc or "", e.exchange_rate or "", ";".join(str(p) for p in e.attachments),
            ])  # fmt: skip
    with (directory / "allocations.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(ALLOC_COLS)
        for e in group.entries:
            for a in e.allocations:
                oc = e.original_currency or ""
                w.writerow([
                    e.id, a.member, fmt_cents(a.cents, e.currency), e.currency,
                    fmt_cents(a.original_cents, oc) if a.original_cents is not None and oc else "", oc,
                ])  # fmt: skip


def read_neutral(directory: Path, title: str | None = None) -> Group:
    """Read entries.csv + allocations.csv (the neutral format) back into a Group."""
    ents: dict[str, Entry] = {}
    with (directory / "entries.csv").open(newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            cur = r["currency"]
            oc = r.get("original_currency") or None
            ents[r["id"]] = Entry(
                id=r["id"], date=r["date"], description=r["description"], category=r.get("category") or "",
                type=r["type"], payer=r["payer"], cents=to_cents(r["amount"], cur), currency=cur,
                original_cents=to_cents(r["original_amount"], oc) if r.get("original_amount") and oc else None,
                original_currency=oc, exchange_rate=r.get("exchange_rate") or None,
                attachments=[Path(p) for p in (r.get("attachment") or "").split(";") if p],
            )  # fmt: skip
    with (directory / "allocations.csv").open(newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            e = ents[r["entry_id"]]
            oc = r.get("original_currency") or None
            e.allocations.append(Allocation(
                r["member"], to_cents(r["share"], r["currency"]),
                to_cents(r["original_share"], oc) if r.get("original_share") and oc else None,
            ))  # fmt: skip
    entries = list(ents.values())
    members = {e.payer: e.payer for e in entries} | {
        a.member: a.member for e in entries for a in e.allocations
    }
    cur = entries[0].currency if entries else "EUR"
    return Group("csv", directory.name, title or directory.name, cur, members, entries)
