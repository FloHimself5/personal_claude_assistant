"""Tailscale on the Mac: is the backend running and does `tailscale serve` expose the dashboard port?

All subprocess calls go through a `Runner` (argument lists, timeouts, never a shell) so tests use fakes.
"""

from __future__ import annotations

import asyncio
import json
import logging
import sys
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

log = logging.getLogger(__name__)

OPEN = "/usr/bin/open"


class Runner(Protocol):
    async def __call__(self, args: list[str], timeout: float) -> tuple[int, str]:
        """Runs `args` (no shell); returns (exit code, stdout). Raises on timeout / missing binary."""
        ...


async def run_exec(args: list[str], timeout: float) -> tuple[int, str]:
    proc = await asyncio.create_subprocess_exec(
        *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout)
    except TimeoutError:
        proc.kill()
        await proc.wait()
        raise
    return proc.returncode or 0, out.decode(errors="replace")


@dataclass(frozen=True)
class TsStatus:
    supported: bool
    """False: not macOS or the app/CLI is missing (checks are skipped)."""
    running: bool = False
    serving: bool = False
    detail: str = ""
    repaired: tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        return not self.supported or (self.running and self.serving)


def backend_state(text: str) -> str:
    """`BackendState` from `tailscale status --json` ("" when unparsable)."""
    try:
        data = json.loads(text)
    except ValueError:
        return ""
    return str(data.get("BackendState", "")) if isinstance(data, dict) else ""


def serves_port(text: str, port: int) -> bool:
    """True when `tailscale serve status --json` (or its text form) proxies to local `port`."""
    try:
        data: Any = json.loads(text)
    except ValueError:
        return f":{port}" in text and ("proxy" in text.lower() or "http" in text)
    if not isinstance(data, dict):
        return False
    for site in (data.get("Web") or {}).values():
        for handler in ((site or {}).get("Handlers") or {}).values():
            target = str((handler or {}).get("Proxy", ""))
            if target.rstrip("/").endswith(f":{port}"):
                return True
    for tcp in (data.get("TCP") or {}).values():  # plain TCP forward
        if str((tcp or {}).get("TCPForward", "")).endswith(f":{port}"):
            return True
    return False


class Tailscale:
    def __init__(
        self,
        cli: Path,
        port: int,
        *,
        manage_serve: bool = True,
        https_port: int | None = None,
        start_wait_seconds: float = 30,
        runner: Runner = run_exec,
        platform: str = sys.platform,
        exists: Callable[[Path], bool] = Path.exists,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        poll_seconds: float = 3,
        timeout: float = 15,
        probe: Callable[[], Awaitable[bool]] | None = None,
    ) -> None:
        self.cli, self.port, self.manage_serve = cli, port, manage_serve
        # None/443: plain `serve --bg <port>` (HTTPS 443); else `--https=<n>` so instances don't collide.
        self.https_port = https_port
        # End-to-end check (dashboard reachable via its Tailscale URL). Preferred over the CLI, which can fail
        # when called from a background service even though Tailscale itself works.
        self.probe = probe
        self.start_wait_seconds, self.poll_seconds, self.timeout = start_wait_seconds, poll_seconds, timeout
        self.run, self.platform, self.exists, self.sleep = runner, platform, exists, sleep

    def serve_command(self) -> list[str]:
        extra = [f"--https={self.https_port}"] if self.https_port not in (None, 443) else []
        return [str(self.cli), "serve", "--bg", *extra, str(self.port)]

    @property
    def supported(self) -> bool:
        return self.platform == "darwin" and self.exists(self.cli)

    async def _state(self) -> str:
        try:
            _rc, out = await self.run([str(self.cli), "status", "--json"], self.timeout)
        except (OSError, TimeoutError) as e:
            log.debug("tailscale status failed: %s", type(e).__name__)
            return ""
        return backend_state(out)

    async def _serving(self) -> bool:
        try:
            _rc, out = await self.run([str(self.cli), "serve", "status", "--json"], self.timeout)
        except (OSError, TimeoutError):
            return False
        return serves_port(out, self.port)

    async def _reachable(self) -> bool:
        if self.probe is None:
            return False
        try:
            return await self.probe()
        except Exception as e:  # noqa: BLE001 - a failed probe just means "check the CLI"
            log.debug("tailscale probe failed: %s", type(e).__name__)
            return False

    async def status(self) -> TsStatus:
        """Read-only check (doctor)."""
        if await self._reachable():
            return TsStatus(True, running=True, serving=True, detail="dashboard reachable via Tailscale")
        if not self.supported:
            return TsStatus(False, detail="not macOS or Tailscale app missing")
        state = await self._state()
        if state != "Running":
            return TsStatus(True, detail=f"backend {state or 'not reachable'}")
        if not await self._serving():
            return TsStatus(True, running=True, detail=f"serve does not expose port {self.port}")
        return TsStatus(True, running=True, serving=True, detail=f"running, serving port {self.port}")

    async def ensure(self) -> TsStatus:
        """Check, and repair when needed: start the app (wait up to start_wait_seconds), re-add serve."""
        if await self._reachable() or not self.supported:
            return await self.status()
        repaired: list[str] = []
        state = await self._state()
        if state != "Running":
            log.info("tailscale backend %s: opening the app", state or "not reachable")
            try:
                await self.run([OPEN, "-a", "Tailscale"], self.timeout)
                repaired.append("started app")
            except (OSError, TimeoutError) as e:
                log.warning("could not open Tailscale: %s", type(e).__name__)
            waited = 0.0
            while waited < self.start_wait_seconds:
                await self.sleep(self.poll_seconds)
                waited += self.poll_seconds
                if (state := await self._state()) == "Running":
                    break
            if state != "Running":
                return TsStatus(
                    True,
                    detail=f"backend {state or 'not reachable'} after starting the app",
                    repaired=tuple(repaired),
                )
        if not await self._serving():
            if not self.manage_serve:
                return TsStatus(
                    True,
                    running=True,
                    detail=f"serve does not expose port {self.port}",
                    repaired=tuple(repaired),
                )
            log.info("tailscale serve missing for port %d: re-adding", self.port)
            try:
                await self.run(self.serve_command(), self.timeout)
                repaired.append(" ".join(self.serve_command()[1:]))
            except (OSError, TimeoutError) as e:
                log.warning("tailscale serve failed: %s", type(e).__name__)
            if not await self._serving():
                return TsStatus(
                    True,
                    running=True,
                    detail=f"serve still not exposing port {self.port}",
                    repaired=tuple(repaired),
                )
        return TsStatus(
            True,
            running=True,
            serving=True,
            detail=f"running, serving port {self.port}",
            repaired=tuple(repaired),
        )
