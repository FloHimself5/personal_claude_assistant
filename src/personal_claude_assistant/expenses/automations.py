"""Expense automations on the autonomy framework (core/autonomy.py): local, no model tokens, never pays.

- ``expenses.receipt_expense`` (A06, default "silent"): a grocery receipt (Lidl sync or a receipt photo)
  becomes a shared expense, split by the group's usual rule. Undo = the expense is deleted (the ledger keeps
  its history). Nothing is paid: it only records what was already bought.
- ``expenses.price_change`` (A08, default "tell"): a recurring expense whose amount differs from its last 3
  occurrences (which all matched) gives one line "X went from 9.99 to 12.99". Undo = dismiss.

While the policy does not allow an action (autonomy off, kind off) callers keep their direct behavior."""

from __future__ import annotations

import asyncio
import logging
from datetime import date
from typing import Any

from ..core.autonomy import ActionKind, register_kind
from ..core.autonomy_service import autonomy
from .analysis import Filters, _cadence, _fetch, normalize_description

log = logging.getLogger("assistant")

RECEIPT_KIND = "expenses.receipt_expense"
PRICE_KIND = "expenses.price_change"
HISTORY = 3
CADENCES = ("monthly", "quarterly", "yearly")
_tasks: set[asyncio.Task[Any]] = set()


def _amount(cents: int) -> str:
    return f"{cents // 100}.{cents % 100:02d}"


def register(svc: Any, inbox_dir: Any = None) -> None:
    """Register the kinds against this expense service and hook the price-change trigger."""

    inbox = [inbox_dir]

    def add_expense(p: dict[str, Any]) -> dict[str, Any]:
        e = svc.add(
            p["shop"], int(p["cents"]), day=p.get("day"), category=p.get("category") or "other",
            currency=p.get("currency") or svc.currency, source=p.get("source") or "receipt",
            uuid_=p.get("uuid") or None, import_ref=p.get("import_ref") or "",
        )  # fmt: skip
        if p.get("photo") and not e.get("duplicate"):
            from .receipts import attach_photo

            attach_photo(svc.store, e["id"], str(p["photo"]), inbox[0])
        return {"undo": {} if e.get("duplicate") else {"id": e["id"]}}  # a double: nothing to take back

    def remove_expense(p: dict[str, Any]) -> None:
        if p.get("id"):
            svc.delete(str(p["id"]))

    register_kind(
        ActionKind(
            RECEIPT_KIND,
            reversible=True,
            max_level="silent",
            default_level="silent",
            title="A receipt becomes a shared expense",
        ),
        do=add_expense,
        undo=remove_expense,
    )
    register_kind(
        ActionKind(
            PRICE_KIND,
            reversible=True,
            max_level="tell",
            default_level="tell",
            title="A subscription got more expensive",
        ),
        do=lambda p: None,  # the line is the action
        undo=lambda p: None,  # undo = dismiss
    )
    svc.on_added = _price_hook


async def propose_receipt_expense(
    shop: str,
    cents: int,
    *,
    day: str | None = None,
    category: str = "groceries",
    currency: str = "",
    source: str = "receipt",
    uuid: str = "",
    import_ref: str = "",
    photo: str = "",
) -> str:
    """Offer a receipt total to autonomy. Returns "done" / "pending" when autonomy took it over, "" when the
    caller should keep its own flow (no autonomy, level off, failed)."""
    auto = autonomy()
    if auto is None or cents <= 0:
        return ""
    d = auto.policy.decide(RECEIPT_KIND)
    if not d.allowed:
        return ""
    title = f"Receipt {shop} {_amount(cents)}: " + (
        "add as a shared expense?" if d.level == "ask" else "saved as an expense"
    )
    payload = {
        "shop": shop, "cents": cents, "day": day, "category": category, "currency": currency,
        "source": source, "uuid": uuid, "import_ref": import_ref, "photo": photo,
    }  # fmt: skip
    out = await auto.propose(RECEIPT_KIND, payload, title=title, source=source)
    return out.state if out.state in ("done", "pending") else ""


# ---- A08 ---------------------------------------------------------------------------------------------


def price_change(svc: Any, e: dict[str, Any]) -> tuple[int, int] | None:
    """(old, new) cents when this entry's amount differs from the last 3 occurrences of the same thing, which
    were equal to each other (a stable price) and about a month, quarter or year apart; else None."""
    if e.get("type") != "expense" or e.get("amount_cents", 0) <= 0:
        return None
    key = normalize_description(e["description"])
    if not key:
        return None
    rows = [
        r for r in _fetch(svc.store, Filters(group=e["group_id"], currency=e["currency"], type="expense"))
        if normalize_description(r["description"]) == key and r["date"] < e["date"]
    ]  # fmt: skip
    rows.sort(key=lambda r: r["date"])
    prev = rows[-HISTORY:]
    if len(prev) < HISTORY or len({int(r["value"]) for r in prev}) != 1:
        return None
    days = [date.fromisoformat(r["date"]) for r in prev] + [date.fromisoformat(e["date"])]
    if _cadence(days) not in CADENCES:
        return None
    old = int(prev[-1]["value"])
    return (old, int(e["amount_cents"])) if old != int(e["amount_cents"]) else None


def _price_hook(svc: Any, e: dict[str, Any]) -> None:
    auto = autonomy()
    if auto is None or not auto.policy.decide(PRICE_KIND).allowed:
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    change = price_change(svc, e)
    if change is None:
        return
    old, new = change
    name = " ".join(e["description"].split())
    title = f"{name} went from {_amount(old)} to {_amount(new)}"
    t = loop.create_task(
        auto.propose(PRICE_KIND, {"entry": e["id"], "old": old, "new": new}, title=title, source="expenses")
    )
    _tasks.add(t)
    t.add_done_callback(_tasks.discard)
