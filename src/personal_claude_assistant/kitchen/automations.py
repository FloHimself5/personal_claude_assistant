"""Kitchen automations on the autonomy framework (core/autonomy.py): all local, no model tokens.

- ``kitchen.shopping_add_low_stock`` (default "tell"): a stock item at/below its minimum goes on the list.
  Hook: `KitchenStore.on_low`. Undo removes the entry.
- ``kitchen.receipt_apply`` (default "tell"): a receipt's lines go into stock and tick off matching shopping
  entries. `propose_receipt()` is called by the receipt sources (Lidl sync). Undo takes the amounts back out
  of stock and puts the ticked entries back on the list.

When autonomy is running but its level for the kind is off (or paused), the old direct behavior stops too:
nothing is added or stocked. Only an instance without the autonomy feature (or ``autonomy.enabled: false``)
keeps the direct behavior."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from ..core.autonomy import ActionKind, register_kind
from ..core.autonomy_service import autonomy, autonomy_blocks
from .units import fmt_qty

log = logging.getLogger("assistant")

LOW_KIND = "kitchen.shopping_add_low_stock"
RECEIPT_KIND = "kitchen.receipt_apply"
_tasks: set[asyncio.Task[Any]] = set()
_inflight: set[int] = set()
"""Product ids with a proposal being made right now (two stock changes in a row propose once)."""


def register(kitchen: Any) -> None:
    """Register the kinds against this kitchen service and hook the low-stock trigger."""
    store = kitchen.store

    def add_low(p: dict[str, Any]) -> dict[str, Any]:
        if store.open_entry(p.get("product_id"), p["name"]) is not None:
            return {"undo": {"id": 0}}  # already on the list: nothing added, nothing to undo
        item = store.shopping_add(p["name"], p.get("qty"), p.get("unit"), added_by="auto")
        return {"undo": {"id": item.id}}

    def remove_low(p: dict[str, Any]) -> None:
        item = store.shop_item(int(p.get("id") or 0))
        if item is not None and not item.checked:
            store.shopping_remove(item.id)

    register_kind(
        ActionKind(
            LOW_KIND,
            reversible=True,
            max_level="silent",
            default_level="tell",
            title="Low stock goes on the shopping list",
        ),
        do=add_low,
        undo=remove_low,
    )

    async def apply_receipt(p: dict[str, Any]) -> dict[str, Any]:
        before_stock = store.stock_snapshot()
        before_open = {i.id for i in store.shopping()}
        for row in p.get("rows", []):
            try:
                await kitchen.receipt_add([row])
            except ValueError:  # unit clash (kg vs pieces): count it once instead of dropping it
                await kitchen.receipt_add([{"name": row["name"]}])
            except Exception:
                log.exception("kitchen: receipt line skipped")
        after = store.stock_snapshot()
        added = {str(i): round(q - before_stock.get(i, 0.0), 6) for i, q in after.items()}
        added = {i: q for i, q in added.items() if q > 0}
        ticked = sorted(before_open - {i.id for i in store.shopping()})
        return {"undo": {"added": added, "ticked": ticked}}

    def undo_receipt(p: dict[str, Any]) -> None:
        for sid, qty in (p.get("added") or {}).items():
            store.stock_take_back(int(sid), float(qty))
        store.shopping_uncheck(p.get("ticked") or [])

    register_kind(
        ActionKind(
            RECEIPT_KIND,
            reversible=True,
            max_level="silent",
            default_level="tell",
            title="Receipt fills stock and ticks off the list",
        ),
        do=apply_receipt,
        undo=undo_receipt,
    )

    store.on_low = _low_hook(store)


def _low_hook(store: Any) -> Any:
    def hook(p: Any, need: float, unit: str) -> bool:
        """True when autonomy took the refill over (acting, asking, or already queued)."""
        if autonomy_blocks(LOW_KIND):
            return True  # autonomy is off for this kind: no list entry either
        auto = autonomy()
        d = auto.policy.decide(LOW_KIND) if auto is not None else None
        if auto is None or d is None or not d.allowed:
            return False
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return False
        if p.id in _inflight or store.open_entry(p.id, p.name) is not None:
            return True  # on the list already
        if any(r["kind"] == LOW_KIND and r["payload"].get("product_id") == p.id for r in auto.log.pending()):
            return True  # the question is open already
        payload = {"product_id": p.id, "name": p.name, "qty": round(need, 3), "unit": unit}
        amount = fmt_qty(need, unit)
        title = (
            f"{p.name} is running low: add {amount} to the shopping list?"
            if d.level == "ask"
            else f"{p.name} is running low: added {amount} to the shopping list"
        )
        _inflight.add(p.id)
        t = loop.create_task(auto.propose(LOW_KIND, payload, title=title, source="kitchen"))
        _tasks.add(t)
        t.add_done_callback(lambda _t, pid=p.id: (_tasks.discard(_t), _inflight.discard(pid)))
        return True

    return hook


def receipt_stocker(kitchen: Any, source: str = "photo") -> Any:
    """`stock(rows)` for receipt photos (expenses/tools): the lines go through the A04 receipt action (stock +
    ticks off the list, undoable); when autonomy does not take them, they are stocked directly."""

    async def stock(rows: list[dict[str, Any]]) -> Any:
        if await propose_receipt(kitchen, rows, source):
            return None
        return await kitchen.receipt_add(rows)

    return stock


async def propose_receipt(kitchen: Any, rows: list[dict[str, Any]], source: str = "receipt") -> str:
    """Offer a receipt's stock lines to autonomy. Returns "done" / "pending" when autonomy took it over,
    "off" when autonomy is running but off for receipts (the caller must not stock either), "" when the caller
    should stock directly (no autonomy feature, nothing to do)."""
    if rows and autonomy_blocks(RECEIPT_KIND):
        return "off"
    auto = autonomy()
    if auto is None or not rows or not auto.policy.decide(RECEIPT_KIND).allowed:
        return ""
    store = kitchen.store
    ticks = 0
    for r in rows:
        p = store.find_product(r["name"])
        ticks += store.open_entry(p.id if p else None, p.name if p else r["name"]) is not None
    if store.storage_only:
        if not ticks:
            return "done"  # the stock is kept by hand and nothing was on the list: nothing to do or to say
        title = f"Receipt: {ticks} item(s) ticked off the list"
    else:
        title = f"Receipt: {len(rows)} item(s) added to stock" + (
            f", {ticks} ticked off the list" if ticks else ""
        )
    out = await auto.propose(RECEIPT_KIND, {"rows": rows}, title=title, source=source)
    return out.state if out.state in ("done", "pending") else ""
