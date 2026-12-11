"""Contract automation (A07) on the autonomy framework: a notice deadline within 30 days for a contract the
user marked to cancel (or flagged unused) gets a cancellation letter drafted, from a local template filled
with the contract's data (no model tokens). The draft is stored as a text file in the library's paperwork
folder.

- ``contracts.cancel_letter`` (default and highest level "ask"): one card "Draft a cancellation letter?";
  Do it writes the draft, undo moves it to the library trash. The letter is NEVER sent: sending to an outside
  party stays with the user.

A contract counts as marked when its note mentions cancel / kündigen (the contracts tool's `note`) or
unused / unbenutzt / ungenutzt."""

from __future__ import annotations

import logging
import re
from datetime import date
from typing import Any

from ..core.autonomy import ActionKind, register_kind
from ..core.autonomy_service import autonomy

log = logging.getLogger("assistant")

KIND = "contracts.cancel_letter"
LEAD_DAYS = 30
_MARK = re.compile(r"cancel|k[uü]ndig|unused|unbenutzt|ungenutzt|not used", re.I)

TEMPLATE = """{provider}
{date}

Subject: Cancellation of {contract}

Dear Sir or Madam,

I hereby cancel my contract "{contract}" with you{ref} properly and on time, effective {end} or at the
earliest possible date.

Please confirm the cancellation and the end date of the contract in writing.

Kind regards,
[Your name]
[Your address]
"""


def marked(note: str) -> bool:
    return bool(_MARK.search(note or ""))


def letter_text(view: dict[str, Any], today: date) -> str:
    doc = str(view.get("doc") or "")
    ref = f" (reference: {doc})" if doc and not doc.startswith("paperwork:") else ""
    return TEMPLATE.format(
        provider=view.get("provider") or view["name"], date=today.isoformat(), contract=view["name"],
        ref=ref, end=view.get("end") or "the end of the current term",
    )  # fmt: skip


def _file_name(view: dict[str, Any]) -> str:
    return f"cancellation {view['name']} {view.get('end') or ''}.txt".strip()


def register(contracts: Any, paperwork: Any) -> None:
    """Register the kind and hook the daily pass of the contracts service."""

    def make_draft(p: dict[str, Any]) -> dict[str, Any]:
        v = contracts.view(contracts.get(int(p["contract_id"])))
        saved = paperwork.save_text_draft(
            _file_name(v), letter_text(v, contracts.today()), title=f"Cancellation {v['name']}"
        )
        return {"undo": {"entry": saved["entry"]}}

    def drop_draft(p: dict[str, Any]) -> None:
        paperwork.drop_text_draft(int(p["entry"]))

    register_kind(
        ActionKind(
            KIND,
            reversible=True,
            max_level="ask",
            default_level="ask",
            title="Cancellation letter for a notice deadline",
        ),
        do=make_draft,
        undo=drop_draft,
    )
    contracts.auto_pass = lambda: propose_due(contracts)


async def propose_due(contracts: Any) -> int:
    """Ask once per contract and term end whose notice deadline is within 30 days and is marked to cancel."""
    auto = autonomy()
    if auto is None or not auto.policy.decide(KIND).allowed:
        return 0
    n = 0
    for c in contracts.store.all():
        v = contracts.view(c)
        left = v["days_left"]
        if not marked(c.note) or v["cancelled_for"] or left is None or left > LEAD_DAYS or not v["end"]:
            continue
        key = f"cancel_letter|{c.id}|{v['end']}"
        if contracts.store.was_sent(key):
            continue
        contracts.store.mark_sent(key, contracts.clock())
        title = f"Cancel {c.name} by {v['notice_by']}: draft a cancellation letter?"
        try:
            await auto.propose(KIND, {"contract_id": c.id}, title=title, source="contracts")
            n += 1
        except Exception:
            log.exception("contracts: cancellation proposal failed")
    return n
