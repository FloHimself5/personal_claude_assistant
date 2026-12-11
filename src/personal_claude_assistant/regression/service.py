"""The weekly sweep: skip on high plan usage, run the request set as a dry run, diff, report on change."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .requests import Request, load_requests
from .runner import Probe, diff, load_previous, report_text, run_requests, save

log = logging.getLogger("assistant")

Post = Callable[[str], Awaitable[Any]]


class RegressionService:
    def __init__(
        self,
        cfg: Any,
        requests_file: Path,
        state_file: Path,
        probe: Probe,
        post: Post,
        usage_percent: Callable[[], float | None],
        *,
        role: str = "admin",
        now: Callable[[], datetime] = lambda: datetime.now().astimezone(),
    ) -> None:
        self.cfg, self.requests_file, self.state_file = cfg, requests_file, state_file
        self.probe, self.post, self.usage_percent, self.role, self.now = probe, post, usage_percent, role, now
        self.last_run: str = ""

    def requests(self) -> list[Request]:
        return load_requests(self.requests_file, self.role, self.cfg.max_requests)

    async def run_once(self, *, force: bool = False) -> str:
        """Returns a one-line status. Posts a card only when something changed or failed."""
        used = self.usage_percent()
        if not force and used is not None and used >= self.cfg.skip_above_percent:
            return f"skipped: plan usage {used:.0f}% is above {self.cfg.skip_above_percent:.0f}%"
        reqs = self.requests()
        if not reqs:
            return "no requests"
        outcomes = await run_requests(reqs, self.probe)
        changed, failed = diff(outcomes, load_previous(self.state_file))
        save(self.state_file, outcomes)
        self.last_run = self.now().isoformat(timespec="minutes")
        text = report_text(len(reqs), changed, failed)
        if text is None:
            return f"{len(reqs)} requests, no change"
        await self.post(text)
        return text

    def next_due(self, after: datetime) -> datetime:
        due = after.replace(hour=self.cfg.hour, minute=0, second=0, microsecond=0)
        due += timedelta(days=(self.cfg.weekday - due.weekday()) % 7)
        return due if due > after else due + timedelta(days=7)

    async def run(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            wait = (self.next_due(self.now()) - self.now()).total_seconds()
            try:
                await asyncio.wait_for(stop.wait(), max(wait, 1))
                return
            except TimeoutError:
                pass
            try:
                log.info("regression: %s", await self.run_once())
            except Exception:
                log.exception("regression sweep failed")
            await asyncio.sleep(60)  # never fire twice in the same minute
