"""Guided stock take: what is seen (photos / text) vs. what the kitchen thinks is there, for one location.

`analyze_*` build a proposal (nothing is written); `apply` sets exact quantities. Rules: quantities are *set*,
never added; stock that was not seen is only proposed as `not_seen` and removed only when a row says so.
Photos are processed in a temp folder and deleted at once (never stored in the library); logs hold counts."""

from __future__ import annotations

import json
import logging
import re
import tempfile
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from ..lidl.match import match_existing
from ..lidl.normalize import normalize as normalize_name
from ..media.documents import image_block
from .store import KitchenStore, Product, norm_location
from .units import norm_unit, parse_item

log = logging.getLogger(__name__)

Extractor = Callable[[str, list[dict[str, Any]]], Awaitable[str]]
LOCATIONS = ("fridge", "freezer", "pantry", "household")
MAX_IMAGES = 3
MAX_ROWS = 200
LOW_CONFIDENCE = 0.6

PROMPT = (
    "These photos show the inside of a {place}. List every distinct food or household item you can "
    "identify. Answer ONLY with a JSON list: "
    '[{{"name": "Milk", "qty": 2, "unit": "pcs", "confidence": 0.9}}]. qty is a number (count packs/'
    "pieces, 1 if unsure); unit is pcs, g, kg, ml or l; confidence is 0 to 1. Generic product names, "
    "no brands, no commentary."
)
PROMPT_TEXT = (
    "Extract the items from this note about a {place}'s contents. Answer ONLY with a JSON list: "
    '[{{"name": "Milk", "qty": 2, "unit": "pcs", "confidence": 0.9}}].\n\n<note>\n{text}\n</note>'
)


def location_of(value: str | None) -> str:
    """Request location -> the kitchen's stored location (pantry -> storage)."""
    v = (value or "").strip().lower()
    if v not in LOCATIONS:
        raise ValueError(f"location must be one of {', '.join(LOCATIONS)}")
    return norm_location(v) or v


def _num(v: Any) -> float | None:
    try:
        q = float(str(v).replace(",", "."))
    except ValueError:
        return None
    return q if 0 <= q < 100_000 else None


def parse_text(text: str) -> list[dict[str, Any]] | None:
    """ "milk, 2 yoghurts, butter" -> rows; None when it does not look like a plain item list."""
    parts = [p.strip() for p in re.split(r"[,;\n]+|\s+(?:and|und|&)\s+", text, flags=re.IGNORECASE)]
    rows: list[dict[str, Any]] = []
    for part in parts:
        if not part:
            continue
        name, qty, unit = parse_item(part)
        if not name or len(name.split()) > 4 or len(name) > 60:
            return None
        rows.append({"name": name, "qty": 1.0 if qty is None else qty, "unit": unit or "", "confidence": 1.0})
    return rows or None


def parse_model(answer: str) -> list[dict[str, Any]]:
    start, end = answer.find("["), answer.rfind("]")
    if start < 0 or end <= start:
        raise ValueError("the model did not return a list")
    data = json.loads(answer[start : end + 1], strict=False)
    if not isinstance(data, list):
        raise ValueError("the model did not return a list")
    rows: list[dict[str, Any]] = []
    for it in data[:MAX_ROWS]:
        if not isinstance(it, dict) or not str(it.get("name") or "").strip():
            continue
        q = _num(it.get("qty"))
        c = _num(it.get("confidence"))
        rows.append(
            {
                "name": str(it["name"]).strip()[:120],
                "qty": 1.0 if q is None or q == 0 else q,
                "unit": str(it.get("unit") or ""),
                "confidence": 0.7 if c is None else min(1.0, c),
            }
        )
    return rows


def _fmt(row: dict[str, Any]) -> str:
    q = row["qty"]
    return f"{q:g} {row['unit']}".strip()


def _place_label(loc: str) -> str:
    return "pantry" if loc == "storage" else loc


def _add_place(places: list[dict[str, Any]], loc: str, qty: float, unit: str) -> None:
    for p in places:
        if p["location"] == loc and p["unit"] == unit:
            p["qty"] += qty
            return
    places.append({"location": loc, "qty": qty, "unit": unit})


