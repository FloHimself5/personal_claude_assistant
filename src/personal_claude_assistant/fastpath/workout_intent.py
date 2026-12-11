"""Fast-path intent "workouts": "bench 3x8 @ 60", "Kniebeuge 5×5 mit 80", "plank 3x60s", "bench +2.5".

Only a plain phrase whose words are exactly one known exercise (name or alias of this instance's library)
plus a clean set pattern is logged locally; the answer is the confirm card with a durable Undo. A question,
an unknown exercise, a second clause or a number the parser cannot place goes to Claude unchanged. Logs
record the intent and the outcome only, never the exercise or the weights."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ..core.interfaces import OutgoingMessage
from ..workouts.cards import post_log_card
from ..workouts.library import norm
from ..workouts.parse import parse

if TYPE_CHECKING:
    from .service import FastPath, Plan

MAX_LEN = 80


def plan(fp: FastPath, text: str, channel: str, chat_id: str) -> Plan | None:
    from .service import MARK, Plan, guess_lang

    svc = fp.workouts
    t = text.strip()
    if svc is None or not t or len(t) > MAX_LEN or "\n" in t or "?" in t:
        return None
    p = parse(t, svc.unit)
    if p is None or not p.exercise:
        return None
    ex = svc.find_exercise(p.exercise)
    if ex is None:
        return None
    active = svc.active()
    try:
        sets = svc.resolve_sets(ex, p.sets, p.plus_kg, p.plus_reps, active.id if active else None)
    except LookupError:
        return None  # "+2.5" with no earlier session: let Claude ask
    lang = "de" if guess_lang(t) == "de" or norm(p.exercise) == norm(ex.name_de) != norm(ex.name_en) else "en"
    ch = fp.channels.get(channel)

    async def run() -> str | OutgoingMessage:
        logged = svc.log_sets(ex, sets, source="fastpath")
        out = await post_log_card(ch, chat_id, logged, svc.unit, lang)
        if ch is not None and getattr(ch, "send_actions", None) is not None:
            return ""  # the card is the answer
        return f"{MARK} {out}"

    key = ("workouts", ex.id, tuple((s.weight_kg, s.reps, s.seconds, s.metres) for s in sets))
    return Plan("workouts", lang, key, run)
