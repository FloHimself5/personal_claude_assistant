# ruff: noqa: E501
"""Medication refill (A28) on the autonomy framework (core/autonomy.py): local, no model tokens.

- ``care.refill`` (default "silent"): a tracked medication (pack size and units on hand known) whose supply runs
  out within `care.refill_days` (7) goes on the shopping list, and gets a todo "Get new prescription" when it
  needs a prescription (or when there is no kitchen to hold a shopping entry). Undo removes both.

The run-out day is estimated from the dose schedule (days and time of the reminder) and the units per dose:
`/meds pack <id> <pack size> [per dose] [rx]` starts tracking, `/meds refilled <id>` adds a pack. Level "off"
(or autonomy off) means no entries; the estimate stays visible in `/meds`."""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from ..core.autonomy import ActionKind, register_kind
from ..core.autonomy_service import autonomy
from .logic import Med, runout

log = logging.getLogger("assistant")

KIND = "care.refill"


def register(svc: Any) -> None:
    """Register the kind against this care service (its store, and the optional kitchen / todos)."""

    def do(p: dict[str, Any]) -> dict[str, Any]:
        med = svc.store.get(int(p["id"]))
        if med is None:
            return {"undo": {}}
        undo: dict[str, Any] = {}
        kitchen = svc.kitchen
        if kitchen is not None:
            name = f"{med.text} (refill)"
            if kitchen.store.open_entry(None, name) is None:
                undo["shop"] = kitchen.store.shopping_add(name, added_by="auto").id
        if svc.todos is not None and (med.needs_rx or kitchen is None):
            text = f"Get new prescription: {med.text}" if med.needs_rx else f"Get a new pack: {med.text}"
            t, dup = svc.todos.add_checked(text, due=p.get("run_out") or None, source="routine")
            undo["todo"] = 0 if dup else t.id  # one that was there before is not ours to take back
        svc.store.mark_refill(med.id, str(p.get("run_out") or ""))
        return {"undo": {**undo, "id": med.id}}

    def undo(p: dict[str, Any]) -> None:
        if p.get("shop") and svc.kitchen is not None:
            item = svc.kitchen.store.shop_item(int(p["shop"]))
            if item is not None and not item.checked:
                svc.kitchen.store.shopping_remove(item.id)
        if p.get("todo") and svc.todos is not None:
            svc.todos.delete(int(p["todo"]))
        # the mark stays: undone means "not for this run-out", not "again tomorrow"

    register_kind(
        ActionKind(
            KIND,
            reversible=True,
            max_level="silent",
            default_level="silent",
            title="Medication refill on the list",
            max_per_day=10,
        ),
        do=do,
        undo=undo,
    )


def due_refills(meds: list[Med], now: datetime, lead_days: int) -> list[tuple[Med, str, int]]:
    """(medication, run-out day, days left) of tracked meds running out within `lead_days`, not yet proposed."""
    out = []
    for m in meds:
        ro = runout(m, now) if m.enabled else None
        if ro is None or m.refill_for == ro.isoformat():
            continue
        left = (ro - now.date()).days
        if left <= lead_days:
            out.append((m, ro.isoformat(), left))
    return out


async def propose_refills(svc: Any, now: datetime) -> int:
    """One proposal per medication that runs out soon; returns how many were done."""
    auto = autonomy()
    if auto is None or not auto.policy.decide(KIND).allowed:
        return 0
    n = 0
    asked = {r["payload"].get("id") for r in auto.log.pending() if r["kind"] == KIND}
    for med, ro, left in due_refills(svc.store.meds(), now, svc.cfg.refill_days):
        if med.id in asked:
            continue
        when = "has run out" if left < 0 else "runs out today" if left == 0 else f"runs out in {left} day(s)"
        out = await auto.propose(
            KIND,
            {"id": med.id, "run_out": ro},
            title=f"{med.text} {when}: refill noted",
            source="care",
        )
        n += out.state == "done"
    return n
