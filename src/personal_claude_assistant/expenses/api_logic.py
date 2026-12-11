# ruff: noqa: E501
"""Payloads for `/api/v1/money/*` (pure functions over the service; the routes only map errors)."""

from __future__ import annotations

from typing import Any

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
    }  # fmt: skip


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


def post_settle(svc: ExpenseService, data: dict[str, Any]) -> dict[str, Any]:
    """Body {to, amount?|amount_cents?, from?, group?}: record that `from` (default: me) paid `to`."""
    if not data.get("to"):
        raise ValueError("to is required")
    cents = data.get("amount_cents")
    if cents is None and data.get("amount") is not None:
        cents = parse_cents(data["amount"])
    e = svc.mark_paid(data.get("from"), str(data["to"]), cents, data.get("group"), source="app")
    return {"ok": True, "entry": entry_json(svc, e), "summary": summary_payload(svc, e["group_id"])}


__all__ = ["SplitError", "entries_payload", "entry_json", "post_entry", "post_settle", "summary_payload"]
