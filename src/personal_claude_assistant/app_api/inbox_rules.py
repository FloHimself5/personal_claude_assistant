"""Which chat cards belong in the action inbox, and how long information stays there.

The chat keeps every card with working buttons; the inbox only lists *asks*: things that need the user's
decision. A chat card is an ask when (first match wins):

1. its notice says so: ``notice.inbox_ask`` true/false (producers that know set it explicitly);
2. its notice has an ask inbox tag (``ASK_TAGS``) or the kind ``needs_you`` / ``conversation``;
3. one of its buttons is a decision (``button_class``): only informational buttons (Details, Open, Undo,
   Retry, Show, Copy, Listen, slash-command shortcuts) do not make a card an ask. Unknown labels count as a
   decision, so a real question is never hidden by a label this table does not know.

Information (unread digests, and non-ask cards when ``only_asks`` is off) expires after ``info_ttl_hours``;
any chat card older than ``card_max_age_days`` no longer counts (its buttons still work in the chat).
Feature items (``Feature.inbox_items``) keep their own expiry and count as asks unless they set ``ask``."""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from ..core.notice import CONVERSATION, NEEDS_YOU

ASK_TAGS = frozenset({"approval", "question", "invite", "money", "nightshift", "calendar", "calendar-invite"})
"""Explicit `notice.inbox` tags that make a card an ask."""
ASK_NOTICE_KINDS = frozenset({NEEDS_YOU, CONVERSATION})

INFO_WORDS = frozenset(
    {
        # en
        "details",
        "detail",
        "open",
        "undo",
        "retry",
        "show",
        "copy",
        "listen",
        "view",
        "more",
        "read",
        "full",
        "dashboard",
        "portfolio",
        "plan",
        "try",
        # de
        "öffnen",
        "rückgängig",
        "anzeigen",
        "zeigen",
        "kopieren",
        "anhören",
        "ansehen",
        "mehr",
        "lesen",
        "erneut",
        "nochmal",
    }
)
"""First words of informational buttons (they never make a card an ask)."""

DECISION_WORDS = frozenset(
    {
        "approve",
        "allow",
        "deny",
        "reject",
        "apply",
        "skip",
        "confirm",
        "answer",
        "reply",
        "send",
        "keep",
        "discard",
        "delete",
        "merge",
        "revise",
        "yes",
        "no",
        "accept",
        "decline",
        "restart",
        "move",
        "remind",
        "add",
        "forget",
        "edit",
        "übernehmen",
        "überspringen",
        "ja",
        "nein",
        "erlauben",
        "ablehnen",
        "antworten",
        "senden",
        "behalten",
        "verwerfen",
        "löschen",
    }
)
"""Documented decision words; anything that is not informational also counts as a decision."""

SAY_PREFIX = "say:"
_SUFFIX = re.compile(r"\s+·\s+\d+$")  # per-row keys: "Archive · 2"
_LEAD = re.compile(r"^[^\w]+", re.UNICODE)  # emoji / punctuation in front of the word


def _first_word(text: str) -> str:
    text = _LEAD.sub("", _SUFFIX.sub("", text.strip())).lower()
    return text.split(maxsplit=1)[0].rstrip(":,.!?") if text else ""


def button_class(label: str, action_id: str = "") -> str:
    """ "info" | "decision" for one button (label and action key)."""
    if action_id.startswith(SAY_PREFIX + "/"):  # a slash-command shortcut (/light on, /calendar today)
        return "info"
    word = _first_word(label or action_id.removeprefix(SAY_PREFIX))
    if word in DECISION_WORDS:
        return "decision"
    if word in INFO_WORDS:
        return "info"
    from .inbox import decision  # approval labels in any language

    return "decision" if decision(label) is not None or word else "info"


def is_ask(notice: dict[str, Any], actions: list[dict[str, str]]) -> bool:
    """Whether a chat card with these buttons needs the user's decision (see the module doc)."""
    override = notice.get("inbox_ask")
    if isinstance(override, bool):
        return override
    if str(notice.get("inbox") or "") in ASK_TAGS or notice.get("kind") in ASK_NOTICE_KINDS:
        return True
    return any(button_class(a.get("label", ""), a.get("action_id", "")) == "decision" for a in actions)


@dataclass(frozen=True)
class InboxRules:
    """Inbox filters (`app.inbox` in config.yaml); the defaults apply to every instance."""

    only_asks: bool = True
    """Only asks from the chat; false: informational cards too (they expire like digests)."""
    info_ttl_hours: float = 24
    """Digests and other information leave the inbox after this long (0 = never)."""
    card_max_age_days: float = 3
    """Chat cards older than this no longer count (still clickable in the chat; 0 = no limit)."""
    clock: Callable[[], float] = field(default=time.time, compare=False)

    @classmethod
    def from_config(cls, cfg: Any, clock: Callable[[], float] = time.time) -> InboxRules:
        if cfg is None:
            return cls(clock=clock)
        return cls(
            only_asks=bool(cfg.only_asks),
            info_ttl_hours=float(cfg.info_ttl_hours),
            card_max_age_days=float(cfg.card_max_age_days),
            clock=clock,
        )

    def keep_card(self, created: float | None, ask: bool, now: float) -> bool:
        """Whether a chat card (ask or information) still belongs in the inbox at `now`."""
        if not ask and self.only_asks:
            return False
        age = now - created if created is not None else 0.0
        if self.card_max_age_days > 0 and age > self.card_max_age_days * 86400:
            return False
        return ask or self.keep_info(created, now)

    def keep_info(self, created: float | None, now: float) -> bool:
        if self.info_ttl_hours <= 0 or created is None:
            return True
        return now - created <= self.info_ttl_hours * 3600


DEFAULT_RULES = InboxRules()


def clearable(item: dict[str, Any]) -> bool:
    """Items "Clear info" may dismiss: urgency low/normal and not an ask (never approvals or questions)."""
    return item.get("urgency") in ("low", "normal") and item.get("ask") is False
