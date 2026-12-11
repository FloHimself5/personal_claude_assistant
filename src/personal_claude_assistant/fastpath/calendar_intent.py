"""Fast-path intent "calendar": "Dentist Tuesday 3 pm" / "Zahnarzt Dienstag 15 Uhr" -> the same Yes/No confirm
card as the calendar tool; Yes saves the event (a durable button, so it also works after a restart).

Only a short, plain phrase with a clear date AND time and nothing else matches (no question, no
first-person sentence, no second clause); everything else goes to Claude, who has `calendar_quick_add`."""

from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from ..calendar_g.nlp import parse_event
from ..core.actions import durable_choices, register_action
from ..core.interfaces import OutgoingMessage, send_with_actions

if TYPE_CHECKING:
    from .service import FastPath, Plan

log = logging.getLogger(__name__)

MAX_TITLE_WORDS = 5
CONFIRM_TTL = 3 * 3600.0
NOT_A_TITLE = frozenset(
    "i ich we wir you du is ist are sind am bin will werde muss must need can kann could what was wann "
    "when how wie where wo why warum who wer which welche do does hast hat have has should soll "
    "remind erinnere erinner".split()
)
_CLAUSE = re.compile(r"[;:?!]|\b(?:and|und|then|dann|aber|but|if|wenn|weil|because|oder|or)\b", re.I)


def plausible(title: str) -> bool:
    words = title.lower().split()
    return (
        0 < len(words) <= MAX_TITLE_WORDS
        and not NOT_A_TITLE & set(words)
        and not _CLAUSE.search(title)
        and not any(ch.isdigit() for ch in title)
    )


async def plan(fp: FastPath, text: str, channel: str, chat_id: str) -> Plan | None:
    from ..calendar_g.client import Event
    from ..tools.calendar import _describe
    from .service import Plan, guess_lang

    ch = fp.channels.get(channel)
    if ch is None or getattr(ch, "send_actions", None) is None or "\n" in text.strip():
        return None
    d = parse_event(text, fp.now())
    if d is None or d.at is None or d.ambiguous_time or not plausible(d.title):
        return None
    start = datetime.combine(d.day, d.at, fp.calendar.tz)
    if start < fp.now().astimezone(fp.calendar.tz):
        return None
    payload: dict[str, Any] = {
        "title": d.title,
        "start": d.start_text(),
        "channel": channel,
        "chat_id": chat_id,
    }

    async def run() -> str | OutgoingMessage:
        preview = Event("", "", "", d.title, start, start + timedelta(hours=1))
        actions = durable_choices(
            {
                "Yes": ("calendar.quick_add", payload),
                "No": ("calendar.quick_no", {"chat_id": chat_id, "channel": channel}),
            },
            ttl=CONFIRM_TTL,
        )
        await send_with_actions(ch, chat_id, f"Calendar: Add {_describe(preview)}?", actions, once=True)
        return ""  # the card is the answer

    return Plan("calendar", guess_lang(text), ("calendar", d.title.lower(), payload["start"]), run)


def register(fp: FastPath) -> None:
    """The durable Yes / No handlers (core/actions.py), bound to this fast path's calendar and channels."""

    async def say(p: dict[str, Any], text: str) -> None:
        ch = fp.channels.get(str(p.get("channel", "")))
        if ch is not None and p.get("chat_id"):
            await ch.send(OutgoingMessage(str(p["chat_id"]), text))

    async def yes(p: dict[str, Any]) -> None:
        from ..tools.calendar import calendar_add

        out = await calendar_add(
            fp.calendar, {"title": p["title"], "start": p["start"], "confirm": True}, None
        )
        await say(p, f"⚡ {out}" if out.startswith("Error") else f"⚡ Added: {p['title']} ({p['start']}).")

    async def no(p: dict[str, Any]) -> None:
        await say(p, "⚡ Okay, not added.")

    register_action("calendar.quick_add", yes)
    register_action("calendar.quick_no", no)