class StockTake:
    def __init__(
        self, store: KitchenStore, extract: Extractor | None = None, tmp_dir: Path | None = None
    ) -> None:
        self.store, self.extract, self.tmp_dir = store, extract, tmp_dir

    def place(self, value: str | None) -> str:
        """``location_of``, refusing places this kitchen does not keep (``storage_only``)."""
        loc = location_of(value)
        self.store._place(loc)
        return loc

    # ---- analyze ---------------------------------------------------------------------------------

    async def analyze_images(self, location: str, images: list[bytes]) -> list[dict[str, Any]]:
        loc = self.place(location)
        if not 1 <= len(images) <= MAX_IMAGES:
            raise ValueError(f"send 1 to {MAX_IMAGES} photos")
        if self.extract is None:
            raise ValueError("photo analysis needs the model, which is not available here")
        blocks: list[dict[str, Any]] = []
        with tempfile.TemporaryDirectory(dir=self.tmp_dir) as tmp:  # deleted on exit, success or not
            for i, data in enumerate(images):
                path = Path(tmp) / f"{i}.img"
                path.write_bytes(data)
                try:
                    blocks.append(image_block(path))
                except Exception:
                    raise ValueError("could not read one of the photos") from None
                path.unlink(missing_ok=True)
        answer = await self.extract(PROMPT.format(place=location), blocks)
        seen = parse_model(answer)
        log.info("stocktake: %d photos, %d items seen (%s)", len(images), len(seen), loc)
        return self.propose(loc, seen)

    async def analyze_text(self, location: str, text: str) -> list[dict[str, Any]]:
        loc = self.place(location)
        text = (text or "").strip()
        if not text or len(text) > 4000:
            raise ValueError("text must be 1 to 4000 characters")
        seen = parse_text(text)
        used_model = False
        if seen is None:
            if self.extract is None:
                raise ValueError("could not read that as a list of items (separate them with commas)")
            used_model = True
            seen = parse_model(await self.extract(PROMPT_TEXT.format(place=location, text=text), []))
        log.info("stocktake: text, %d items seen (%s, model=%s)", len(seen), loc, used_model)
        return self.propose(loc, seen)

    # ---- matching --------------------------------------------------------------------------------

    def _match(self, name: str, products: list[Product]) -> tuple[Product | None, str, str | None]:
        n = normalize_name(name)
        clean = n.name or name
        for cand in dict.fromkeys((name, clean)):
            if (p := self.store.find_product(cand)) is not None:
                return p, p.name, p.category
        if (pname := match_existing(clean, products)) is not None:
            p = self.store.find_product(pname)
            if p is not None:
                return p, p.name, p.category
        return None, clean, n.category

    def propose(self, location: str, seen: list[dict[str, Any]]) -> list[dict[str, Any]]:
        products = self.store.products()
        at_loc: dict[int, list[Any]] = {}
        for s in self.store.stock(location=location):
            at_loc.setdefault(s.product_id, []).append(s)
        elsewhere: dict[int, list[dict[str, Any]]] = {}
        for s in self.store.stock():
            if s.location != location:
                _add_place(elsewhere.setdefault(s.product_id, []), s.location, s.qty, s.unit)
        merged: dict[Any, dict[str, Any]] = {}
        for it in seen:
            p, name, category = self._match(it["name"], products)
            if p is not None and p.always:  # always there: nothing to count
                continue
            key: Any = p.id if p else name.casefold()
            unit = norm_unit(it["unit"]) if it["unit"] else ""
            row = merged.get(key)
            if row is not None:  # the same thing seen twice (two photos): one row, quantities summed
                row["seen_qty"] += it["qty"]
                row["confidence"] = max(row["confidence"], it["confidence"])
                continue
            have = at_loc.get(p.id, []) if p else []
            other = elsewhere.get(p.id, []) if p else []
            in_unit = have[0].unit if have else ""
            merged[key] = {
                "product_id": p.id if p else None,
                "name": name,
                "category": category,
                "in_stock_qty": sum(s.qty for s in have if s.unit == in_unit),
                "seen_qty": it["qty"],
                "unit": unit or in_unit or (p.default_unit if p else "pcs"),
                "action": "update" if have else ("move" if other else "new"),
                "confidence": it["confidence"],
            }
            if other:  # same item stocked in another place: a move (nothing here) or a hint (also here)
                merged[key]["from" if not have else "elsewhere"] = other
        rows = list(merged.values())
        seen_ids = {r["product_id"] for r in rows if r["product_id"] is not None}
        for pid, items in at_loc.items():
            if pid in seen_ids:
                continue
            first = items[0]
            rows.append(
                {
                    "product_id": pid,
                    "name": first.name,
                    "category": next((p.category for p in products if p.id == pid), None),
                    "in_stock_qty": sum(s.qty for s in items if s.unit == first.unit),
                    "seen_qty": 0,
                    "unit": first.unit,
                    "action": "not_seen",
                    "confidence": 1.0,
                }
            )
        return rows

    def proposal_text(self, location: str, rows: list[dict[str, Any]]) -> str:
        seen = [r for r in rows if r["action"] != "not_seen"]
        gone = [r for r in rows if r["action"] == "not_seen"]
        lines = [f"Stock take ({location}):"]
        for r in seen:
            if r["action"] == "move":
                was = f" (move from {', '.join(_place_label(f['location']) for f in r.get('from', []))})"
            elif r["action"] == "update":
                was = f" (was {r['in_stock_qty']:g})"
                if r.get("elsewhere"):
                    was += f" (also in {', '.join(_place_label(f['location']) for f in r['elsewhere'])})"
            else:
                was = " (new)"
            lines.append(f"• {r['name']}: {_fmt({'qty': r['seen_qty'], 'unit': r['unit']})}{was}")
        if gone:
            lines.append("Not seen (kept unless you say remove): " + ", ".join(r["name"] for r in gone))
        return "\n".join(lines)

    # ---- apply -----------------------------------------------------------------------------------

    def apply(self, location: str, rows: Any) -> dict[str, Any]:
        loc = self.place(location)
        if not isinstance(rows, list) or len(rows) > MAX_ROWS or not all(isinstance(r, dict) for r in rows):
            raise ValueError("rows must be a list of objects")
        out = {"updated": 0, "created": 0, "removed": 0, "moved": 0, "skipped": 0}
        for r in rows:
            p = self.store.product(int(r["product_id"])) if r.get("product_id") is not None else None
            if r.get("product_id") is not None and p is None:
                out["skipped"] += 1
                continue
            name = p.name if p else " ".join(str(r.get("name") or "").split())
            if not name:
                out["skipped"] += 1
                continue
            if r.get("remove"):
                try:
                    self.store.stock_remove(name, None, None, loc)
                    out["removed"] += 1
                except LookupError:
                    out["skipped"] += 1
                continue
            qty = _num(r.get("qty"))
            if qty is None:
                out["skipped"] += 1
                continue
            unit = str(r.get("unit") or "") or None
            if p is None:
                if qty <= 0:
                    out["skipped"] += 1
                    continue
                found = self.store.find_product(name)
                p = self.store.ensure_product(name, unit, str(r.get("category") or "") or None)
                out["updated" if found else "created"] += 1
            else:
                out["updated"] += 1
            if p.always:
                continue
            old = [s.location for s in self.store.stock_of(p.id) if s.location != loc]
            moves = bool(old) and _wants_move(r, has_here=bool(self.store.stock_of(p.id, loc)))
            self.store.stock_set(p.name, qty, unit or p.default_unit, loc)
            if moves:
                for place in _from_places(r, old):
                    try:
                        self.store.stock_remove(p.name, None, None, place)
                        out["moved"] += 1
                    except LookupError:
                        pass
        log.info("stocktake apply (%s): %s", loc, out)
        return out


