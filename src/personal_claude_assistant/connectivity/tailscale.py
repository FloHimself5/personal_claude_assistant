"""Tailscale on the Mac: is the backend running and does `tailscale serve` expose the dashboard port?

All subprocess calls go through a `Runner` (argument lists, timeouts, never a shell) so tests use fakes.
"""

from __future__ import annotations

import asyncio
import json
import logging
import shutil
import sys
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urlsplit

log = logging.getLogger(__name__)

OPEN = "/usr/bin/open"
NOT_ENABLED = "not enabled on your tailnet"
SERVE_TIMEOUT = 10.0
SERVE_BACKOFF_SECONDS = 6 * 3600
BACKOFF_KEY = "connectivity:serve_backoff"  # epoch seconds of the last blocked serve repair


class Runner(Protocol):
    async def __call__(self, args: list[str], timeout: float) -> tuple[int, str]:
        """Runs `args` (no shell); returns (exit code, stdout). Raises on timeout / missing binary."""
        ...


async def run_exec(args: list[str], timeout: float) -> tuple[int, str]:
    # stdin closed: a CLI that waits for input (e.g. "enable serve" prompts) must not block.
    proc = await asyncio.create_subprocess_exec(
        *args,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout)
    except TimeoutError:
        proc.kill()
        await proc.wait()
        raise
    rc = proc.returncode or 0
    text, etext = out.decode(errors="replace"), err.decode(errors="replace")
    # stderr only on failure (or the serve-not-enabled notice) so JSON output stays parsable.
    if rc != 0 or NOT_ENABLED in etext.lower():
        text = f"{text}\n{etext}" if text else etext
    return rc, text


@dataclass(frozen=True)
class TsStatus:
    supported: bool
    """False: not macOS or the app/CLI is missing (checks are skipped)."""
    running: bool = False
    serving: bool = False
    detail: str = ""
    repaired: tuple[str, ...] = ()
    wrong_tailnet: bool = False
    """Logged into a different tailnet than dashboard.public_url points at (no repair attempted)."""

    @property
    def ok(self) -> bool:
        return not self.supported or (self.running and self.serving and not self.wrong_tailnet)


def find_cli(
    configured: Path,
    *,
    which: Callable[[str], str | None] = shutil.which,
    exists: Callable[[Path], bool] = Path.exists,
    home: Path | None = None,
) -> Path:
    """The Tailscale CLI: the configured path if it exists, else ``tailscale`` on PATH, else
    ``~/.local/bin/tailscale`` (Linux user install); the configured path when nothing is found."""
    if exists(configured):
        return configured
    if found := which("tailscale"):
        return Path(found)
    local = (home or Path.home()) / ".local" / "bin" / "tailscale"
    return local if exists(local) else configured


def _status_json(text: str) -> dict:
    try:
        data = json.loads(text)
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def backend_state(text: str) -> str:
    """`BackendState` from `tailscale status --json` ("" when unparsable)."""
    return str(_status_json(text).get("BackendState", ""))


def _suffix_of(host: str) -> str:
    """ "host.tailnet.ts.net." → "tailnet.ts.net" ("" when there is no domain part)."""
    host = host.strip().rstrip(".").lower()
    return host.split(".", 1)[1] if "." in host else ""


def tailnet_suffix(text: str) -> str:
    """MagicDNS suffix of the current tailnet from `tailscale status --json` ("" when unknown)."""
    data = _status_json(text)
    suffix = str((data.get("CurrentTailnet") or {}).get("MagicDNSSuffix") or "").strip().rstrip(".").lower()
    if suffix:
        return suffix
    return _suffix_of(str((data.get("Self") or {}).get("DNSName") or ""))


