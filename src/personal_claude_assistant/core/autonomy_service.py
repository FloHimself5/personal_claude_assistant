"""Runs autonomous actions through the policy (core/autonomy.py) and records them (core/donelog.py).

    from personal_claude_assistant.core.autonomy import ActionKind, register_kind
    from personal_claude_assistant.core.autonomy_service import autonomy

    register_kind(ActionKind("kitchen.shopping_add", reversible=True, max_level="silent",
                             default_level="tell", title="Add to the shopping list"),
                  do=add_item, undo=remove_item)
    ...
    if (auto := autonomy()) is not None:
        await auto.propose("kitchen.shopping_add", {"item": "milk"}, title="Milk is out: added to the list")

silent: do it, record it. tell: do it, record it, post one quiet line with a durable Undo button (24 h).
ask: record a pending item and post a Do it / Skip card (durable buttons; also in the app inbox when the
card was held). Undo / approve / deny work the same from the chat buttons and the app API."""

from __future__ import annotations

import inspect
import logging
from dataclasses import dataclass
from typing import Any

from .actions import durable, durable_choices, register_action
from .autonomy import Decision, Policy, get_kind, handlers, kind_title
from .donelog import ASK_TTL, UNDO_TTL, DoneLog
from .notice import FOR_YOU, REPORT, WHENEVER, make_notice

log = logging.getLogger(__name__)


@dataclass
class Outcome:
    state: str
    """done | pending | skipped | failed"""
    id: str = ""
    decision: Decision | None = None


async def _call(fn: Any, payload: dict[str, Any]) -> Any:
    res = fn(payload)
    return await res if inspect.isawaitable(res) else res


