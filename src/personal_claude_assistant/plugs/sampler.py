"""Background sampler: polls every plug each `readings_interval_seconds` and stores one row per plug."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time

from ..core.feature import BackgroundTask
from .alerts import PlugAlerts
from .push import RELAXED_POLL_SECONDS, PlugPush
from .readings import ReadingsStore
from .rules import PlugRules
from .service import PlugService

log = logging.getLogger(__name__)


async def sample_once(
    svc: PlugService,
    store: ReadingsStore | None,
    rules: PlugRules | None = None,
    alerts: PlugAlerts | None = None,
) -> int:
    n = 0
    for name in svc.devices:
        if svc.quiet(name):
            continue  # it blinks on purpose: not history, and nothing to act on
        try:
            st = await svc.status(name)
            if store:
                store.add(st)
            if rules:
                await rules.observe(st)
            if alerts:
                await alerts.observe(st)
            n += 1
        except Exception:  # one bad plug must not stop the others
            log.exception("plug reading failed for %s", name)
    return n


def make_runner(
    svc: PlugService,
    store: ReadingsStore | None,
    interval: float,
    rules: PlugRules | None = None,
    alerts: PlugAlerts | None = None,
) -> BackgroundTask:
    async def run(stop: asyncio.Event) -> None:
        while not stop.is_set():
            await sample_once(svc, store, rules, alerts)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), interval)

    return run


def make_rules_runner(
    svc: PlugService,
    rules: PlugRules,
    interval: float,
    push: PlugPush | None = None,
    relaxed: float = RELAXED_POLL_SECONDS,
) -> BackgroundTask:
    """Fast loop for the plugs that drive lights: only those plugs are polled, nothing is stored.

    With websocket push, a plug that is live is only polled every `relaxed` seconds (fallback)."""
    names = sorted({r.plug for r in rules.rules})

    def live(name: str) -> bool:
        try:
            return push is not None and push.is_live(svc.resolve(name).name)
        except LookupError:
            return False

    async def run(stop: asyncio.Event) -> None:
        push_task = asyncio.create_task(push.run(stop)) if push and push.names else None
        last: dict[str, float] = {}
        try:
            while not stop.is_set():
                for name in names:
                    now = time.monotonic()
                    if live(name) and now - last.get(name, 0.0) < relaxed:
                        continue
                    last[name] = now
                    try:
                        if not svc.quiet(svc.resolve(name).name):  # blinking on purpose says nothing
                            await rules.observe(await svc.status(name))
                    except Exception:  # an unreachable plug must not stop the loop
                        log.debug("plug rule poll failed for %s", name, exc_info=True)
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(stop.wait(), interval)
        finally:
            if push_task:
                push_task.cancel()
                await asyncio.gather(push_task, return_exceptions=True)

    return run
