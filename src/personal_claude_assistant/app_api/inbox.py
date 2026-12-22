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
from datetime import datetime
from typing import Any

from ..core.notice import LANGUAGES
from ..delegation.phrasing import FENCE, approval_options
from .inbox_rules import DEFAULT_RULES, InboxRules, clearable, is_ask
from .inbox_state import CONTROLS, InboxState, fingerprint

log = logging.getLogger(__name__)

SCAN = 150
"""How many of the newest chat messages are looked at."""
BODY_MAX = 280
KINDS = ("approval", "question", "money", "invite", "calendar", "nightshift", "digest", "other")


URGENCY = ("high", "normal", "low")
HIGH_KINDS = ("approval", "question", "nightshift")
LOW_KINDS = ("digest",)


def decision(label: str) -> str | None:
    """allow | allow_rest | deny for a sub-agent approval button label (any language), else None."""
    for code in LANGUAGES:
        if (d := approval_options(code).get(label)) is not None:
            return d
    return None


def answer_spec(item: dict[str, Any]) -> dict[str, Any]:
    """How the client answers the item inline: approve_deny | options | text | open (no inline answer)."""
    if isinstance(item.get("answer"), dict) and item["answer"].get("kind"):
        return item["answer"]
    acts = item.get("actions") or []
    if acts:
        by = {decision(a["label"]): a for a in acts}
        if "allow" in by and "deny" in by:
            extra = [
                {"id": a["action_id"], "label": a["label"]}
                for k, a in by.items()
                if k not in ("allow", "deny")
            ]
            return {
                "kind": "approve_deny",
                "approve_label": by["allow"]["label"],
                "deny_label": by["deny"]["label"],
                "options": extra,
            }
        return {"kind": "options", "options": [{"id": a["action_id"], "label": a["label"]} for a in acts]}
    if str(item.get("id", "")).startswith("autonomy:"):
        return {"kind": "approve_deny", "approve_label": "", "deny_label": "", "options": []}
    return {"kind": "open"}


def uniform(it: dict[str, Any]) -> dict[str, Any]:
    """Add the uniform fields: `source`, `urgency` and `answer` (additive; sources may set their own)."""
    iid = str(it["id"])
    kind = str(it.get("kind", ""))
    source = it.get("source") or (
        "jobs" if iid.startswith("job:") else iid.split(":", 1)[0] if ":" in iid else kind
    )
    if source == "msg":
        source = "chat"
    urgency = it.get("urgency")
    if urgency not in URGENCY:
        urgency = "high" if kind in HIGH_KINDS else "low" if kind in LOW_KINDS else "normal"
    return {**it, "source": source, "urgency": urgency, "answer": answer_spec(it)}


