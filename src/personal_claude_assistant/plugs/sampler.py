"""Background sampler: polls every plug each `readings_interval_seconds` and stores one row per plug."""

from __future__ import annotations

import asyncio
import contextlib
import logging

from ..core.feature import BackgroundTask
from .readings import ReadingsStore
from .rules import PlugRules
from .service import PlugService

log = logging.getLogger(__name__)


async def sample_once(svc: PlugService, store: ReadingsStore | None, rules: PlugRules | None = None) -> int:
    n = 0
    for name in svc.devices:
        try:
            st = await svc.status(name)
            if store:
                store.add(st)
            if rules:
                await rules.observe(st)
            n += 1
        except Exception:  # one bad plug must not stop the others
            log.exception("plug reading failed for %s", name)
    return n


def make_runner(
    svc: PlugService, store: ReadingsStore | None, interval: float, rules: PlugRules | None = None
) -> BackgroundTask:
    async def run(stop: asyncio.Event) -> None:
        while not stop.is_set():
            await sample_once(svc, store, rules)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), interval)

    return run


def make_rules_runner(svc: PlugService, rules: PlugRules, interval: float) -> BackgroundTask:
    """Fast loop for the plugs that drive lights: only those plugs are polled, nothing is stored."""
    names = sorted({r.plug for r in rules.rules})

    async def run(stop: asyncio.Event) -> None:
        while not stop.is_set():
            for name in names:
                try:
                    await rules.observe(await svc.status(name))
                except Exception:  # an unreachable plug must not stop the loop
                    log.debug("plug rule poll failed for %s", name, exc_info=True)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), interval)

    return run
