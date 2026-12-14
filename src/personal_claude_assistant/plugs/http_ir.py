"""Generic IR/RF blaster plug over HTTP: each command (on/off/toggle) is a configured request.

Works with anything that fires a learned code on an HTTP call (Tasmota `IRsend`, a Broadlink REST bridge...).
There is no state feedback, so the state is optimistic: what Jarvis last sent, starting as "off".
"""

from __future__ import annotations

from typing import Any

import httpx

from .shelly import PlugError, PlugStatus


class HttpIrClient:
    def __init__(
        self,
        host: str,
        commands: dict[str, str | dict[str, Any]],
        *,
        timeout: float = 4.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.commands = {k.lower(): v for k, v in commands.items()}
        self.state = False
        self._http = httpx.AsyncClient(base_url=f"http://{host}", timeout=timeout, transport=transport)

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _send(self, name: str) -> None:
        spec = self.commands[name]
        method, path, body = "GET", spec, None
        if isinstance(spec, dict):
            method, path, body = (
                str(spec.get("method", "GET")).upper(),
                str(spec.get("path", "")),
                spec.get("json"),
            )
        try:
            r = await self._http.request(method, path, json=body)
        except httpx.HTTPError as e:
            raise PlugError(f"unreachable ({type(e).__name__})") from None
        if r.status_code >= 400:
            raise PlugError(f"device answered HTTP {r.status_code}")

    async def status(self) -> PlugStatus:
        return PlugStatus(self.state)

    async def set(self, on: bool) -> None:
        name = "on" if on else "off"
        if name in self.commands:
            await self._send(name)
        elif "toggle" in self.commands:
            if self.state != on:
                await self._send("toggle")
        else:
            raise PlugError(f"no '{name}' or 'toggle' command configured")
        self.state = on

    async def toggle(self) -> None:
        if "toggle" in self.commands:
            await self._send("toggle")
            self.state = not self.state
        else:
            await self.set(not self.state)
