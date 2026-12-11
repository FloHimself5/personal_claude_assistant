"""Paperwork automation (A10) on the autonomy framework: a scan the reader is sure about files itself.

- ``paperwork.file_scan`` (default "tell"): a scanned letter whose classification confidence is high (the
  model's own confidence; sender, date and a real type found) is filed (category, sender, date) without
  the confirm card; one quiet line says where. Undo = the letter goes back to the confirm queue as a draft,
  its library copy to the trash. Low confidence keeps the confirm card as before.

Nothing here pays or sends anything: it only files the user's own scan."""

from __future__ import annotations

import logging
from typing import Any

from ..core.autonomy import ActionKind, register_kind
from ..core.autonomy_service import autonomy
from .schema import Fields

log = logging.getLogger("assistant")

KIND = "paperwork.file_scan"
DEFAULT_THRESHOLD = 0.85


def confidence(f: Fields) -> float:
    """The model's confidence, capped to 0.5 when sender, date or a real type is missing (0 when unknown)."""
    c = f.confidence or 0.0
    if not f.sender or not f.date or f.type == "other":
        c = min(c, 0.5)
    return c


def register(svc: Any, threshold: float = DEFAULT_THRESHOLD) -> None:
    svc.auto_threshold = threshold

    def file_it(p: dict[str, Any]) -> dict[str, Any]:
        letter = svc.commit(str(p["draft_id"]))
        svc.last_filed[str(p["draft_id"])] = letter.id
        return {"undo": {"letter_id": letter.id}}

    def back_to_queue(p: dict[str, Any]) -> None:
        svc.unfile(int(p["letter_id"]))

    register_kind(
        ActionKind(
            KIND,
            reversible=True,
            max_level="tell",
            default_level="tell",
            title="Confident scans file themselves",
        ),
        do=file_it,
        undo=back_to_queue,
    )


async def propose_file(svc: Any, draft: Any) -> str:
    """ "done" / "pending" when autonomy took the draft over (filed, or its own card asks); "" = show the
    normal confirm card (not confident, level off, no autonomy, failed)."""
    auto = autonomy()
    if auto is None or confidence(draft.fields) < getattr(svc, "auto_threshold", DEFAULT_THRESHOLD):
        return ""
    if not auto.policy.decide(KIND).allowed:
        return ""
    f = draft.fields
    title = f"Letter from {f.sender} ({f.type}, {f.date})" + (
        ": file it?" if auto.policy.decide(KIND).level == "ask" else " filed"
    )
    try:
        out = await auto.propose(KIND, {"draft_id": draft.id}, title=title, source="paperwork")
    except Exception:
        log.exception("paperwork: auto-file failed")
        return ""
    return out.state if out.state in ("done", "pending") else ""
