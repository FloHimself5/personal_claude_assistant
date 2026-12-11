"""The action inbox: everything waiting for the user's decision, in one list (`GET /api/v1/inbox`).

Chat cards with open buttons (sub-agent approvals and questions, calendar confirmations, the night-shift
merge card, Us questions and surprises) are listed with exactly their own buttons, so acting from the inbox
is the same `POST /actions` call as pressing the button in the chat. Unread digests have no buttons (they
are marked read). Features add items that are not cards (money to settle or categorise) through
``Feature.inbox_items``.

Every item, whatever its kind, can be snoozed or dismissed (`inbox_state.py`): the state is kept server-side
per item id and content fingerprint, so a new kind needs no extra code. A source may add `fp` (fingerprint:
a dismissed item returns when it changes) and `open_action` (`settle | review | open`: the label of the
button that opens it)."""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from .inbox_state import CONTROLS, InboxState, fingerprint

log = logging.getLogger(__name__)

SCAN = 150
"""How many of the newest chat messages are looked at."""
BODY_MAX = 280
KINDS = ("approval", "question", "money", "invite", "calendar", "nightshift", "digest", "other")


def _kind(text: str, body: dict[str, Any], notice: dict[str, Any]) -> str:
    if tag := notice.get("inbox"):
        return str(tag)
    if text.startswith("Calendar:"):
        return "calendar"
    if notice.get("open") == "money":
        return "money"
    return "other"


def _title_body(text: str, body: dict[str, Any]) -> tuple[str, str]:
    card = body.get("card") or {}
    lines = [ln for ln in (text or "").strip().split("\n") if ln.strip()]
    title = (card.get("title") or (lines[0] if lines else "")).strip()
    rest = [ln for ln in lines if ln.strip() != title]
    detail = "\n".join(rest) or (card.get("subtitle") or "")
    return title[:160], detail[:BODY_MAX]


def _actions(mid: str, body: dict[str, Any]) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    card = body.get("card") or {}
    buttons = list(card.get("buttons") or [])
    buttons += [b for r in card.get("rows") or [] if not r.get("done") for b in r.get("buttons") or []]
    buttons += body.get("actions") or []
    for b in buttons:
        aid = b.get("action_id") or ""
        if aid and aid not in seen:
            seen.add(aid)
            out.append({"label": b.get("label") or aid, "action_id": aid, "message_id": mid})
    return out


def card_items(channel: Any) -> list[dict[str, Any]]:
    """Newest first: chat messages with live buttons, plus unread digests."""
    items: list[dict[str, Any]] = []
    for m in reversed(channel.log.history(channel.chat_id, None, SCAN)):
        body = m["body"]
        if m["role"] != "assistant":
            continue
        notice = body.get("notice") or {}
        mid = str(m["id"])
        if notice.get("inbox") == "digest" and not body.get("inbox_read"):
            kind, acts = "digest", []
        elif body.get("actions_open") and channel.actionable(m["id"]):
            kind, acts = _kind(m["text"], body, notice), _actions(mid, body)
            if not acts:
                continue
        else:
            continue
        title, detail = _title_body(m["text"], body)
        items.append(
            {
                "id": f"msg:{mid}",
                "kind": kind,
                "title": title,
                "body": detail,
                "actions": acts,
                "open": notice.get("open") or "chat",
                "created": m["created"],
            }
        )
    return items


def collect(channel: Any, sources: list[Callable[[], list[dict[str, Any]]]]) -> list[dict[str, Any]]:
    """Every open item (cards, then feature items) before snooze/dismiss, each with `fp` and `controls`."""
    items = card_items(channel)
    for source in sources:
        try:
            for it in source():
                items.append({"actions": [], "open": "", "body": "", **it})
        except Exception:  # noqa: BLE001 - one broken source must not empty the inbox
            log.exception("inbox: source failed")
    seen: set[str] = set()
    out = []
    for it in items:
        if it.get("id") and it["id"] not in seen:
            seen.add(it["id"])
            out.append({**it, "fp": fingerprint(it), "controls": CONTROLS})
    return out


def build_inbox(
    channel: Any, sources: list[Callable[[], list[dict[str, Any]]]], state: InboxState | None = None
) -> dict[str, Any]:
    items = collect(channel, sources)
    snoozed: list[dict[str, Any]] = []
    if state is not None:
        items, snoozed = state.split(items)
    return {"items": items, "count": len(items), "snoozed": snoozed, "snoozed_count": len(snoozed)}


def find(
    channel: Any, sources: list[Callable[[], list[dict[str, Any]]]], item_id: str
) -> dict[str, Any] | None:
    return next((i for i in collect(channel, sources) if i["id"] == item_id), None)


def mark_read(channel: Any, item_id: str) -> bool:
    """Dismiss a digest (`msg:<id>`); other items leave the inbox when they are answered."""
    if not item_id.startswith("msg:"):
        return False
    m = channel.log.message(channel.chat_id, item_id[4:])
    if m is None or (m["body"].get("notice") or {}).get("inbox") != "digest":
        return False
    channel.log.update_message(channel.chat_id, m["id"], body={**m["body"], "inbox_read": True})
    return True
