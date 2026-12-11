"""Receipt name -> kitchen action, locally. Order: (a) the user's own map (`/lidl map`, `lidl.item_map`),
(b) an existing kitchen product by normalized name (exact, token set, difflib >= 0.85), (c) food/drink
category -> a new stock item, (d) non-food -> ignored (unless `lidl.stock_nonfood`), (e) otherwise review."""

from __future__ import annotations

import difflib
import logging
from dataclasses import dataclass
from typing import Any

from .normalize import Norm, normalize
from .parse import Item
from .store import LidlStore, name_key

log = logging.getLogger("assistant")
FUZZY = 0.85


@dataclass(frozen=True)
class Decision:
    kind: str  # "product" (existing/mapped) | "new" | "ignore" | "review"
    name: str = ""
    category: str | None = None


def _tokens(s: str) -> frozenset[str]:
    return frozenset(name_key(s).split())


def match_existing(name: str, products: list[Any]) -> str | None:
    """Existing kitchen product for a normalized name: exact, token set, then difflib ratio >= 0.85."""
    key = name_key(name)
    if not key:
        return None
    labels = [(name_key(label), p.name) for p in products for label in (p.name, *p.aliases)]
    for k, pname in labels:
        if k == key:
            return pname
    toks = _tokens(name)
    for k, pname in labels:
        if _tokens(k) == toks:
            return pname
    best, hit = 0.0, None
    for k, pname in labels:
        r = difflib.SequenceMatcher(None, key, k).ratio()
        if r > best:
            best, hit = r, pname
    return hit if best >= FUZZY else None


def decide(name: str, store: LidlStore, kitchen_store: Any, cfg: Any, norm: Norm | None = None) -> Decision:
    learned = store.mapped(name)
    if learned is not None:  # (a)
        return Decision("product" if learned else "ignore", learned)
    conf = {name_key(k): v for k, v in cfg.item_map.items()}
    if (hit := conf.get(name_key(name))) is not None:
        return Decision("product" if hit else "ignore", hit)
    n = norm or normalize(name)
    if kitchen_store is not None:  # (b)
        for cand in dict.fromkeys((name, n.name)):
            if cand and (p := kitchen_store.find_product(cand)) is not None:
                return Decision("product", p.name)
        if (pname := match_existing(n.name, kitchen_store.products())) is not None:
            return Decision("product", pname)
    if n.name and n.is_food:  # (c)
        return Decision("new", n.name, n.category)
    if n.is_nonfood:  # (d)
        if getattr(cfg, "stock_nonfood", False) and n.name:
            return Decision("new", n.name, n.category)
        return Decision("ignore", "", n.category)
    return Decision("review")  # (e)


async def put_in_stock(kitchen: Any, d: Decision, it: Item) -> None:
    """Add one receipt line per decision ("product" or "new"); weighed items keep their unit (kg)."""
    qty: Any = it.qty if it.unit else (int(it.qty) if float(it.qty).is_integer() else it.qty)
    row: dict[str, Any] = {"name": d.name, "qty": qty, "unit": it.unit}
    if d.kind == "new" and d.category:
        row["category"] = d.category
    try:
        await kitchen.purchases_add([row])
    except ValueError:  # unit clash (kg vs pieces): count it once instead of dropping it
        await kitchen.purchases_add([{"name": d.name}])


async def reprocess_review(store: LidlStore, kitchen: Any, cfg: Any = None) -> dict[str, int]:
    """Re-run matching over every current review row (callable without the bot). Rows that now resolve
    leave the review list. Returns counts {stocked, ignored, still_review}."""
    from ..config import LidlConfig

    cfg = cfg or LidlConfig()
    kstore = getattr(kitchen, "store", None)
    out = {"stocked": 0, "ignored": 0, "still_review": 0}
    for row in store.review():
        it = Item(row["name"], row["qty"] or 1, row["unit"])
        d = decide(it.name, store, kstore, cfg)
        if d.kind == "review":
            out["still_review"] += 1
            continue
        try:
            if d.kind != "ignore":
                if kitchen is None:
                    out["still_review"] += 1
                    continue
                await put_in_stock(kitchen, d, it)
        except Exception:
            log.exception("lidl: reprocess of one line failed; kept for review")
            out["still_review"] += 1
            continue
        store.review_delete(row["id"])
        out["ignored" if d.kind == "ignore" else "stocked"] += 1
    return out
