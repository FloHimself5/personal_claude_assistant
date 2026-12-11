"""H01: pair the Hue bridge from the app. The server finds the bridge (configured host, mDNS, Philips'
discovery) and polls `POST /api` with ``generateclientkey`` every 2 s for 30 s while the user presses the
bridge button; the credentials land where `smarthome` reads them."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import httpx

log = logging.getLogger(__name__)

Discover = Callable[[], Awaitable[str | None]]
Post = Callable[[str, dict[str, Any]], Awaitable[Any]]
"""(host, json body) -> the bridge's JSON answer."""
DEVICETYPE = "jarvis#phone"


async def http_post(
    host: str, body: dict[str, Any], transport: httpx.AsyncBaseTransport | None = None
) -> Any:
    async with httpx.AsyncClient(timeout=5, transport=transport) as c:
        r = await c.post(f"http://{host}/api", json=body)
        return r.json()


async def default_discover(host: str | None) -> str | None:
    if host:
        return host
    from ..smarthome.hue import discover_mdns, discover_nupnp

    return await discover_mdns() or await discover_nupnp()


class HuePairing:
    def __init__(
        self,
        credentials: Path,
        discover: Discover,
        post: Post = http_post,
        *,
        seconds: float = 30,
        poll: float = 2,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.credentials, self.discover, self.post = credentials, discover, post
        self.seconds, self.poll, self.sleep, self.clock = seconds, poll, sleep, clock
        self.state, self.host, self.error = "idle", None, ""
        self._deadline = 0.0
        self._task: asyncio.Task | None = None

    def status(self) -> dict[str, Any]:
        left = max(0.0, self._deadline - self.clock()) if self.state == "waiting_button" else 0.0
        out: dict[str, Any] = {"state": self.state, "seconds_left": round(left), "host": self.host}
        if self.error:
            out["error"] = self.error
        return out

    def paired(self) -> bool:
        from ..smarthome.hue import load_credentials

        return load_credentials(self.credentials) is not None

    async def start(self) -> dict[str, Any]:
        if self._task is None or self._task.done():
            self.state, self.error, self.host = "searching", "", None
            self._task = asyncio.create_task(self._run())
        return self.status()

    async def wait(self) -> None:
        if self._task is not None:
            await self._task

    async def close(self) -> None:
        if self._task is not None and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    async def _run(self) -> None:
        try:
            self.host = await self.discover()
            if not self.host:
                self.state, self.error = (
                    "failed",
                    "no Hue bridge found (same Wi-Fi? or set smarthome.hue.host)",
                )
                return
            self._deadline = self.clock() + self.seconds
            self.state = "waiting_button"
            while True:
                try:
                    answer = await self.post(self.host, {"devicetype": DEVICETYPE, "generateclientkey": True})
                except (httpx.HTTPError, ValueError) as e:
                    answer = None
                    self.error = f"bridge unreachable ({type(e).__name__})"
                creds = _success(answer)
                if creds is not None:
                    self._save(creds)
                    self.state, self.error = "paired", ""
                    return
                if self.clock() >= self._deadline:
                    self.state = "timeout"
                    self.error = self.error or "the bridge button was not pressed in time"
                    return
                await self.sleep(self.poll)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            log.exception("hue pairing failed")
            self.state, self.error = "failed", type(e).__name__

    def _save(self, creds: dict[str, str]) -> None:
        self.credentials.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.credentials, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(creds, f)
        os.chmod(self.credentials, 0o600)

    def forget(self) -> bool:
        self.state, self.error, self.host = "idle", "", None
        try:
            self.credentials.unlink()
            return True
        except OSError:
            return False


def _success(answer: Any) -> dict[str, str] | None:
    """[{"success": {"username", "clientkey"}}] -> credentials; [{"error": ...}] (link button) -> None."""
    if isinstance(answer, list):
        for item in answer:
            s = item.get("success") if isinstance(item, dict) else None
            if isinstance(s, dict) and s.get("username"):
                return {"username": str(s["username"]), "clientkey": str(s.get("clientkey") or "")}
    return None
