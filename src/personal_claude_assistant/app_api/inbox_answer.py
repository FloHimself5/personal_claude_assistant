"""Answering an inbox item inline (`POST /api/v1/inbox/<id>/answer`) and the live-job source of the inbox.

The item is looked up in the open inbox, then the answer is routed to its owner: held autonomy asks to the
autonomy service (approve / deny), chat cards (sub-agent approvals and questions, calendar, night shift) to
the button they carry (`channel.click`, the same call as `POST /actions`), a sub-agent's free-text question
to the waiting job, everything else to ``Feature.inbox_answer``. Answers are idempotent by `client_id`."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Sequence
from typing import Any

from ..core.inbox_answers import InboxAnswers
from .inbox import collect, decision

log = logging.getLogger(__name__)

KINDS = ("approve", "deny", "option", "text")
TEXT_MAX = 2000


class AnswerError(Exception):
    """A clear failure: `status` is the HTTP code (400 bad answer, 404 unknown, 409 answered, 410 expired)."""

    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


def job_items(live: Any) -> list[dict[str, Any]]:
    """Waiting sub-agent jobs asking a free-text question (no buttons to press): the user types the answer.
    Questions with options are chat cards (`inbox.card_items`) and share the id `job:<id>`."""
    out = []
    for j in live.snapshot(active_only=True):
        p = j.get("pending")
        if not j.get("needs_you") or not p or p["kind"] != "question" or p["options"]:
            continue
        out.append(
            {
                "id": f"job:{j['id']}",
                "kind": "question",
                "title": j.get("title") or j["agent"],
                "body": p.get("summary") or "",
                "open": f"task:{j['id']}",
                "created": j["started_at"] + (j["elapsed"] - p["waiting_s"]),
                "answer": {"kind": "text"},
            }
        )
    return out


def _button(item: dict[str, Any], kind: str, option_id: str) -> str:
    """The `action_id` of the card button that stands for the answer."""
    spec, acts = item["answer"], item.get("actions") or []
    ids = {a["action_id"] for a in acts}
    if kind in ("approve", "deny"):
        if spec["kind"] != "approve_deny":
            raise AnswerError(400, f"this item takes {spec['kind']}, not {kind}")
        want = "allow" if kind == "approve" else "deny"
        hit = next((a["action_id"] for a in acts if decision(a["label"]) == want), "")
        if not hit:
            raise AnswerError(400, f"this item has no {kind} button")
        return hit
    if kind == "option":
        if option_id not in ids:
            raise AnswerError(400, "unknown option_id")
        return option_id
    raise AnswerError(400, f"this item takes {spec['kind']}, not text")


async def answer_item(
    *,
    channel: Any,
    user_id: str,
    sources: Sequence[Callable[[], list[dict[str, Any]]]],
    handlers: Sequence[Callable[[str, dict[str, Any]], Awaitable[str | None]]],
    store: InboxAnswers,
    live: Any,
    item_id: str,
    data: dict[str, Any],
) -> dict[str, Any]:
    kind = str(data.get("kind") or "")
    if kind not in KINDS:
        raise AnswerError(400, "kind: approve | deny | option | text")
    client_id = str(data.get("client_id") or "")[:80]
    prior = store.get(item_id)
    if prior is not None:  # answered before: a retry of the same request is fine, anything else is a 409
        if client_id and prior["client_id"] == client_id:
            return {
                "ok": True,
                "id": item_id,
                "state": "answered",
                "answer": prior["answer"],
                "duplicate": True,
            }
        raise AnswerError(409, "already answered")
    item = next((i for i in collect(channel, list(sources)) if i["id"] == item_id), None)
    if item is None:
        raise AnswerError(404, "no such open inbox item")
    spec = item["answer"]
    option_id = str(data.get("option_id") or "")
    text = str(data.get("text") or "").strip()[:TEXT_MAX]
    if kind == "text" and not text:
        raise AnswerError(400, "text required")
    if kind == "option" and spec["kind"] == "approve_deny" and not option_id:
        raise AnswerError(400, "option_id required")

    label = ""
    if item_id.startswith("autonomy:") and not item.get("actions"):
        label = await _autonomy(item_id[9:], kind)
        done_by_feed = True
    else:
        done_by_feed = False
        if item.get("actions"):
            aid = _button(item, kind, option_id)
            label = next((a["label"] for a in item["actions"] if a["action_id"] == aid), aid)
            res = await channel.click(user_id, str(item["message_id"]), aid)
            if res == "unknown":
                raise AnswerError(404, "no such message or button")
            if res == "used":
                raise AnswerError(409, "already answered")
            if res == "expired":
                raise AnswerError(410, "expired, ask again")
        elif spec["kind"] == "text" and item_id.startswith("job:"):
            if kind != "text":
                raise AnswerError(400, "this item takes text")
            label = await _job_text(live, item_id[4:], text)
        else:
            label = await _feature(handlers, item_id, kind, option_id, text)
    if not done_by_feed:
        store.record(
            item_id,
            client_id=client_id,
            source=item["source"],
            title=item["title"],
            kind=kind,
            answer=label if kind != "text" else text,
        )
    return {"ok": True, "id": item_id, "state": "answered", "answer": label, "duplicate": False}


async def _autonomy(row_id: str, kind: str) -> str:
    from ..core.autonomy_service import autonomy

    svc = autonomy()
    if svc is None:
        raise AnswerError(404, "autonomy is off")
    if kind not in ("approve", "deny"):
        raise AnswerError(400, "this item takes approve or deny")
    state = await (svc.approve if kind == "approve" else svc.deny)(row_id)
    if state == "unknown":
        raise AnswerError(404, "unknown action")
    if state == "expired":
        raise AnswerError(409, "already answered or expired")
    if state == "failed":
        raise AnswerError(500, "failed")
    return "approved" if kind == "approve" else "denied"


async def _job_text(live: Any, job_id: str, text: str) -> str:
    p = live.pending(job_id) if live is not None else None
    if p is None or p.answered or p.resolve is None:
        raise AnswerError(409, "the job is no longer waiting")
    await p.resolve(text)
    return text


async def _feature(
    handlers: Sequence[Callable[[str, dict[str, Any]], Awaitable[str | None]]],
    item_id: str,
    kind: str,
    option_id: str,
    text: str,
) -> str:
    answer = {"kind": kind, "option_id": option_id, "text": text}
    for h in handlers:
        try:
            out = await h(item_id, answer)
        except ValueError as e:
            raise AnswerError(400, str(e)) from e
        if out is not None:
            return out
    raise AnswerError(400, "this item has no inline answer; open it instead")
