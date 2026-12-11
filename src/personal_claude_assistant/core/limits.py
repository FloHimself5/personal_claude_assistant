"""Shared-limit protection for several Jarvis on one Claude login (``docs/instances.md``).

``RunSlots``: a cross-process cap on simultaneous Claude runs. ``N`` slot files under
``<root>/shared/locks/``, each held with ``fcntl.flock`` while a run goes on; ``N`` is
``limits.max_concurrent_turns`` in ``<root>/limits.yaml`` (global, re-read on every acquire). Only active
for a managed instance (``JARVIS_HOME``); classic mode gets ``None`` and ``run_slot`` is a no-op.

``DailyBudget``: per-instance daily soft cap (``agent.daily_budget_usd``) on the cost recorded in
``usage_events`` since local midnight."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import yaml

from ..util.filelock import try_lock, unlock

log = logging.getLogger(__name__)

LIMITS_FILE = "limits.yaml"
DEFAULT_MAX_CONCURRENT = 2
WAIT_NOTICE_SECONDS = 20.0
POLL_SECONDS = 0.5
WAITING_TEXT = "Waiting for the other Jarvis to finish its turn…"

WaitCallback = Callable[[], Awaitable[None]]


def read_max_concurrent(root: Path) -> int:
    """``limits.max_concurrent_turns`` from ``<root>/limits.yaml`` (default 2, at least 1)."""
    try:
        raw = yaml.safe_load((root / LIMITS_FILE).read_text(encoding="utf-8")) or {}
    except FileNotFoundError:
        return DEFAULT_MAX_CONCURRENT
    except (OSError, yaml.YAMLError) as e:
        log.warning("cannot read %s: %s; using %d", root / LIMITS_FILE, e, DEFAULT_MAX_CONCURRENT)
        return DEFAULT_MAX_CONCURRENT
    limits = raw.get("limits") if isinstance(raw, dict) else None
    value = limits.get("max_concurrent_turns") if isinstance(limits, dict) else None
    try:
        return max(1, int(value)) if value is not None else DEFAULT_MAX_CONCURRENT
    except (TypeError, ValueError):
        return DEFAULT_MAX_CONCURRENT


class Slot:
    """One held slot file; ``release`` closes it (idempotent), which drops the flock."""

    def __init__(self, fd: int, index: int) -> None:
        self.fd: int | None = fd
        self.index = index

    def release(self) -> None:
        if self.fd is None:
            return
        fd, self.fd = self.fd, None
        unlock(fd)
        os.close(fd)


class Hold:
    """A run's claim on a slot; ``pause`` gives it back (e.g. while waiting for the user), ``resume``
    takes one again. The context manager releases whatever is held at the end."""

    def __init__(self, slots: RunSlots, slot: Slot, label: str) -> None:
        self.slots, self.slot, self.label = slots, slot, label

    def pause(self) -> None:
        if self.slot is not None:
            self.slot.release()
            self.slot = None

    async def resume(self) -> None:
        if self.slot is None:
            self.slot = await self.slots.acquire(label=self.label)

    def release(self) -> None:
        self.pause()


class RunSlots:
    def __init__(
        self,
        root: Path,
        *,
        max_concurrent: int | None = None,
        poll: float = POLL_SECONDS,
        wait_notice: float = WAIT_NOTICE_SECONDS,
    ) -> None:
        """max_concurrent: fixed limit (tests); None reads ``<root>/limits.yaml`` on every acquire."""
        self.root = Path(root)
        self.lock_dir = self.root / "shared" / "locks"
        self._fixed = max_concurrent
        self.poll = poll
        self.wait_notice = wait_notice

    @classmethod
    def for_instance(cls) -> RunSlots | None:
        """Slots under the Jarvis root when running as a managed instance, else None (no limit)."""
        from ..instances.home import active_home, jarvis_root

        return cls(jarvis_root()) if active_home() is not None else None

    def limit(self) -> int:
        return max(1, self._fixed) if self._fixed is not None else read_max_concurrent(self.root)

    def try_acquire(self) -> Slot | None:
        self.lock_dir.mkdir(parents=True, exist_ok=True)
        for i in range(self.limit()):
            fd = os.open(self.lock_dir / f"slot-{i}.lock", os.O_RDWR | os.O_CREAT, 0o644)
            if not try_lock(fd):
                os.close(fd)
                continue
            with contextlib.suppress(OSError, AttributeError):  # who holds it (no pwrite on Windows)
                os.ftruncate(fd, 0)
                os.pwrite(fd, f"{os.getpid()}\n".encode(), 0)
            return Slot(fd, i)
        return None

    async def acquire(self, on_wait: WaitCallback | None = None, label: str = "") -> Slot:
        """Wait (polling) for a free slot; after ``wait_notice`` seconds call ``on_wait`` once."""
        loop = asyncio.get_running_loop()
        start = loop.time()
        noticed = False
        while True:
            slot = self.try_acquire()
            if slot is not None:
                if noticed:
                    log.info("run slot %d free for %s after %.0fs", slot.index, label, loop.time() - start)
                return slot
            if not noticed and loop.time() - start >= self.wait_notice:
                noticed = True
                log.info("%s waits for a run slot (all %d busy in other runs)", label or "run", self.limit())
                if on_wait is not None:
                    try:
                        await on_wait()
                    except Exception:
                        log.exception("wait notice failed for %s", label)
            await asyncio.sleep(self.poll)

    @contextlib.asynccontextmanager
    async def hold(self, on_wait: WaitCallback | None = None, label: str = "") -> AsyncIterator[Hold]:
        h = Hold(self, await self.acquire(on_wait, label), label)
        try:
            yield h
        finally:
            h.release()


@contextlib.asynccontextmanager
async def run_slot(
    slots: RunSlots | None, on_wait: WaitCallback | None = None, label: str = ""
) -> AsyncIterator[Hold | None]:
    """Hold a slot for the block; a no-op (yields None) when ``slots`` is None."""
    if slots is None:
        yield None
        return
    async with slots.hold(on_wait, label) as h:
        yield h


class DailyBudget:
    """Soft cap on today's recorded cost (all sources) for this instance; resets at local midnight."""

    def __init__(
        self, usage_store: Any, cap_usd: float, now_fn: Callable[[], datetime] | None = None
    ) -> None:
        self.usage_store = usage_store
        self.cap_usd = cap_usd
        self._now = now_fn or (lambda: datetime.now().astimezone())
        self._noticed: set[tuple[str, str]] = set()

    @classmethod
    def create(cls, usage_store: Any, cap_usd: float | None) -> DailyBudget | None:
        return cls(usage_store, cap_usd) if usage_store is not None and cap_usd is not None else None

    def _midnight(self) -> datetime:
        return self._now().replace(hour=0, minute=0, second=0, microsecond=0)

    def spent(self) -> float:
        try:
            return float(self.usage_store.totals_since(self._midnight())["cost_usd"] or 0.0)
        except Exception:
            log.exception("cannot read today's usage")
            return 0.0

    def reached(self) -> bool:
        return self.spent() >= self.cap_usd

    def once(self, key: str) -> bool:
        """True the first time per local day for ``key`` (one notice per day)."""
        mark = (key, self._now().date().isoformat())
        if mark in self._noticed:
            return False
        self._noticed = {m for m in self._noticed if m[1] == mark[1]}
        self._noticed.add(mark)
        return True

    def notice(self) -> str:
        return (
            f"Daily budget for this Jarvis reached (${self.spent():.2f} of ${self.cap_usd:.2f}): "
            "no new tasks or scheduled model runs until midnight."
        )


RETRY_AFTER_LIMIT = timedelta(minutes=2)
RETRY_DEFAULT = timedelta(minutes=30)


def retry_delay(rate_limits: Any, now: datetime | None = None) -> timedelta:
    """How long to wait before retrying a failed night job: until the usage limit resets (+2 min)
    when RateLimitStore knows it, else 30 minutes."""
    now = now or datetime.now(UTC)
    until = None
    try:
        until = rate_limits.blocked_until(now) if rate_limits is not None else None
    except Exception:
        log.exception("could not read the rate limit reset time")
    return max(until - now, timedelta(0)) + RETRY_AFTER_LIMIT if until else RETRY_DEFAULT