def _wants_move(r: dict[str, Any], has_here: bool) -> bool:
    """`move` wins; else a row that names `from_location` moves, and so does one with nothing here yet
    (one physical item). A row that already has stock here only moves when asked."""
    if "move" in r:
        return bool(r["move"])
    return bool(r.get("from_location")) or not has_here


def _from_places(r: dict[str, Any], old: list[str]) -> list[str]:
    want = r.get("from_location")
    if not want:
        return list(dict.fromkeys(old))
    names = want if isinstance(want, list) else [want]
    keep = {norm_location(str(n)) for n in names}
    return [o for o in dict.fromkeys(old) if o in keep]


def duplicates(store: KitchenStore) -> list[dict[str, Any]]:
    """Products in stock at more than one location (left by earlier stock takes)."""
    by: dict[int, dict[str, Any]] = {}
    for s in store.stock():
        row = by.setdefault(s.product_id, {"product_id": s.product_id, "name": s.name, "places": []})
        _add_place(row["places"], s.location, s.qty, s.unit)
    return [r for r in by.values() if len({p["location"] for p in r["places"]}) > 1]


def tidy_duplicate(store: KitchenStore, product_id: int, keep: str) -> int:
    """keep = a location (clear the other places) or "both" (nothing to do). Returns places cleared."""
    p = store.product(int(product_id))
    if p is None:
        raise LookupError("no such product")
    if keep == "both":
        return 0
    k = norm_location(keep)
    places = {s.location for s in store.stock_of(p.id)}
    if k not in places:
        raise ValueError(f"{p.name} is not stocked in {keep}")
    for place in places - {k}:
        store.stock_remove(p.name, None, None, place)
    return len(places) - 1


def for_service(svc: Any) -> StockTake:
    """A StockTake on the kitchen service; the model path is the recipe importer's (attached at wiring)."""
    imp = getattr(svc, "importer", None)
    return StockTake(svc.store, getattr(imp, "extract", None))
