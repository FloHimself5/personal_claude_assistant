# ruff: noqa: E501
"""Generic CSV adapter with loose header guessing (E42/E44-lite).

Covers the official bunq/Tricount export (column layout unpublished, so headers are matched
by synonym, EN/DE/NL), old Tricount CSVs and Splitwise exports. Columns it cannot place as
date/title/amount/currency/payer/category/type are treated as one column per person:

* Splitwise style (person columns + a cost column): the person value is that person's net
  for the entry (positive = paid more than their share), so share = paid - net.
* Without person columns: split equally among everyone who ever paid ("paid by" column).
"""

from __future__ import annotations

import csv
import re
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from .neutral import Allocation, Entry, Group, to_cents

SYNONYMS = {
    "date": ["date", "datum", "created", "time", "day"],
    "title": ["title", "description", "name", "titel", "beschreibung", "omschrijving", "details", "subject"],
    "amount": ["amount", "cost", "total", "betrag", "bedrag", "sum", "price", "amount (group currency)"],
    "currency": ["currency", "währung", "waehrung", "valuta", "curr"],
    "payer": ["paid by", "payer", "paid_by", "who paid", "bezahlt von", "gezahlt von", "betaald door", "owner"],
    "category": ["category", "kategorie", "categorie"],
    "type": ["type", "typ", "kind", "transaction type"],
}  # fmt: skip
DATE_FORMATS = ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d", "%d.%m.%Y", "%d/%m/%Y", "%m/%d/%Y")


def guess_columns(headers: list[str]) -> dict[str, str]:
    """role -> actual header. First exact synonym match wins, then substring match."""
    norm = {h: h.strip().lower() for h in headers}
    found: dict[str, str] = {}
    for exact in (True, False):
        for role, syns in SYNONYMS.items():
            if role in found:
                continue
            for h, n in norm.items():
                if h in found.values():
                    continue
                if (n in syns) if exact else any(s in n for s in syns if len(s) > 3):
                    found[role] = h
                    break
    return found


def parse_amount(text: str) -> Decimal:
    """'1.234,56' / '1,234.56' / '-12.5' / '12,50 €' -> Decimal."""
    t = re.sub(r"[^\d,.\-+]", "", text or "")
    if not t:
        return Decimal(0)
    if "," in t and "." in t:
        t = t.replace(".", "").replace(",", ".") if t.rfind(",") > t.rfind(".") else t.replace(",", "")
    elif "," in t:
        head, _, tail = t.rpartition(",")
        t = t.replace(",", "") if len(tail) == 3 and t.count(",") > 1 else f"{head.replace(',', '')}.{tail}"
    try:
        return Decimal(t)
    except InvalidOperation:
        return Decimal(0)


def parse_date(text: str) -> str:
    t = text.strip()
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(t[:19] if "%H" in fmt else t[:10], fmt).strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
    return t


def _kind(row_type: str, category: str, signed: Decimal) -> str:
    t = f"{row_type} {category}".lower()
    if any(w in t for w in ("payment", "settle", "balance", "reimburs", "transfer", "ausgleich")):
        return "transfer"
    if "income" in t or "einnahme" in t:
        return "income"
    return "expense"


def load_csv(path: Path, default_currency: str = "EUR") -> Group:
    raw = path.read_text(encoding="utf-8-sig")
    try:
        dialect = csv.Sniffer().sniff(raw[:4096], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    rows = list(csv.DictReader(raw.splitlines(), dialect=dialect))
    if not rows:
        raise ValueError(f"{path.name}: empty CSV")
    headers = list(rows[0].keys())
    cols = guess_columns(headers)
    for need in ("date", "title", "amount"):
        if need not in cols:
            raise ValueError(f"{path.name}: could not find a {need!r} column in {headers}")
    used = set(cols.values())
    persons = [h for h in headers if h not in used and h.strip()]
    group = Group("csv", re.sub(r"\W+", "-", path.stem).lower(), path.stem, default_currency, {})
    payers: set[str] = set()
    pending: list[tuple[Entry, list[str]]] = []
    for i, r in enumerate(rows):
        title = (r.get(cols["title"]) or "").strip()
        if not title or title.lower().startswith("total balance"):
            continue
        signed = parse_amount(r.get(cols["amount"], ""))
        cur = (r.get(cols.get("currency", ""), "") or default_currency).strip().upper() or default_currency
        group.currency = cur if i == 0 else group.currency
        cents = abs(to_cents(signed, cur))
        cat = (r.get(cols.get("category", ""), "") or "").strip()
        etype = _kind(r.get(cols.get("type", ""), "") or "", cat, signed)
        payer = (r.get(cols.get("payer", ""), "") or "").strip()
        entry = Entry(
            id=f"{i + 1}", date=parse_date(r.get(cols["date"], "")), description=title,
            category=cat.lower() or "other", type=etype, payer=payer, cents=cents, currency=cur,
        )  # fmt: skip
        if persons:
            nets = {p: to_cents(parse_amount(r.get(p, "")), cur) for p in persons}
            if not payer:  # Splitwise: the payer is the one with the largest positive net
                payer = max(nets, key=lambda k: nets[k])
                entry.payer = payer
            for p, net in nets.items():
                share = (cents if p == payer else 0) - net
                if share:
                    entry.allocations.append(Allocation(p, share))
            group.members.update({p: p for p in persons})
        else:
            pending.append((entry, []))
        payers.add(entry.payer)
        group.entries.append(entry)
    if not persons:
        people = sorted(p for p in payers if p)
        group.members.update({p: p for p in people})
        for entry, _ in pending:
            n = len(people) or 1
            base, rest = divmod(entry.cents, n)
            entry.allocations = [Allocation(p, base + (1 if k < rest else 0)) for k, p in enumerate(people)]
    group.entries.sort(key=lambda e: e.date)
    return group
