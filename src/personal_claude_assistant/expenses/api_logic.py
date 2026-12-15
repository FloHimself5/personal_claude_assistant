# ruff: noqa: E501
"""Payloads for `/api/v1/money/*` (pure functions over the service; the routes only map errors)."""

from __future__ import annotations

from typing import Any

from . import analysis, insights, receipts
from .service import ExpenseService, parse_cents
from .split import SplitError


def entry_json(svc: ExpenseService, e: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": e["id"], "group": e["group_id"], "date": e["date"], "description": e["description"],
        "category": e["category"], "type": e["type"], "payer": e["payer"],
        "payer_name": svc.display(e["group_id"], e["payer"]), "amount_cents": e["amount_cents"],
        "currency": e["currency"], "created_by": e["created_by"], "source": e["source"],
        "allocations": e["allocations"], "my_share_cents": e["allocations"].get(svc.me),
        "deleted": e["deleted_at"] is not None,
        "receipts": receipts.list_receipts(svc.store, e) if e.get("attachment") else [],
        "receipts_missing": _missing(svc, e),
    }  # fmt: skip


def _missing(svc: ExpenseService, e: dict[str, Any]) -> int:
    """Attachments the entry lists but the shared folder does not hold (so the app can say so)."""
    if not e.get("attachment"):
        return 0
    return max(0, len(receipts.names_of(e)) - len(receipts.list_receipts(svc.store, e)))


def since_settle(svc: ExpenseService, gid: str) -> dict[str, Any]:
    """`{date, count}`: date of the latest settle-up (transfer) of the group (None if never) and how many
    expenses were booked since."""
    count = 0
    for e in svc.store.list_entries(gid, 500):  # newest first
        if e["type"] == "transfer":
            return {"date": e["date"], "count": count}
        count += 1
    return {"date": None, "count": count}


def summary_payload(svc: ExpenseService, group: str | None) -> dict[str, Any]:
    g = svc.group(group)
    out = []
    for cur, bal in svc.balances(g["id"]).items():
        plan = svc.settle_plan(g["id"]).get(cur, [])
        out.append(
            {
                "currency": cur,
                "you_cents": bal.get(svc.me, 0),
                "members": [{"key": k, "name": svc.display(g["id"], k), "cents": c} for k, c in bal.items()],
                "transfers": [
                    {"from": t.payer, "to": t.receiver, "cents": t.cents}
                    for t in plan
                    if svc.me in (t.payer, t.receiver)
                ],
            }
        )
    return {
        "group": {"id": g["id"], "name": g["name"], "kind": g["kind"], "currency": g["default_currency"]},
        "me": svc.me,
        "since_settle": since_settle(svc, g["id"]),
        "balances": out,
        "groups": [{"id": x["id"], "name": x["name"], "kind": x["kind"]} for x in svc.store.groups()],
        "recent": [entry_json(svc, e) for e in svc.store.list_entries(g["id"], 10)],
    }


def entries_payload(svc: ExpenseService, group: str | None, limit: int, before: str) -> dict[str, Any]:
    g = svc.group(group)
    rows = svc.store.list_entries(g["id"], max(1, min(limit, 200)), before)
    return {"group": g["id"], "entries": [entry_json(svc, e) for e in rows]}


def post_entry(svc: ExpenseService, data: dict[str, Any]) -> dict[str, Any]:
    """Body {uuid, description, amount | amount_cents, date?, category?, type?, payer?, currency?, group?,
    split?, text?}; the client uuid makes a retried (offline-queued) post a no-op."""
    uid = data.get("uuid")
    if not isinstance(uid, str) or not 8 <= len(uid) <= 64:
        raise ValueError("uuid (client-generated, 8-64 chars) is required")
    if (old := svc.store.entry(uid)) is not None:
        return {"ok": True, "duplicate": True, "entry": entry_json(svc, old)}
    try:
        if data.get("text") and data.get("amount") is None and data.get("amount_cents") is None:
            e = svc.add_from_text(str(data["text"]), group=data.get("group"), source="app", uuid_=uid)
            if e is None:
                raise ValueError("could not read that sentence")
        else:
            cents = data.get("amount_cents")
            cents = int(cents) if cents is not None else parse_cents(data.get("amount"))
            e = svc.add(
                str(data.get("description") or ""), cents, group=data.get("group"), day=data.get("date"),
                category=data.get("category"), type=data.get("type") or "expense", payer=data.get("payer"),
                currency=data.get("currency"), split_spec=data.get("split") or None,
                source="app" if data.get("source") not in ("tile", "receipt", "kitchen") else data["source"],
                uuid_=uid,
            )  # fmt: skip
    except (TypeError, ArithmeticError) as e:
        raise ValueError(f"bad amount: {e}") from e
    return {"ok": True, "duplicate": bool(e.get("duplicate")), "entry": entry_json(svc, e)}


def patch_entry(svc: ExpenseService, ref: str, data: dict[str, Any]) -> dict[str, Any]:
    """Body: any of {description, amount | amount_cents, date, category, payer, split, type, currency}.
    Idempotent: re-sending the same values changes nothing (no second history event)."""
    fields: dict[str, Any] = {
        k: data.get(k) for k in ("description", "category", "payer", "currency", "type")
    }
    fields["day"] = data.get("date")
    fields["split_spec"] = data.get("split") or None
    try:
        cents = data.get("amount_cents")
        if cents is None and data.get("amount") is not None:
            cents = parse_cents(data["amount"])
        fields["amount_cents"] = int(cents) if cents is not None else None
    except (TypeError, ArithmeticError) as e:
        raise ValueError(f"bad amount: {e}") from e
    return {"ok": True, "entry": entry_json(svc, svc.edit(ref, **fields))}


