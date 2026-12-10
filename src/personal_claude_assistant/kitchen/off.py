"""Open Food Facts barcode lookup (public API, no key). Only name, brand, pack size and category are used."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any

import httpx

log = logging.getLogger(__name__)

URL = "https://world.openfoodfacts.org/api/v2/product/{code}.json"
FIELDS = "product_name,product_name_de,brands,quantity,categories_tags"
USER_AGENT = "personal-claude-assistant/1.0"
_CODE_RE = re.compile(r"^\d{6,14}$")
_QTY_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s*(kg|g|mg|l|ml|cl|dl)\b", re.IGNORECASE)

# Open Food Facts category tag fragments -> our coarse categories (first hit wins, so frozen comes first).
CATEGORY_HINTS: list[tuple[str, str]] = [
    ("frozen", "frozen"),
    ("ice-cream", "frozen"),
    ("dairies", "dairy"),
    ("dairy", "dairy"),
    ("milks", "dairy"),
    ("cheeses", "dairy"),
    ("yogurts", "dairy"),
    ("butters", "dairy"),
    ("eggs", "dairy"),
    ("meats", "meat"),
    ("poultry", "meat"),
    ("sausages", "meat"),
    ("fishes", "meat"),
    ("seafood", "meat"),
    ("fresh", "fresh"),
    ("salads", "fresh"),
]


class LookupFailed(Exception):
    """Network/HTTP problem talking to Open Food Facts (message is safe to show)."""


@dataclass
class OffProduct:
    barcode: str
    name: str
    brand: str | None
    quantity: str | None
    category: str | None
    pack_qty: float | None
    pack_unit: str | None


def valid_code(code: str) -> str:
    code = str(code).strip()
    if not _CODE_RE.match(code):
        raise ValueError("Barcode must be 6-14 digits.")
    return code


def category_from_tags(tags: list[str] | None) -> str | None:
    for tag in tags or []:
        t = str(tag).lower()
        for hint, cat in CATEGORY_HINTS:
            if hint in t:
                return cat
    return None


def parse_pack(quantity: str | None) -> tuple[float | None, str | None]:
    """ "500 g" -> (500, "g"); "1,5 l" -> (1.5, "l"); anything else -> (None, None)."""
    m = _QTY_RE.search(quantity or "")
    if not m:
        return None, None
    return float(m.group(1).replace(",", ".")), m.group(2).lower()


def parse_product(code: str, data: dict[str, Any]) -> OffProduct | None:
    if data.get("status") in (0, "0", "failure") or not isinstance(data.get("product"), dict):
        return None
    p = data["product"]
    name = str(p.get("product_name_de") or p.get("product_name") or "").strip()
    if not name:
        return None
    brand = str(p.get("brands") or "").split(",")[0].strip() or None
    quantity = str(p.get("quantity") or "").strip() or None
    pack_qty, pack_unit = parse_pack(quantity)
    tags = p.get("categories_tags") if isinstance(p.get("categories_tags"), list) else []
    return OffProduct(code, name[:120], brand, quantity, category_from_tags(tags), pack_qty, pack_unit)


class OpenFoodFacts:
    def __init__(self, transport: httpx.AsyncBaseTransport | None = None, timeout: float = 8.0) -> None:
        self.transport, self.timeout = transport, timeout

    async def lookup(self, code: str) -> OffProduct | None:
        """Product for the barcode, None when Open Food Facts does not know it."""
        code = valid_code(code)
        try:
            async with httpx.AsyncClient(
                timeout=self.timeout, transport=self.transport, headers={"User-Agent": USER_AGENT}
            ) as client:
                r = await client.get(URL.format(code=code), params={"fields": FIELDS})
        except httpx.HTTPError as e:
            log.warning("openfoodfacts lookup failed: %s", type(e).__name__)
            raise LookupFailed("Open Food Facts is not reachable right now.") from None
        if r.status_code == 404:
            return None
        if r.status_code != 200:
            raise LookupFailed(f"Open Food Facts answered HTTP {r.status_code}.")
        try:
            data = r.json()
        except ValueError:
            raise LookupFailed("Open Food Facts sent an unreadable answer.") from None
        return parse_product(code, data) if isinstance(data, dict) else None