class Autonomy:
    def __init__(self, policy: Policy, log_: DoneLog, notify: Any = None) -> None:
        self.policy = policy
        self.log = log_
        self.notify = notify
        policy.log, policy.clock = log_, log_.clock
        register_action("autonomy.undo", self._undo_action)
        register_action("autonomy.approve", self._approve_action)
        register_action("autonomy.deny", self._deny_action)

    # durable button handlers (survive restarts)
    async def _undo_action(self, p: dict[str, Any]) -> None:
        await self.undo(str(p.get("id", "")))

    async def _approve_action(self, p: dict[str, Any]) -> None:
        await self.approve(str(p.get("id", "")))

    async def _deny_action(self, p: dict[str, Any]) -> None:
        await self.deny(str(p.get("id", "")))

    # ---- acting ------------------------------------------------------------------------------

    async def propose(
        self, kind: str, payload: dict[str, Any] | None = None, *, title: str, source: str = ""
    ) -> Outcome:
        """Run `kind` as far as the policy allows. Never raises (a failing handler is logged and recorded)."""
        payload = dict(payload or {})
        d = self.policy.decide(kind)
        if not d.allowed:
            log.info("autonomy: %s skipped (%s)", kind, d.reason)
            return Outcome("skipped", decision=d)
        if d.level == "ask":
            rid = self.log.record(
                kind, d.level, title, "pending", payload=payload, ttl=ASK_TTL, source=source
            )
            await self._ask_card(rid, title)
            return Outcome("pending", rid, d)
        return await self._act(kind, d, payload, title, source)

    async def note(self, kind: str, title: str, source: str = "") -> bool:
        """Record an action the caller already did itself (harmless kinds: a restarted loop, a deferred
        job); False when the policy does not allow it right now."""
        d = self.policy.decide(kind)
        if not d.allowed or d.level == "ask":
            return False
        self.log.record(kind, d.level, title, "done", source=source)
        return True

    async def _act(self, kind: str, d: Decision, payload: dict[str, Any], title: str, source: str) -> Outcome:
        do, undo = handlers(kind)
        k = get_kind(kind)
        try:
            res = await _call(do, payload) if do is not None else None
        except Exception:
            log.exception("autonomy: %s failed", kind)
            rid = self.log.record(kind, d.level, title, "failed", payload=payload, source=source)
            return Outcome("failed", rid, d)
        inverse = None
        if undo is not None and k is not None and k.reversible:
            inverse = res["undo"] if isinstance(res, dict) and isinstance(res.get("undo"), dict) else payload
        rid = self.log.record(kind, d.level, title, "done", payload=payload, undo=inverse, source=source)
        if d.level == "tell":
            await self._tell(rid, title, inverse is not None)
        return Outcome("done", rid, d)

    async def _tell(self, rid: str, title: str, undoable: bool) -> None:
        if self.notify is None:
            return
        actions = {"Undo": durable("autonomy.undo", {"id": rid}, ttl=UNDO_TTL)} if undoable else None
        try:
            # quiet hours / driving: the notice gate holds the line for the morning brief
            await self.notify.send(title, actions, notice=make_notice(REPORT, WHENEVER, "today"))
        except Exception:
            log.exception("autonomy: tell line not sent")

    async def _ask_card(self, rid: str, title: str) -> None:
        if self.notify is None:
            return
        choices = durable_choices(
            {"Do it": ("autonomy.approve", {"id": rid}), "Skip": ("autonomy.deny", {"id": rid})}, ttl=ASK_TTL
        )
        try:
            ids = await self.notify.send(
                title, choices, notice=make_notice(REPORT, FOR_YOU, "today", inbox="approval")
            )
        except Exception:
            log.exception("autonomy: ask card not sent")
            return
        if ids:
            self.log.mark_card(rid)  # the card is in the chat (and so in the inbox with its buttons)

    # ---- the user's answers ------------------------------------------------------------------

    async def undo(self, row_id: str) -> str:
        """undone | expired | unknown | failed | not_undoable."""
        row = self.log.get(row_id)
        if row is None:
            return "unknown"
        if not self.log.can_undo(row):
            return (
                "expired"
                if row["state"] in ("done", "approved") and row["undo"] is not None
                else ("not_undoable")
            )
        if not self.log.set_state(row_id, "undone", only_from=("done", "approved")):
            return "expired"
        _, undo = handlers(row["kind"])
        if undo is None:
            return "undone"
        try:
            await _call(undo, row["undo"])
        except Exception:
            log.exception("autonomy: undo of %s failed", row["kind"])
            self.log.set_state(row_id, row["state"])
            return "failed"
        return "undone"

    async def approve(self, row_id: str) -> str:
        """done | failed | expired | unknown."""
        row = self.log.get(row_id)
        if row is None:
            return "unknown"
        if not self.log.can_decide(row) or not self.log.set_state(row_id, "approved", only_from=("pending",)):
            return "expired"
        do, undo = handlers(row["kind"])
        k = get_kind(row["kind"])
        try:
            res = await _call(do, row["payload"]) if do is not None else None
        except Exception:
            log.exception("autonomy: approved %s failed", row["kind"])
            self.log.set_state(row_id, "failed")
            return "failed"
        if undo is not None and k is not None and k.reversible:
            inverse = (
                res["undo"] if isinstance(res, dict) and isinstance(res.get("undo"), dict) else row["payload"]
            )
            self.log.set_undo(row_id, inverse, UNDO_TTL)
        return "done"

    async def deny(self, row_id: str) -> str:
        """denied | expired | unknown."""
        row = self.log.get(row_id)
        if row is None:
            return "unknown"
        if not self.log.can_decide(row) or not self.log.set_state(row_id, "denied", only_from=("pending",)):
            return "expired"
        return "denied"

    # ---- reading -----------------------------------------------------------------------------

    def item(self, row: dict[str, Any]) -> dict[str, Any]:
        k = get_kind(row["kind"])
        return {
            "id": row["id"],
            "kind": row["kind"],
            "kind_title": kind_title(k) if k else row["kind"],
            "title": row["title"],
            "level": row["level"],
            "state": row["state"],
            "created": row["created"],
            "expires": row["expires"],
            "can_undo": self.log.can_undo(row),
            "can_decide": self.log.can_decide(row),
            "source": row["source"],
        }

    def feed(self, limit: int = 50) -> list[dict[str, Any]]:
        return [self.item(r) for r in self.log.recent(limit)]


_service: Autonomy | None = None


def autonomy() -> Autonomy | None:
    """The instance's autonomy service; None when the autonomy feature is off."""
    return _service


def autonomy_blocks(kind: str) -> bool:
    """True when autonomy is running but does not allow [kind] (level off, kill switch, caps): the
    feature's old direct behavior must stop too. False when the feature is absent or switched off
    (``autonomy.enabled: false``), so those instances keep the direct behavior."""
    svc = _service
    return svc is not None and svc.policy.enabled and not svc.policy.decide(kind).allowed


def set_autonomy(svc: Autonomy | None) -> None:
    global _service
    _service = svc
