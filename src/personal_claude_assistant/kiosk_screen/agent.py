"""Puts the parts together: proxy, server link, wake word listener. One process, no files shared with a server."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import secrets
import signal
from collections.abc import Callable
from pathlib import Path

import aiohttp

from ..kiosk.display import KioskDisplay
from ..kiosk.wake import Emit, WakeListener, unavailable_reason
from .config import ScreenConfig, read_token
from .link import Link
from .proxy import Proxy

log = logging.getLogger(__name__)

WAKE_RETRY = 300.0  # the model could not be loaded (no network at the first start): try again


def new_session() -> aiohttp.ClientSession:
    """No cookies, no compression (bodies pass through as they are), room for the page's streams."""
    return aiohttp.ClientSession(
        cookie_jar=aiohttp.DummyCookieJar(),
        connector=aiohttp.TCPConnector(limit=64),
        headers={"Accept-Encoding": "identity"},
    )


def make_listener(cfg: ScreenConfig, emit: Emit) -> WakeListener | None:
    if not cfg.wake_word.enabled:
        return None
    if (why := unavailable_reason(cfg.wake_word)) is not None:
        log.warning("wake word is off: %s", why)
        return None
    return WakeListener(cfg.wake_word, emit)


async def _listen(listener: WakeListener, stop: asyncio.Event) -> None:
    while not stop.is_set():
        await listener.run(stop)
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), WAKE_RETRY)


async def run(
    cfg: ScreenConfig,
    folder: Path,
    *,
    display: KioskDisplay | None = None,
    listener: Callable[[ScreenConfig, Emit], WakeListener | None] = make_listener,
) -> None:
    """Runs until SIGTERM/SIGINT. `display` and `listener` are replaceable for tests."""
    stop = asyncio.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        with contextlib.suppress(NotImplementedError, RuntimeError, ValueError):
            asyncio.get_running_loop().add_signal_handler(sig, stop.set)
    screen = secrets.token_hex(16)  # links page and agent (kiosk/screens.py); new at every start
    async with new_session() as session:
        link = Link(
            session,
            cfg.server,
            screen,
            lambda: read_token(folder),
            display or KioskDisplay(cfg.display_control),
        )
        runner = await Proxy(cfg, session, screen).start()
        log.info("kiosk page: %s", cfg.page)
        waiter = asyncio.create_task(stop.wait())
        tasks: list[asyncio.Task] = [asyncio.create_task(link.run())]
        if (wake := listener(cfg, link.wake)) is not None:
            tasks.append(asyncio.create_task(_listen(wake, stop)))
        try:
            done, _ = await asyncio.wait([waiter, *tasks], return_when=asyncio.FIRST_COMPLETED)
            for task in done - {waiter}:
                task.result()  # a part died: end the process, systemd starts it again
        finally:
            for task in (waiter, *tasks):
                task.cancel()
            await asyncio.gather(waiter, *tasks, return_exceptions=True)
            await link.close()
            await runner.cleanup()
