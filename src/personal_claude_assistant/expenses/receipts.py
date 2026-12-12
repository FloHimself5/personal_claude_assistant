"""Receipts and attachments of shared expenses.

Files live next to the shared ledger (``<dir of expenses.db>/receipts/<entry id>/<name>``), so every member of
the share point sees them; the entry's ``attachment`` column lists the bare file names (``;`` separated).
Whoever attaches a file copies it there, and the API serves it by entry id. ``migrate_legacy`` moves
attachments that still point at a path on one instance's disk (importers) into the shared folder; it is
idempotent."""

from __future__ import annotations

import json
import logging
import mimetypes
import re
import shutil
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

MAX_BYTES = 25 * 1024 * 1024
_SAFE = re.compile(r"[^A-Za-z0-9._ -]+")


def safe_name(name: str) -> str:
    n = _SAFE.sub("_", Path(name or "").name).strip(" .") or "receipt"
    return n[:120]


def receipts_root(store: Any) -> Path:
    return Path(store.path).parent / "receipts"


def entry_dir(store: Any, entry_id: str) -> Path:
    return receipts_root(store) / safe_name(entry_id)


def names_of(entry: dict[str, Any]) -> list[str]:
    return [n for n in (entry.get("attachment") or "").split(";") if n]


def mime_of(name: str) -> str:
    return mimetypes.guess_type(name)[0] or "application/octet-stream"


def list_receipts(store: Any, entry: dict[str, Any]) -> list[dict[str, Any]]:
    """`[{name, mime, size}]` of the files that exist in the shared folder (missing ones are left out)."""
    d = entry_dir(store, entry["id"])
    out = []
    for n in names_of(entry):
        p = d / safe_name(n)
        if p.is_file():
            out.append({"name": p.name, "mime": mime_of(p.name), "size": p.stat().st_size})
    return out


def receipt_path(store: Any, entry: dict[str, Any], name: str) -> Path | None:
    if safe_name(name) not in {safe_name(n) for n in names_of(entry)}:
        return None
    p = entry_dir(store, entry["id"]) / safe_name(name)
    return p if p.is_file() else None


def attach(store: Any, entry_id: str, name: str, data: bytes | Path) -> str | None:
    """Store a receipt file for an entry in the shared folder; returns the stored name (None: no such entry).
    Same name again = replaced (idempotent)."""
    e = store.entry(entry_id)
    if e is None:
        return None
    n = safe_name(name)
    d = entry_dir(store, entry_id)
    d.mkdir(parents=True, exist_ok=True)
    dest = d / n
    if isinstance(data, Path):
        if not dest.exists() or data.resolve() != dest.resolve():
            shutil.copyfile(data, dest)
    else:
        dest.write_bytes(data)
    names = names_of(e)
    if n not in names:
        store.replace_entry(entry_id, {"attachment": ";".join([*names, n])}, None)
    return n


def attach_photo(store: Any, entry_id: str, photo: str, inbox: Path | None) -> str | None:
    """Attach a receipt photo from the inbox (``photo`` = file name or path inside ``inbox``) to an entry.
    Best effort: anything outside the inbox, missing or too big is ignored (None)."""
    if not photo or inbox is None:
        return None
    try:
        src = (inbox / Path(photo).name).resolve()
        if src.parent != inbox.resolve() or not src.is_file() or src.stat().st_size > MAX_BYTES:
            return None
        return attach(store, entry_id, src.name, src)
    except OSError:
        log.exception("expenses: could not attach the receipt photo")
        return None


def receipt_text(shop: str, day: str, total_cents: int, items: list[Any], currency: str = "EUR") -> str:
    """A plain-text receipt (for receipts that exist only as a record, e.g. a synced shop receipt)."""
    lines = [f"{shop}  {day}", ""]
    for it in items:
        name = getattr(it, "name", "")
        if not name:
            continue
        qty = getattr(it, "qty", None)
        price = getattr(it, "price_cents", None)
        q = f" x{qty:g}" if isinstance(qty, (int, float)) and qty not in (0, 1) else ""
        p = f"  {price / 100:.2f}" if isinstance(price, int) else ""
        lines.append(f"{name}{q}{p}")
    lines += ["", f"Total  {total_cents / 100:.2f} {currency}"]
    return "\n".join(lines) + "\n"


def receipt_json(shop: str, day: str, total_cents: int, items: list[Any], currency: str = "EUR") -> str:
    """The structured twin of `receipt_text` (`receipt-<date>.json`, schema v1) the app renders as a card."""
    rows: list[dict[str, Any]] = []
    for it in items:
        name = getattr(it, "name", "")
        if not name:
            continue
        qty = getattr(it, "qty", None)
        price = getattr(it, "price_cents", None)
        row: dict[str, Any] = {"name": name, "qty": qty if isinstance(qty, (int, float)) and qty > 0 else 1}
        if isinstance(price, int):
            row["total_cents"] = price
            if row["qty"] != 1:
                row["unit_cents"] = round(price / row["qty"])
        else:
            row["total_cents"] = 0
        rows.append(row)
    doc = {
        "v": 1,
        "store": shop,
        "date": day,
        "currency": currency,
        "total_cents": total_cents,
        "items": rows,
    }
    return json.dumps(doc, ensure_ascii=False)


def migrate_legacy(store: Any) -> int:
    """Attachments that are paths on one instance's disk -> copied into the shared folder, entry rewritten
    to bare names. Unreadable paths stay as they are. Returns how many files were moved."""
    moved = 0
    for e in store.all_entries():
        parts = names_of(e)
        if not any("/" in n or "\\" in n for n in parts):
            continue
        keep: list[str] = []
        for n in parts:
            if "/" not in n and "\\" not in n:
                keep.append(n)
                continue
            src = Path(n)
            try:
                if src.is_file() and src.stat().st_size <= MAX_BYTES:
                    d = entry_dir(store, e["id"])
                    d.mkdir(parents=True, exist_ok=True)
                    dest = d / safe_name(src.name)
                    if not dest.exists():
                        shutil.copyfile(src, dest)
                    keep.append(dest.name)
                    moved += 1
                    continue
            except OSError:
                log.exception("expenses: could not copy receipt %s", src.name)
            keep.append(n)  # still unreachable: keep the reference
        keep = list(dict.fromkeys(keep))
        if keep != parts:
            store.replace_entry(e["id"], {"attachment": ";".join(keep)}, None)
    return moved