def delete_entry(svc: ExpenseService, ref: str) -> dict[str, Any]:
    """Soft delete (undoable); deleting an already deleted entry is a no-op."""
    return {"ok": True, "entry": entry_json(svc, svc.delete(ref))}


def undo_entry(svc: ExpenseService, ref: str) -> dict[str, Any]:
    """Revert the latest step (add/edit/delete) of one entry."""
    return {"ok": True, "entry": entry_json(svc, svc.undo(ref))}


def post_settle(svc: ExpenseService, data: dict[str, Any]) -> dict[str, Any]:
    """Body {to, amount?|amount_cents?, from?, group?}: record that `from` (default: me) paid `to`."""
    if not data.get("to"):
        raise ValueError("to is required")
    for key in ("from", "group"):
        if data.get(key) is not None and not isinstance(data[key], str):
            raise ValueError(f"{key} must be text")
    cents = data.get("amount_cents")
    if cents is None and data.get("amount") is not None:
        cents = parse_cents(data["amount"])
    e = svc.mark_paid(data.get("from"), str(data["to"]), cents, data.get("group"), source="app")
    return {"ok": True, "entry": entry_json(svc, e), "summary": summary_payload(svc, e["group_id"])}


def _row_json(svc: ExpenseService, r: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": r["id"], "group": r["group_id"], "date": r["date"], "description": r["description"],
        "category": r["category"], "type": r["type"], "payer": r["payer"],
        "payer_name": insights.name_of(svc, r["payer"]), "amount_cents": r["value"], "currency": r["currency"],
    }  # fmt: skip


def query_payload(svc: ExpenseService, q: dict[str, Any]) -> dict[str, Any]:
    """Query-string dict -> `{rows, total, totals, offset, limit, more}`; same filters as `expenses_query`."""
    f = insights.make_filters(
        svc, group=q.get("group"), period=q.get("period"), since=q.get("since"), until=q.get("until"),
        category=q.get("category"), payer=q.get("payer"), member=q.get("member") or None, text=q.get("q") or q.get("text"),
        min_amount=q.get("min"), max_amount=q.get("max"), type=q.get("type"),
    )  # fmt: skip
    page = analysis.query_entries(
        svc.store, f, q.get("sort") or "date", str(q.get("order", "desc")).casefold() != "asc",
        int(q.get("limit") or 50), int(q.get("offset") or 0),
    )  # fmt: skip
    return {**page, "rows": [_row_json(svc, r) for r in page["rows"]]}


def breakdown_payload(svc: ExpenseService, q: dict[str, Any]) -> dict[str, Any]:
    """`by=category|month|payer|weekday|description`, `metric=sum|count|avg`, `mom=1` (month-over-month rows),
    `persons=1` (paid vs consumed), `recurring=1` (habits)."""
    f = insights.make_filters(
        svc, group=q.get("group"), period=q.get("period"), since=q.get("since"), until=q.get("until"),
        category=q.get("category"), payer=q.get("payer"), member=q.get("member") or None, text=q.get("q") or q.get("text"),
        type=q.get("type"),
    )  # fmt: skip
    if q.get("mom"):
        return {"months": analysis.month_over_month(svc.store, f)}
    if q.get("persons"):
        return {"persons": analysis.paid_vs_consumed(svc.store, f)}
    if q.get("recurring"):
        return {"recurring": analysis.recurring_like(svc.store, f, int(q.get("min_count") or 3))}
    rows = analysis.aggregate(svc.store, f, q.get("by") or "category", q.get("metric") or "sum")
    return {"by": q.get("by") or "category", "rows": rows}


def top_payload(svc: ExpenseService, q: dict[str, Any]) -> dict[str, Any]:
    return query_payload(
        svc, {**q, "sort": "amount", "order": "desc", "limit": min(int(q.get("n") or 10), 100)}
    )


__all__ = [
    "breakdown_payload",
    "query_payload",
    "top_payload",
    "SplitError",
    "entries_payload",
    "entry_json",
    "delete_entry",
    "patch_entry",
    "post_entry",
    "undo_entry",
    "post_settle",
    "summary_payload",
]


def suggest_payload(svc: ExpenseService, category: str = "groceries", sample: int = 5) -> dict[str, Any]:
    """The usual amount for a category (median of the last few entries of the user's group), for the
    "Add 23.40 € groceries?" offer after a shopping trip. `amount_cents` is None without history."""
    g = svc.group(None)
    cat = " ".join(category.split()).casefold() or "groceries"
    recent = [
        e["amount_cents"]
        for e in svc.store.list_entries(g["id"], 200)
        if e["category"] == cat and e["type"] == "expense" and e["currency"] == g["default_currency"]
    ][:sample]
    recent.sort()
    cents = recent[len(recent) // 2] if recent else None
    return {"category": cat, "amount_cents": cents, "currency": g["default_currency"], "group": g["id"]}
