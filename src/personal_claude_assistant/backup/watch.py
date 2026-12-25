"""Startup smoke test (quiet line only on failure) and the disk-space watch."""

from __future__ import annotations

import asyncio
import logging
import shutil
import sqlite3
import time
from collections.abc import Awaitable, Callable
from pathlib import Path

log = logging.getLogger("assistant")

Check = Callable[[], Awaitable[str | None]]
"""Returns None when fine (or skipped), else a short failure text."""
Say = Callable[[str, str], Awaitable[None]]
"""(text, kind) -> post one notice."""
GB = 1024**3


async def run_smoke(checks: dict[str, Check]) -> list[str]:
    """Run every check; returns "name: problem" for the failures (a raising check is a failure)."""
    bad = []
    for name, fn in checks.items():
        try:
            if problem := await asyncio.wait_for(fn(), 15):
                bad.append(f"{name}: {problem}")
        except Exception as e:  # noqa: BLE001
            bad.append(f"{name}: {type(e).__name__}")
    return bad


def db_check(path: Path) -> Check:
    async def check() -> str | None:
        def open_db() -> None:
            con = sqlite3.connect(path)
            try:
                con.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchall()
            finally:
                con.close()

        await asyncio.to_thread(open_db)
        return None

    return check


def http_check(url: str, get: Callable[[str], Awaitable[int]]) -> Check:
    async def check() -> str | None:
        code = await get(url)
        return None if code == 200 else f"HTTP {code}"

    return check


async def httpx_status(url: str) -> int:
    import httpx

    async with httpx.AsyncClient(timeout=8) as c:
        return (await c.get(url)).status_code


async def smoke(checks: dict[str, Check], say: Say) -> list[str]:
    bad = await run_smoke(checks)
    if bad:
        log.warning("start check failed: %s", "; ".join(bad))  # `jarvis-instances update` reads it
        await say("Start check: " + "; ".join(bad), "report")
    else:
        log.info("start check ok (%s)", ", ".join(checks))
    return bad


class DiskWatch:
    def __init__(
        self,
        path: Path,
        min_gb: float,
        say: Say,
        every_s: float = 12 * 3600,
        usage: Callable[[Path], int] = lambda p: shutil.disk_usage(p).free,
        clock: Callable[[], float] = time.time,
        on_low: Callable[[], Awaitable[None]] | None = None,
    ) -> None:
        self.path, self.min_gb, self.say, self.every_s, self.usage, self.clock = (
            path,
            min_gb,
            say,
            every_s,
            usage,
            clock,
        )
        self.on_low = on_low
        """Called when the alert is posted (the disk tidy hooks in here)."""
        self.last_alert: float | None = None

    async def check(self) -> bool:
        """True when an alert was posted."""
        free = self.usage(self.path)
        if free >= self.min_gb * GB or (
            self.last_alert is not None and self.clock() - self.last_alert < self.every_s
        ):
            return False
        self.last_alert = self.clock()
        await self.say(f"Low disk space: {free / GB:.1f} GB free (limit {self.min_gb:g} GB)", "safety")
        if self.on_low is not None:
            try:
                await self.on_low()
            except Exception:  # noqa: BLE001
                log.exception("disk watch: low-space hook failed")
        return True
