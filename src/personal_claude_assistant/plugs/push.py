"""Shelly Gen2+/Gen3 push: RPC over websocket (ws://<host>/rpc) feeds plug updates into PlugRules at once.

Partial NotifyStatus updates are merged into the last full status. Plugs with a password, Gen1 plugs and
`plugs.rules_push: false` stay on polling only. The websocket transport is injectable (tests use a fake).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from typing import Any, Protocol

from ..config import PlugDeviceConfig
from .rules import PlugRules
from .service import PlugService
from .shelly import PlugStatus

log = logging.getLogger(__name__)

RELAXED_POLL_SECONDS = 5.0  # fallback poll pace while the websocket is up


class WsConn(Protocol):
    async def send_json(self, data: dict[str, Any]) -> None: ...
    def __aiter__(self) -> AsyncIterator[dict[str, Any]]: ...


WsConnect = Callable[[str], AbstractAsyncContextManager[WsConn]]


class _AioConn:
    def __init__(self, ws: Any) -> None:
        self._ws = ws

    async def send_json(self, data: dict[str, Any]) -> None:
        await self._ws.send_json(data)

    async def __aiter__(self) -> AsyncIterator[dict[str, Any]]:
        async for msg in self._ws:
            try:
                frame = json.loads(msg.data)
            except (ValueError, TypeError):
                continue
            if isinstance(frame, dict):
                yield frame


@asynccontextmanager
async def aiohttp_connect(host: str) -> AsyncIterator[WsConn]:
    import aiohttp  # already installed (discord.py depends on it)

    timeout = aiohttp.ClientTimeout(total=None, sock_connect=5)
    async with (
        aiohttp.ClientSession(timeout=timeout) as session,
        session.ws_connect(f"ws://{host}/rpc", heartbeat=15) as ws,
    ):
        yield _AioConn(ws)


def merge_switch(base: dict[str, Any], sw: dict[str, Any]) -> dict[str, Any]:
    """Apply a (possibly partial) `switch:0` object onto a status dict (svc.status() shape)."""
    out = {**base, "reachable": True}
    out.pop("error", None)
    if "output" in sw:
        out["on"] = bool(sw["output"])
    for src, dst in (("apower", "power_w"), ("voltage", "voltage_v"), ("current", "current_a")):
        if src in sw:
            out[dst] = sw[src]
    if isinstance(sw.get("aenergy"), dict) and "total" in sw["aenergy"]:
        out["energy_wh"] = sw["aenergy"]["total"]
    return out


class PlugPush:
    def __init__(
        self,
        svc: PlugService,
        rules: PlugRules,
        names: list[str],
        connect: WsConnect | None = None,
        backoff: tuple[float, float] = (1.0, 30.0),
    ) -> None:
        self.svc, self.rules = svc, rules
        self.connect = connect or aiohttp_connect
        self.backoff = backoff
        self.connected: dict[str, bool] = {}
        self.names = [n for n in names if self._eligible(svc.devices[n])]
        self._last: dict[str, dict[str, Any]] = {}

    @staticmethod
    def _eligible(d: PlugDeviceConfig) -> bool:
        if d.gen == 1:
            return False
        if d.password_env or d.user_env:
            log.info("plug push: a plug uses a password; it is polled instead of using the websocket")
            return False
        return True

    def is_live(self, name: str) -> bool:
        return self.connected.get(name, False)

    async def run(self, stop: asyncio.Event) -> None:
        tasks = [asyncio.create_task(self._plug_loop(n, stop)) for n in self.names]
        try:
            await stop.wait()
        finally:
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _plug_loop(self, name: str, stop: asyncio.Event) -> None:
        delay = self.backoff[0]
        while not stop.is_set():
            try:
                async with self.connect(self.svc.devices[name].host) as conn:
                    await conn.send_json({"id": 1, "src": "jarvis", "method": "Shelly.GetStatus"})
                    self.connected[name] = True
                    delay = self.backoff[0]
                    log.debug("plug push: websocket connected")
                    async for frame in conn:
                        await self._frame(name, frame)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.debug("plug push: websocket failed", exc_info=True)
            self.connected[name] = False
            self._last.pop(name, None)  # a fresh GetStatus on reconnect rebuilds the base
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), delay)
            delay = min(delay * 2, self.backoff[1])

    async def _frame(self, name: str, frame: dict[str, Any]) -> None:
        try:
            if isinstance(frame.get("result"), dict):  # answer to our GetStatus
                sw = frame["result"].get("switch:0")
            else:
                params = frame.get("params")
                sw = params.get("switch:0") if isinstance(params, dict) else None
            if not isinstance(sw, dict):
                return
            base = self._last.get(name)
            if base is None:
                if "output" not in sw:  # partial update before the full status: wait for it
                    return
                base = self.svc.to_dict(self.svc.devices[name], PlugStatus(bool(sw["output"])))
            st = self._last[name] = merge_switch(base, sw)
            if self.svc.quiet(name):  # it blinks on purpose; the fallback poll looks again afterwards
                return
            t0 = time.perf_counter()
            before = self.rules.triggers
            await self.rules.observe(st)
            if self.rules.triggers != before:
                ms = (time.perf_counter() - t0) * 1000
                log.debug("plug push: light call returned %.0f ms after the update", ms)
        except Exception:
            log.debug("plug push: bad frame ignored", exc_info=True)