def expected_suffix(public_url: str) -> str:
    """Tailnet suffix the dashboard URL lives on; "" for non-https / non-*.ts.net URLs (check skipped)."""
    try:
        parts = urlsplit(public_url.strip())
    except ValueError:
        return ""
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or not host.endswith(".ts.net"):
        return ""
    return _suffix_of(host)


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
        public_url: str = "",
        kv: Any = None,  # board.store.KvStore (get/set) for the serve backoff; None: in memory
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.cli, self.port, self.manage_serve = cli, port, manage_serve
        # None/443: plain `serve --bg <port>` (HTTPS 443); else `--https=<n>` so instances don't collide.
        self.https_port = https_port
        # End-to-end check (dashboard reachable via its Tailscale URL). Preferred over the CLI, which can fail
        # when called from a background service even though Tailscale itself works.
        self.probe = probe
        self.start_wait_seconds, self.poll_seconds, self.timeout = start_wait_seconds, poll_seconds, timeout
        self.run, self.platform, self.exists, self.sleep = runner, platform, exists, sleep
        self.public_url, self.kv, self.clock = public_url, kv, clock
        self._backoff_at = 0.0
        self._backoff_detail = ""

    def serve_command(self) -> list[str]:
        extra = [f"--https={self.https_port}"] if self.https_port not in (None, 443) else []
        return [str(self.cli), "serve", "--bg", *extra, str(self.port)]

    @property
    def supported(self) -> bool:
        """macOS (the app's CLI) and Linux (``tailscale`` with operator rights for the service user)."""
        return (self.platform == "darwin" or self.platform.startswith("linux")) and self.exists(self.cli)

    async def _status_text(self) -> str:
        try:
            _rc, out = await self.run([str(self.cli), "status", "--json"], self.timeout)
        except (OSError, TimeoutError) as e:
            log.debug("tailscale status failed: %s", type(e).__name__)
            return ""
        return out

    async def _state(self) -> str:
        return backend_state(await self._status_text())

    def _wrong_tailnet(self, status_text: str) -> str:
        """Detail when logged into another tailnet than public_url's; "" when fine or unknown."""
        expected = expected_suffix(self.public_url)
        current = tailnet_suffix(status_text)
        if not expected or not current or expected == current:
            return ""
        return f"Tailscale is logged into another tailnet ({current}), expected {expected}"

    async def _tailnet_check(self) -> TsStatus | None:
        detail = self._wrong_tailnet(await self._status_text())
        if not detail:
            return None
        return TsStatus(True, running=True, detail=detail, wrong_tailnet=True)

    # --- serve backoff (a tailnet without serve enabled answers with a prompt / GUI popup) ----------

    def _last_block(self) -> float:
        if self.kv is not None:
            try:
                return float(self.kv.get(BACKOFF_KEY) or 0)
            except (ValueError, TypeError):
                return 0.0
        return self._backoff_at

    def _set_block(self, now: float, detail: str) -> None:
        self._backoff_at, self._backoff_detail = now, detail
        if self.kv is not None:
            self.kv.set(BACKOFF_KEY, str(now))

    def _backing_off(self) -> bool:
        last = self._last_block()
        return last > 0 and self.clock() - last < SERVE_BACKOFF_SECONDS

    async def _serve_repair(self) -> tuple[bool, str]:
        """Runs `serve --bg`; returns (command ran, blocked detail or "")."""
        try:
            _rc, out = await self.run(self.serve_command(), min(self.timeout, SERVE_TIMEOUT))
        except TimeoutError:
            detail = "tailscale serve timed out (serve probably not enabled on this tailnet)"
        except OSError as e:
            log.warning("tailscale serve failed: %s", type(e).__name__)
            return False, ""
        else:
            if NOT_ENABLED not in out.lower():
                return True, ""
            detail = "Serve is not enabled on this tailnet (enable it in the Tailscale admin console)"
        log.warning("%s: no serve repairs for %d h", detail, SERVE_BACKOFF_SECONDS // 3600)
        self._set_block(self.clock(), detail)
        return False, detail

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
            return TsStatus(False, detail="unsupported OS or Tailscale CLI missing")
        state = await self._state()
        if state != "Running":
            return TsStatus(True, detail=f"backend {state or 'not reachable'}")
        if wrong := await self._tailnet_check():
            return wrong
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
            if self.platform != "darwin":  # Linux: tailscaled is a system service we can't start
                return TsStatus(True, detail=f"backend {state or 'not reachable'} (start tailscaled)")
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
        if wrong := await self._tailnet_check():
            return replace(wrong, repaired=tuple(repaired))
        if not await self._serving():
            if not self.manage_serve:
                return TsStatus(
                    True,
                    running=True,
                    detail=f"serve does not expose port {self.port}",
                    repaired=tuple(repaired),
                )
            if self._backing_off():
                why = self._backoff_detail or "last serve repair was blocked"
                return TsStatus(
                    True,
                    running=True,
                    detail=f"serve does not expose port {self.port}; repair paused ({why})",
                    repaired=tuple(repaired),
                )
            log.info("tailscale serve missing for port %d: re-adding", self.port)
            ran, blocked = await self._serve_repair()
            if blocked:
                return TsStatus(True, running=True, detail=blocked, repaired=tuple(repaired))
            if ran:
                repaired.append(" ".join(self.serve_command()[1:]))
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
