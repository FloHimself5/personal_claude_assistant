"""Shelly local HTTP client: Gen2+/Gen3 RPC (/rpc/...) with a Gen1 fallback (/relay/0, /status).

Credentials come from env vars named in the config and are never logged or put into errors.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx


class PlugError(Exception):
    """A user-presentable plug failure (no secrets inside)."""


@dataclass
class PlugStatus:
    on: bool
    power_w: float | None = None
    voltage_v: float | None = None
    current_a: float | None = None
    energy_wh: float | None = None


class ShellyClient:
    def __init__(
        self,
        host: str,
        *,
        gen: int | None = None,
        user: str = "",
        password: str = "",
        timeout: float = 4.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.host, self.gen = host, gen
        auth = httpx.DigestAuth(user or "admin", password) if password else None
        self._http = httpx.AsyncClient(
            base_url=f"http://{host}", timeout=timeout, auth=auth, transport=transport
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        try:
            r = await self._http.get(path, params=params)
        except httpx.HTTPError as e:
            raise PlugError(f"unreachable ({type(e).__name__})") from None
        if r.status_code == 401:
            raise PlugError("authentication failed (check the password env var)")
        if r.status_code >= 400:
            raise PlugError(f"device answered HTTP {r.status_code}")
        try:
            return r.json()
        except ValueError:
            raise PlugError("unexpected answer from the device") from None

    async def detect(self) -> int:
        if self.gen:
            return self.gen
        try:
            info = await self._get("/rpc/Shelly.GetDeviceInfo")
            self.gen = int(info.get("gen") or 2) if isinstance(info, dict) else 2
        except PlugError as e:
            if "unreachable" in str(e) or "authentication" in str(e):
                raise
            await self._get("/status")  # Gen1 has no /rpc
            self.gen = 1
        return self.gen

    async def status(self) -> PlugStatus:
        if await self.detect() == 1:
            d = await self._get("/status")
            m = (d.get("meters") or [{}])[0]
            r = (d.get("relays") or [{}])[0]
            total = m.get("total")  # Gen1: watt-minutes
            return PlugStatus(bool(r.get("ison")), m.get("power"), None, None, total / 60 if total else None)
        d = await self._get("/rpc/Switch.GetStatus", {"id": 0})
        return PlugStatus(
            bool(d.get("output")),
            d.get("apower"),
            d.get("voltage"),
            d.get("current"),
            (d.get("aenergy") or {}).get("total"),
        )

    async def set(self, on: bool) -> None:
        if await self.detect() == 1:
            await self._get("/relay/0", {"turn": "on" if on else "off"})
        else:
            await self._get("/rpc/Switch.Set", {"id": 0, "on": "true" if on else "false"})

    async def toggle(self) -> None:
        if await self.detect() == 1:
            await self._get("/relay/0", {"turn": "toggle"})
        else:
            await self._get("/rpc/Switch.Toggle", {"id": 0})
