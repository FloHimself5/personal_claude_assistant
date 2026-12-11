# ruff: noqa: E501
"""``StoreSink``: the importers' ``ExpenseSink`` backed by the expenses store."""

from __future__ import annotations

import uuid
from typing import Any

from .service import NS, ExpenseService, slug
from .store import ExpenseStore


class StoreSink:
    """Writes imported entries (source "import", unique ``import_ref`` per group, positive magnitudes in the
    neutral format are converted to the store's signed allocations). ``StoreSink()`` opens this instance's
    own expenses.db from its settings (same db the running assistant uses)."""

    def __init__(self, service: ExpenseService | None = None) -> None:
        if service is None:
            from .feature import open_service

            service = open_service()
        self.svc = service

    def _group(self, name: str, members: dict[str, str], currency: str = "") -> dict[str, Any]:
        try:
            return self.svc.group(name)
        except LookupError:
            pass
        gid = slug(name)
        self.svc.store.upsert_group(
            {
                "id": gid,
                "name": name,
                "default_currency": currency or self.svc.currency,
                "kind": "trip",
                "archived": 1,
            }
        )
        mapped = {v for v in members.values() if v and v != "?"}
        self.svc.store.add_members(
            gid, [(m, self.svc.people.get(m) or m.capitalize()) for m in sorted(mapped)]
        )
        return self.svc.group(gid)

    def existing_refs(self, group: str) -> set[str]:
        try:
            gid = self.svc.group(group)["id"]
        except LookupError:
            return set()
        rows = self.svc.store._db.execute(
            "SELECT import_ref FROM entries WHERE group_id=? AND import_ref!=''", (gid,)
        ).fetchall()
        return {r["import_ref"] for r in rows}

    def add_entry(
        self, group: str, ref: str, entry: Any, members: dict[str, str], attachments: list[str]
    ) -> None:
        g = self._group(group, members, entry.currency)
        self.svc.store.add_members(g["id"], [(entry.payer, entry.payer.capitalize())])
        sign = -1 if entry.type == "income" else 1
        alloc: dict[str, int] = {}
        for a in entry.allocations:
            alloc[a.member] = alloc.get(a.member, 0) + sign * a.cents
            self.svc.store.add_members(
                g["id"], [(a.member, self.svc.people.get(a.member) or a.member.capitalize())]
            )
        orig = None
        if entry.original_cents is not None:
            orig = (entry.original_cents, entry.original_currency or "", entry.exchange_rate or "")
        self.svc.add(
            entry.description, entry.cents, group=g["id"], day=str(entry.date)[:10], category=entry.category or None,
            type=entry.type, payer=entry.payer, currency=entry.currency, allocations=alloc, source="import",
            uuid_=str(uuid.uuid5(NS, f"{g['id']}:{ref}")), attachment=";".join(attachments), import_ref=ref,
            original=orig, notify=False,
        )  # fmt: skip


__all__ = ["ExpenseStore", "StoreSink"]
