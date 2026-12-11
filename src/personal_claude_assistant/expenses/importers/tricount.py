"""Adapter: raw Tricount snapshot JSON (scripts/tricount_snapshot.py) -> neutral Group (E40).

Model (tricount-api 0.1.2, unofficial): registry = {id, title, currency, memberships:
[{<k>: {uuid, alias:{display_name}}}], all_registry_entry: [{"RegistryEntry": {...}}]}.
Entry: type_transaction NORMAL|INCOME|BALANCE, amount {value, currency} (group currency,
SIGNED string in full units: expense negative), amount_local + exchange_rate when entered in
another currency, allocations[{membership_uuid | membership{..uuid}, amount, amount_local}],
membership_uuid_owner | membership_owned{..uuid}, category / category_custom, status.

ASSUMPTIONS (not verifiable offline, the balance check exists to catch them):
  * allocation amounts carry the same sign as the entry; only magnitudes are used;
  * BALANCE (reimbursement): owner paid, the allocated member received (= expense maths);
  * INCOME: owner received money for the group (= negative expense maths);
  * entries with status INACTIVE are deleted ones and are skipped.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .neutral import Allocation, Entry, Group, to_cents

TYPE_MAP = {"NORMAL": "expense", "INCOME": "income", "BALANCE": "transfer"}
CATEGORY_MAP = {
    "TRAVEL": "travel", "ENTERTAINMENT": "leisure", "GROCERIES": "groceries", "HEALTHCARE": "health",
    "INSURANCE": "insurance", "RENT_AND_UTILITIES": "housing", "FOOD_AND_DRINK": "restaurants",
    "SHOPPING": "shopping", "TRANSPORT": "transport", "OTHER": "other",
}  # fmt: skip


def _uuid_of(d: dict[str, Any], flat: str, nested: str) -> str:
    if d.get(flat):
        return str(d[flat])
    for v in (d.get(nested) or {}).values():
        if isinstance(v, dict) and v.get("uuid"):
            return str(v["uuid"])
    return ""


def _custom_category(label: str) -> str:
    text = "".join(ch for ch in label if ch.isalnum() or ch in " -_").strip().lower()
    return text or "other"


def parse_tricount(data: dict[str, Any], base_dir: Path | None = None) -> Group:
    base = base_dir or Path(".")
    group_cur = data.get("currency", "EUR")
    members: dict[str, str] = {}
    for m in data.get("memberships", []):
        for md in m.values():
            if isinstance(md, dict) and md.get("uuid"):
                members[md["uuid"]] = (md.get("alias") or {}).get("display_name") or md["uuid"]
    snap = data.get("_snapshot") or {}
    files: dict[str, list[str]] = snap.get("attachments", {})
    group = Group("tricount", str(data.get("id", "")), data.get("title", ""), group_cur, members)
    if isinstance(snap.get("app_balances"), dict):
        group.app_balances = {k: to_cents(v, group_cur) for k, v in snap["app_balances"].items()}

    for item in data.get("all_registry_entry", []):
        e = item.get("RegistryEntry") if isinstance(item, dict) else None
        if not e:
            continue
        label = e.get("description") or "(no title)"
        if e.get("status") == "INACTIVE":
            group.skipped.append(f"{label} (deleted in Tricount)")
            continue
        etype = TYPE_MAP.get(e.get("type_transaction", "NORMAL"))
        if etype is None:
            group.skipped.append(f"{label} (unknown type {e.get('type_transaction')})")
            continue
        amt = e.get("amount") or {}
        cur = amt.get("currency") or group_cur
        local = e.get("amount_local") or {}
        foreign = bool(local.get("currency")) and local["currency"] != cur
        payer = _uuid_of(e, "membership_uuid_owner", "membership_owned")
        allocs = []
        for a in e.get("allocations", []):
            al = a.get("amount_local") or {}
            allocs.append(
                Allocation(
                    _uuid_of(a, "membership_uuid", "membership"),
                    abs(to_cents((a.get("amount") or {}).get("value", "0"), cur)),
                    abs(to_cents(al["value"], al["currency"])) if foreign and al.get("value") else None,
                )
            )
        if e.get("category_custom"):
            cat = _custom_category(e["category_custom"])
        else:
            cat = CATEGORY_MAP.get(e.get("category") or "OTHER", "other")
        key = str(e.get("uuid") or e.get("id"))
        group.entries.append(
            Entry(
                id=key,
                date=str(e.get("date", ""))[:19],
                description=label,
                category=cat,
                type=etype,
                payer=payer,
                cents=abs(to_cents(amt.get("value", "0"), cur)),
                currency=cur,
                allocations=allocs,
                original_cents=abs(to_cents(local["value"], local["currency"])) if foreign else None,
                original_currency=local["currency"] if foreign else None,
                exchange_rate=str(e["exchange_rate"]) if foreign and e.get("exchange_rate") else None,
                attachments=[base / p for p in files.get(key, [])],
            )
        )
    group.entries.sort(key=lambda x: x.date)
    return group


def load_tricount(path: Path) -> Group:
    return parse_tricount(json.loads(path.read_text(encoding="utf-8")), path.parent)
