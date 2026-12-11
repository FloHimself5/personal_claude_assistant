"""Restart a crashed feature loop (automation A33).

`supervise` runs a background task (a `Feature.background()` entry) and, when it dies with an exception,
logs it and starts it again after a back-off (1, 5, 15 minutes). At most 3 restarts per hour: the next
crash stops the loop for good and raises a notice to the admin. A loop that returns normally is done (no
restart); cancellation (shutdown) passes through. Each restart is recorded in the "Jarvis did" log as the
silent kind ``system.loop_restart`` when the autonomy service is on (and the kill switch is off: then the
loop stays down and the notice says so)."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any

from .autonomy import ActionKind, register_kind

log = logging.getLogger(__name__)

BACKOFF = (60.0, 300.0, 900.0)
MAX_PER_HOUR = 3
KIND = "system.loop_restart"

register_kind(
    ActionKind(KIND, reversible=False, harmless=True, max_level="silent", default_level="silent",
               title="Restart a crashed feature loop")
)  # fmt: skip

Notify = Callable[[str], Awaitable[Any]]


async def supervise(
    name: str,
    factory: Callable[[], Awaitable[None]],
    stop: asyncio.Event,
    *,
    service: Callable[[], Any] | None = None,
    alert: Notify | None = None,
    clock: Callable[[], float] = time.monotonic,
    backoff: tuple[float, ...] = BACKOFF,
) -> None:
    """Run `factory()` until it returns, `stop` is set, or it crashed too often."""
    crashes: list[float] = []
    while not stop.is_set():
        try:
            await factory()
            return
        except asyncio.CancelledError:
            raise
        except Exception as e:
            now = clock()
            crashes = [t for t in crashes if now - t < 3600] + [now]
            log.exception("background task %s crashed (%d in the last hour)", name, len(crashes))
            why = type(e).__name__
        if stop.is_set():
            return
        svc = service() if service else None
        if len(crashes) > MAX_PER_HOUR:
            await _alert(alert, f"Background task {name} keeps crashing ({why}); stopped until restart.")
            return
        if svc is not None and not await svc.note(KIND, f"Restarted {name} after a crash", source=name):
            await _alert(alert, f"Background task {name} crashed ({why}); not restarted (autonomy paused).")
            return
        delay = backoff[min(len(crashes), len(backoff)) - 1]
        log.info("background task %s: restart in %.0fs", name, delay)
        try:
            await asyncio.wait_for(stop.wait(), delay)
            return  # stopping
        except TimeoutError:
            pass


async def _alert(alert: Notify | None, text: str) -> None:
    log.warning(text)
    if alert is None:
        return
    try:
        await alert(text)
    except Exception:
        log.exception("supervise: notice not sent")
