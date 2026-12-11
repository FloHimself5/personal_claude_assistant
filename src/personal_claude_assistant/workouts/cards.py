# ruff: noqa: E501
"""The confirm card after a logged entry ("Bench press 3×8 · 60 kg", PR badge) with a durable Undo button.

Undo is a durable action (core/actions.py, kind ``workouts.undo``): the payload holds the set ids, so the
button still works after a restart. Logs never contain weights; only the card does."""

from __future__ import annotations

import logging
from typing import Any

from ..core.actions import durable_choices, register_action
from ..core.interfaces import Card, CardButton, Channel, OutgoingMessage, send_with_actions
from .service import Logged, WorkoutService, describe_sets

log = logging.getLogger(__name__)

PR_LABEL = {
    "en": {"weight": "heaviest", "e1rm": "best est. 1RM", "reps": "most reps", "time": "longest", "distance": "longest"},
    "de": {"weight": "schwerstes", "e1rm": "bestes 1RM", "reps": "meiste Wdh.", "time": "längste", "distance": "weiteste"},
}  # fmt: skip


def pr_text(logged: Logged, lang: str = "en") -> str:
    kinds = list(dict.fromkeys(k for ks in logged.prs.values() for k in ks))
    if not kinds:
        return ""
    labels = PR_LABEL["de" if lang == "de" else "en"]
    return "◆ PR: " + ", ".join(labels.get(k, k) for k in kinds)


def log_text(logged: Logged, unit: str, lang: str = "en") -> str:
    name = logged.exercise.name(lang)
    line = f"{name} {describe_sets(logged.sets, unit)}"
    if pr := pr_text(logged, lang):
        line += f" {pr}"
    return line


def log_card(logged: Logged, unit: str, lang: str = "en") -> tuple[str, Card]:
    de = lang == "de"
    head = log_text(logged, unit, lang)
    sub = (
        ("Training gestartet" if de else "Workout started")
        if logged.started
        else (
            f"Training seit {logged.workout.started_at[11:16]}"
            if de
            else f"Workout since {logged.workout.started_at[11:16]}"
        )
    )
    card = Card(
        title=f"{logged.exercise.name(lang)} {describe_sets(logged.sets, unit)}",
        subtitle=sub,
        accent="ok",
        chip=pr_text(logged, lang),
        buttons=[CardButton("Rückgängig" if de else "Undo", "undo")],
        footer="Gespeichert" if de else "Saved",
    )
    return f"🏋 {head} ({'gespeichert' if de else 'saved'})", card


def register_undo(svc: WorkoutService, channels: dict[str, Channel]) -> None:
    async def undo(p: dict[str, Any]) -> None:
        n = svc.undo([int(i) for i in p.get("set_ids", [])])
        ch = channels.get(str(p.get("channel", "")))
        if ch is not None and p.get("chat_id"):
            de = p.get("lang") == "de"
            text = f"Entfernt ({n} Sätze)." if de else f"Removed ({n} set{'s' if n != 1 else ''})."
            await ch.send(OutgoingMessage(str(p["chat_id"]), f"🏋 {text}"))

    register_action("workouts.undo", undo)


async def post_log_card(
    channel: Channel | None, chat_id: str, logged: Logged, unit: str, lang: str = "en"
) -> str:
    """Post the card with Undo; returns the plain text (also when the channel has no buttons)."""
    text, card = log_card(logged, unit, lang)
    if channel is None or not chat_id:
        return text
    payload = {
        "set_ids": [s.id for s in logged.sets],
        "channel": getattr(channel, "name", ""),
        "chat_id": chat_id,
        "lang": lang,
    }
    actions = durable_choices({"undo": ("workouts.undo", payload)})
    try:
        await send_with_actions(channel, chat_id, text, actions, card=card, once=True, importance="low")
    except Exception:  # noqa: BLE001 - the sets are saved; the card is a bonus
        log.exception("workouts: could not post the card")
    return text
