"""Background sampler: polls every plug each `readings_interval_seconds` and stores one row per plug."""

from __future__ import annotations

import asyncio
import contextlib
import logging

from ..core.feature import BackgroundTask
from .readings import ReadingsStore
from .service import PlugService

log = logging.getLogger(__name__)


async def sample_once(svc: PlugService, store: ReadingsStore) -> int:
    n = 0
    for name in svc.devices:
        try:
            store.add(await svc.status(name))
            n += 1
        except Exception:  # one bad plug must not stop the others
            log.exception("plug reading failed for %s", name)
    return n


def make_runner(svc: PlugService, store: ReadingsStore, interval: float) -> BackgroundTask:
    async def run(stop: asyncio.Event) -> None:
        while not stop.is_set():
            await sample_once(svc, store)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), interval)

    return run