def created_ts(value: Any) -> float | None:
    """`created` as epoch seconds (a number, a numeric string or an ISO time); None if unusable."""
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        return float(value)
    text = str(value).strip()
    try:
        return float(text)
    except ValueError:
        pass
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def order(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Urgency (high first), then oldest first; items without a (usable) time go last within their urgency."""

    def key(i: dict[str, Any]) -> tuple[int, bool, float]:
        ts = created_ts(i.get("created"))
        return URGENCY.index(i["urgency"]), ts is None, ts or 0.0

    return sorted(items, key=key)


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
    head, _, block = (text or "").strip().partition("\n")
    if block.startswith(FENCE):  # a command to approve: never shortened, the user decides on what it says
        code, _, rest = block[len(FENCE) :].strip("\n").rpartition(FENCE)
        return head.strip()[:160], "\n".join(x for x in (code.strip("\n"), rest.strip()) if x)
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


def card_items(
    channel: Any, rules: InboxRules = DEFAULT_RULES, now: float | None = None
) -> list[dict[str, Any]]:
    """Newest first: chat messages with live buttons that ask something (`inbox_rules`), plus unread digests
    that are not older than the info TTL."""
    if now is None:  # the log's own clock stamped `created`
        now = getattr(channel.log, "clock", rules.clock)()
    items: list[dict[str, Any]] = []
    for m in reversed(channel.log.history(channel.chat_id, None, SCAN)):
        body = m["body"]
        if m["role"] != "assistant":
            continue
        notice = body.get("notice") or {}
        mid = str(m["id"])
        created = created_ts(m["created"])
        if notice.get("inbox") == "digest" and not body.get("inbox_read"):
            kind, acts, ask = "digest", [], False
            if not rules.keep_info(created, now):
                continue
        elif body.get("actions_open") and channel.actionable(m["id"]):
            kind, acts = _kind(m["text"], body, notice), _actions(mid, body)
            ask = is_ask(notice, acts)
            if not acts or not rules.keep_card(created, ask, now):
                continue
        else:
            continue
        title, detail = _title_body(m["text"], body)
        jid = str(notice.get("inbox_id") or "")
        items.append(
            {
                "id": jid or f"msg:{mid}",
                "message_id": mid,
                "kind": kind,
                "title": title,
                "body": detail,
                "actions": acts,
                "open": notice.get("open") or "chat",
                "created": m["created"],
                "ask": ask,
            }
        )
    return items


def collect(
    channel: Any, sources: list[Callable[[], list[dict[str, Any]]]], rules: InboxRules = DEFAULT_RULES
) -> list[dict[str, Any]]:
    """Every open item (cards, then feature items) before snooze/dismiss, each with `fp`, `controls` and
    `ask` (feature items count as asks unless they say otherwise)."""
    items = card_items(channel, rules)
    for source in sources:
        try:
            for it in source():
                ask = it.get("ask")
                items.append({"actions": [], "open": "", "body": "", **it, "ask": ask is not False})
        except Exception:  # noqa: BLE001 - one broken source must not empty the inbox
            log.exception("inbox: source failed")
    seen: set[str] = set()
    out = []
    for it in items:
        if it.get("id") and it["id"] not in seen:
            seen.add(it["id"])
            out.append(uniform({**it, "fp": fingerprint(it), "controls": CONTROLS}))
    return order(out)


def build_inbox(
    channel: Any,
    sources: list[Callable[[], list[dict[str, Any]]]],
    state: InboxState | None = None,
    rules: InboxRules = DEFAULT_RULES,
) -> dict[str, Any]:
    """The visible items, `count` (the badge), `info_count` (what "Clear info" would dismiss) and snoozed."""
    items = collect(channel, sources, rules)
    snoozed: list[dict[str, Any]] = []
    if state is not None:
        items, snoozed = state.split(items)
    return {
        "items": items,
        "count": len(items),
        "info_count": sum(1 for i in items if clearable(i)),
        "snoozed": snoozed,
        "snoozed_count": len(snoozed),
    }


def clear_info(
    channel: Any,
    sources: list[Callable[[], list[dict[str, Any]]]],
    state: InboxState,
    rules: InboxRules = DEFAULT_RULES,
) -> list[str]:
    """Dismiss every visible information item (never an ask); returns their ids (for undo via restore)."""
    items, _ = state.split(collect(channel, sources, rules))
    done = [i for i in items if clearable(i)]
    for it in done:
        state.dismiss(it)
    return [str(i["id"]) for i in done]


def find(
    channel: Any,
    sources: list[Callable[[], list[dict[str, Any]]]],
    item_id: str,
    rules: InboxRules = DEFAULT_RULES,
) -> dict[str, Any] | None:
    return next((i for i in collect(channel, sources, rules) if i["id"] == item_id), None)


def mark_read(channel: Any, item_id: str) -> bool:
    """Dismiss a digest (`msg:<id>`); other items leave the inbox when they are answered."""
    if not item_id.startswith("msg:"):
        return False
    m = channel.log.message(channel.chat_id, item_id[4:])
    if m is None or (m["body"].get("notice") or {}).get("inbox") != "digest":
        return False
    channel.log.update_message(channel.chat_id, m["id"], body={**m["body"], "inbox_read": True})
    return True
