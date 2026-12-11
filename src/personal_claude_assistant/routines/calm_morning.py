# ruff: noqa: E501
"""A27: a short night makes the morning calmer (autonomy kind ``routines.calm_morning``, default "silent").

When last night's sleep (health sync) is clearly short (`briefing.calm_sleep_hours`, default 5.5 h), the brief comes
`calm_delay_min` after the wake event instead of at once, is shorter (fewer lines, no goal question) and the notice
gate holds non-urgent notices until `calm_hold_until` (default 10:00; urgent kinds still pass; the held lines show
up in the brief's "while you slept" block). One line in the "Jarvis did" feed; undo lifts the hold. Level "off"
(or autonomy off) keeps the normal morning. Sleep numbers never leave the instance."""

from __future__ import annotations

import logging
from datetime import date
from typing import Any

from ..core.autonomy import ActionKind, register_kind

log = logging.getLogger(__name__)

KIND = "routines.calm_morning"
MIN_VALID_MIN = 60
"""Less sleep than this in the data is a partial sync (a nap), not a night."""


def last_night_sleep_min(health: Any, day: date) -> int | None:
    """Minutes slept in the night that ended on `day` (the app/Zepp sync); None when unknown."""
    if health is None:
        return None
    iso = day.isoformat()
    try:
        archive = getattr(health, "archive", None)
        if archive is not None:
            for r in archive.day_rows(iso, iso):
                if r.get("sleep_min"):
                    return int(r["sleep_min"])
        store = getattr(health, "store", None)
        if store is not None:
            got = store.get_range(iso, iso).get(iso)
            if got is not None and got[0].sleep_min:
                return int(got[0].sleep_min)
    except Exception:
        log.exception("calm morning: sleep data unavailable")
    return None


def is_short(minutes: int | None, hours: float) -> bool:
    return minutes is not None and MIN_VALID_MIN <= minutes < hours * 60


def hours_text(minutes: int) -> str:
    return f"{minutes // 60}h{minutes % 60:02d}"


def register(svc: Any) -> None:
    """Register the kind against this routine service (its notice gate)."""

    def do(p: dict[str, Any]) -> dict[str, Any]:
        gate = svc.base_ctx.extra.get("notifications")
        if gate is not None:
            gate.set_calm(svc.cfg.briefing.calm_hold_until)
        return {"undo": {}}

    def undo(p: dict[str, Any]) -> None:
        gate = svc.base_ctx.extra.get("notifications")
        if gate is not None:
            gate.set_calm(None)

    register_kind(
        ActionKind(
            KIND,
            reversible=True,
            max_level="silent",
            default_level="silent",
            title="Calmer morning after a short night",
            max_per_day=1,
        ),
        do=do,
        undo=undo,
    )
