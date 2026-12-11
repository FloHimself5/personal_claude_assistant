"""Lidl Plus ticket JSON -> `Receipt`. Two shapes are known: `itemsLine` (structured lines) and newer
tickets that carry only `htmlPrintedReceipt` (lines as `span.article` data attributes). Anything else is
a `LidlSchemaError`, which stops the sync instead of importing garbage."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation
from html.parser import HTMLParser
from typing import Any


class LidlError(Exception):
    """Base: the sync stops for this night; `str(e)` is a short, secret-free reason."""


class LidlAuthError(LidlError):
    """Not logged in, or the refresh token was rejected."""


class LidlApiError(LidlError):
    """Non-2xx answer from the API (version header rejected, outage, ...)."""


class LidlSchemaError(LidlError):
    """The JSON no longer has the shape this parser knows."""


@dataclass
class Item:
    name: str
    qty: float = 1.0
    unit: str | None = None  # "kg" for weighed goods, None = pieces
    price_cents: int = 0


@dataclass
class Receipt:
    id: str
    date: str  # ISO date (YYYY-MM-DD)
    store: str
    total_cents: int
    items: list[Item] = field(default_factory=list)

    def items_json(self) -> list[dict[str, Any]]:
        return [asdict(i) for i in self.items]


def cents(value: Any) -> int:
    """1.29 / "1,29" / "1.29" / "-0,50" -> cents. Raises LidlSchemaError on anything else."""
    if isinstance(value, bool) or value is None:
        raise LidlSchemaError("amount missing")
    text = str(value).strip().replace("−", "-")
    if "," in text:
        text = text.replace(".", "").replace(",", ".")  # 1.234,56 -> 1234.56
    try:
        return int((Decimal(text) * 100).quantize(Decimal(1)))
    except InvalidOperation:
        raise LidlSchemaError("amount not a number") from None


def _num(value: Any, default: float = 1.0) -> float:
    if value in (None, ""):
        return default
    try:
        return float(str(value).replace(",", "."))
    except ValueError:
        raise LidlSchemaError("quantity not a number") from None


def parse_list(data: Any) -> tuple[list[tuple[str, str]], bool]:
    """A tickets page -> ([(id, iso date)], more pages?)."""
    if not isinstance(data, dict) or not isinstance(data.get("tickets"), list):
        raise LidlSchemaError("ticket list without 'tickets'")
    out: list[tuple[str, str]] = []
    for t in data["tickets"]:
        if not isinstance(t, dict) or not t.get("id") or not t.get("date"):
            raise LidlSchemaError("ticket without id/date")
        out.append((str(t["id"]), _date(t["date"])))
    page, size, total = (data.get(k) for k in ("page", "size", "totalCount"))
    more = bool(out) and isinstance(size, int) and isinstance(total, int) and (page or 1) * size < total
    return out, more


def _date(value: Any) -> str:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).date().isoformat()
    except ValueError:
        raise LidlSchemaError("ticket date not ISO") from None


def _store(t: dict[str, Any]) -> str:
    s = t.get("store")
    if isinstance(s, dict):
        name = s.get("name") or ""
        place = s.get("locality") or s.get("city") or ""
        return " ".join(f"{name} {place}".split())[:80] or "Lidl"
    return " ".join(str(s or t.get("storeCode") or "Lidl").split())[:80]


def _lines(t: dict[str, Any]) -> list[Item]:
    lines = t.get("itemsLine")
    if isinstance(lines, list):
        items = []
        for ln in lines:
            if not isinstance(ln, dict) or not ln.get("description"):
                raise LidlSchemaError("item line without description")
            weighed = bool(ln.get("isWeight"))
            amount = ln.get("originalAmount", ln.get("amount"))
            items.append(
                Item(
                    " ".join(str(ln["description"]).split()),
                    _num(ln.get("quantity")),
                    "kg" if weighed else None,
                    cents(amount) if amount is not None else 0,
                )
            )
        return items
    html = t.get("htmlPrintedReceipt")
    if isinstance(html, str) and html:
        return _html_items(html)
    raise LidlSchemaError("ticket without itemsLine or htmlPrintedReceipt")


_WEIGHT_LINE = re.compile(r"[\d.,]+\s*kg\s*[x@*]", re.I)


class _Articles(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.items: list[Item] = []
        self._span: dict[str, str | None] | None = None
        self._lines: set[str] = set()  # one printed line = several article spans (name, gaps, price, tax)
        self._last: tuple[str | None, str | None] | None = None  # (art id, quantity) of the last article

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "span":
            a = dict(attrs)
            self._span = a if "article" in (a.get("class") or "").split() else None

    def handle_endtag(self, tag: str) -> None:
        if tag == "span":
            self._span = None

    def handle_data(self, data: str) -> None:
        a, text = self._span, data.strip()
        if a is None or not text or not a.get("data-art-description"):
            return
        self._span = None
        line = a.get("id") or ""
        if line and line in self._lines:  # later span of a line already counted
            return
        if line:
            self._lines.add(line)
        if _WEIGHT_LINE.match(text):  # the "0,692 kg x 1,19 EUR/kg" repeat of a weighed article
            return
        qty_raw = a.get("data-art-quantity")
        key = (a.get("data-art-id"), qty_raw)
        weighed_qty = qty_raw is not None and not float(_num(qty_raw)).is_integer()
        if weighed_qty and self._last == key:  # the weight line printed under a weighed article
            return
        self._last = key
        qty = _num(qty_raw)
        weighed = qty_raw is not None and not float(qty).is_integer()
        price = cents(a.get("data-unit-price") or "0") * qty
        name = " ".join(str(a["data-art-description"]).split())
        self.items.append(Item(name, qty, "kg" if weighed else None, round(price)))


def _html_items(html: str) -> list[Item]:
    p = _Articles()
    p.feed(html)
    if not p.items:
        raise LidlSchemaError("printed receipt without articles")
    return p.items


def parse_ticket(data: Any) -> Receipt:
    """One ticket detail -> Receipt (`{"ticket": {...}}` or the ticket itself)."""
    if not isinstance(data, dict):
        raise LidlSchemaError("ticket is not an object")
    t = data["ticket"] if isinstance(data.get("ticket"), dict) else data
    if not t.get("id") or not t.get("date"):
        raise LidlSchemaError("ticket without id/date")
    items = _lines(t)
    total = cents(t["totalAmount"]) if t.get("totalAmount") not in (None, "", 0, "0") else 0
    if total <= 0:
        total = sum(i.price_cents for i in items)
    return Receipt(str(t["id"]), _date(t["date"]), _store(t), total, items)
