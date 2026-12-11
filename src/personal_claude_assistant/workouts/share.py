"""Optional "share workout summaries with partner": after a finished workout, one line with this week's
session count goes to the other members of the ``messages`` share point. Counts only: never exercises,
weights, sets or times. Off by default; the phone switches it (`PUT /workouts/prefs`)."""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

from .service import OnFinish, WorkoutService
from .stats import week_start

log = logging.getLogger(__name__)


def summary_text(person: str, sessions: int) -> str:
    return f"🏋 {person}: {sessions} workout{'s' if sessions != 1 else ''} this week."


def partner_hook(
    svc: WorkoutService, open_store: Callable[[], Any], me: str, others: list[str], person: str
) -> OnFinish:
    """`open_store()` -> a messages.store.MessageStore (opened per send, closed after)."""

    async def hook(summary: dict[str, Any]) -> None:
        if not svc.share_partner or not others:
            return
        start = datetime.combine(week_start(svc.clock().date()), datetime.min.time())
        n = svc.count_between(start, start + timedelta(days=7))
        store = open_store()
        try:
            for other in others:
                store.add(me, other, summary_text(person, n))
        finally:
            store.close()
        log.info("workouts: summary shared with %d member(s)", len(others))

    return hook


def make_partner_hook(settings: Any, svc: WorkoutService) -> OnFinish | None:
    """The hook for a member of the messages share point, else None (nothing to share with)."""
    db = getattr(settings.messages, "db", None)
    if db is None or not settings.messages.enabled:
        return None
    from ..instances.shared import members
    from ..messages.store import MessageStore

    me = settings.base_dir.name
    others = [m for m in members("messages") if m != me]
    if not others:
        return None
    return partner_hook(
        svc, lambda: MessageStore(db), me, others, settings.instance.person or me.capitalize()
    )
