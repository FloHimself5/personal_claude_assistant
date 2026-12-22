"""Daily self-check: posts only new failures (once, until recovered) and recoveries. No model calls."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from collections.abc import Awaitable, Callable, Mapping
from datetime import datetime, tzinfo
from typing import Any

from ..config import DoctorConfig
from .checks import Check, CheckFn, run_all

log = logging.getLogger(__name__)

FAILING_KEY = "doctor:failing"
LAST_KEY = "doctor:last"
DAY_KEY = "doctor:last_day"

SYSTEM_CHECKS = frozenset(
    {"Claude", "Models", "Credits", "Errors", "Tailscale", "Platform", "Disk", "Discord"}
)
"""The machine's and the admin's checks; on a user instance they go to the admin, and the user's /doctor
shows only the other ones (their own connections)."""


def is_system_check(name: str) -> bool:
    return name in SYSTEM_CHECKS or name.startswith(("MCP ", "Backup"))


def failure_line(c: Check) -> str:
    return f"⚠️ Self-check: {c.name} — {c.detail}" + (f" → {c.fix_hint}" if c.fix_hint else "")


class DoctorService:
    def __init__(
        self,
        checks: Mapping[str, CheckFn],
        kv: Any,  # board.store.KvStore (get/set)
        send: Callable[[str], Awaitable[None]] | None,
        cfg: DoctorConfig,
        tz: tzinfo | None = None,
    ) -> None:
        self.checks = dict(checks)
        self.kv = kv
        self.send = send
        self.cfg = cfg
        self.tz = tz
        self.send_system: Callable[[str], Awaitable[None]] | None = None
        """User instance: posts system-check failures/recoveries to the admin (else all go to `send`)."""
        self._lock = asyncio.Lock()

    async def run_now(self) -> list[Check]:
        """Runs all checks (concurrently, each with a timeout) and stores the results for the dashboard."""
        async with self._lock:
            results = await run_all(self.checks, self.cfg.timeout_seconds)
        payload = {"at": datetime.now().astimezone().isoformat(timespec="seconds")}
        self.kv.set(LAST_KEY, json.dumps({**payload, "checks": [c.as_dict() for c in results]}))
        return results

    def diff(self, results: list[Check]) -> list[str]:
        """Messages for new failures and recoveries; updates the persisted failing set."""
        return [line for _, line in self._diff(results)]

    def _diff(self, results: list[Check]) -> list[tuple[str, str]]:
        try:
            failing: dict[str, str] = json.loads(self.kv.get(FAILING_KEY) or "{}")
        except ValueError:
            failing = {}
        out: list[tuple[str, str]] = []
        for c in results:
            if not c.ok and c.name not in failing:
                out.append((c.name, failure_line(c)))
                failing[c.name] = c.detail
            elif c.ok and c.name in failing:
                out.append((c.name, f"✓ {c.name} works again"))
                del failing[c.name]
        self.kv.set(FAILING_KEY, json.dumps(failing))
        return out

    async def report(self) -> list[str]:
        """Runs the checks and posts failures/recoveries (deduped) to the main channel; with
        `send_system`, the system checks' lines go there instead."""
        pairs = self._diff(await self.run_now())
        lines = [line for _, line in pairs]
        own, system = lines, []
        if self.send_system is not None:
            own = [line for name, line in pairs if not is_system_check(name)]
            system = [line for name, line in pairs if is_system_check(name)]
        for send, part in ((self.send, own), (self.send_system, system)):
            if part and send is not None:
                try:
                    await send("\n".join(part))
                except Exception:
                    log.exception("could not post self-check result")
        return lines

    def _due(self, now: datetime) -> bool:
        h, m = self.cfg.time.split(":")
        return (now.hour, now.minute) >= (int(h), int(m)) and self.kv.get(DAY_KEY) != now.date().isoformat()

    async def tick(self, now: datetime | None = None) -> bool:
        now = now or datetime.now(self.tz)
        if not self._due(now):
            return False
        self.kv.set(DAY_KEY, now.date().isoformat())
        await self.report()
        return True

    async def run(self, stop: asyncio.Event, interval: float = 60) -> None:
        while not stop.is_set():
            try:
                await self.tick()
            except Exception:
                log.exception("self-check failed")
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), interval)

    # --- dashboard ----------------------------------------------------------------------------

    def last(self) -> dict[str, Any] | None:
        try:
            return json.loads(self.kv.get(LAST_KEY) or "null")
        except ValueError:
            return None

    def revision(self) -> str:
        return (self.last() or {}).get("at", "")


def format_results(results: list[Check]) -> str:
    """Compact ✓/✗ list for /doctor."""
    if not results:
        return "Self-check: nothing to check."
    bad = sum(not c.ok for c in results)
    head = f"**Self-check** — {len(results) - bad}/{len(results)} ok"
    lines = [head]
    for c in sorted(results, key=lambda c: (c.ok, c.name)):
        mark = "✓" if c.ok else "✗"
        hint = f" → {c.fix_hint}" if not c.ok and c.fix_hint else ""
        lines.append(f"{mark} {c.name} — {c.detail}{hint} ({c.seconds:.1f} s)")
    return "\n".join(lines)
