"""PlugService: named plugs, status/on/off/toggle with a confirm guard for `critical` ones."""

from __future__ import annotations

import os
import time
from collections.abc import Awaitable, Callable, Container
from typing import Any

import httpx

from ..config import PlugDeviceConfig, PlugsConfig
from .http_ir import HttpIrClient
from .shelly import PlugError, PlugStatus, ShellyClient

ALL_NAMES = {"all", "alle", "alles", "everything", "every", "*"}


class PlugService:
    def __init__(self, cfg: PlugsConfig, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.cfg = cfg
        self.devices = {d.name: d for d in cfg.devices}
        self._clients: dict[str, ShellyClient | HttpIrClient] = {}
        self._transport = transport
        self.known: dict[str, tuple[float, bool, float | None]] = {}
        """name -> (monotonic time, on, power_w): freshest state seen through any path."""
        self.quiet_hosts: Container[str] = ()
        """Hosts of plugs that blink on purpose right now (plugs/quiet.py)."""
        self.before_set: Callable[[str], Awaitable[None]] | None = None
        """Called with the plug name before somebody switches it (a party lets go of the plug first)."""

    def quiet(self, name: str) -> bool:
        """True while the plug blinks on purpose: no reading is stored, no rule or alert looks at it."""
        d = self.devices.get(name)
        return d is not None and d.host in self.quiet_hosts

    def resolve(self, name: str) -> PlugDeviceConfig:
        key = name.strip().lower()
        if not key and len(self.devices) == 1:
            return next(iter(self.devices.values()))
        for d in self.devices.values():
            if key in (d.name.lower(), *(a.lower() for a in d.aliases)):
                return d
        for d in self.devices.values():
            if key and key in d.name.lower():
                return d
        raise LookupError(f"unknown plug '{name}' (known: {', '.join(self.devices) or 'none'})")

    def _client(self, d: PlugDeviceConfig) -> ShellyClient | HttpIrClient:
        c = self._clients.get(d.name)
        if c is None and d.provider == "http_ir":
            c = self._clients[d.name] = HttpIrClient(
                d.host, d.commands, timeout=self.cfg.timeout_seconds, transport=self._transport
            )
        elif c is None:
            user = os.environ.get(d.user_env, "") if d.user_env else ""
            pw = os.environ.get(d.password_env, "") if d.password_env else ""
            c = self._clients[d.name] = ShellyClient(
                d.host,
                gen=d.gen,
                user=user,
                password=pw,
                timeout=self.cfg.timeout_seconds,
                transport=self._transport,
            )
        return c

    async def aclose(self) -> None:
        for c in self._clients.values():
            await c.aclose()

    @staticmethod
    def to_dict(d: PlugDeviceConfig, s: PlugStatus | None, error: str = "") -> dict[str, Any]:
        out: dict[str, Any] = {
            "name": d.name,
            "critical": d.critical,
            "light": d.light,
            "reachable": s is not None,
        }
        if s is not None:
            out.update(
                on=s.on,
                power_w=s.power_w,
                voltage_v=s.voltage_v,
                current_a=s.current_a,
                energy_wh=s.energy_wh,
            )
        if error:
            out["error"] = error
        return out

    def _remember(self, d: PlugDeviceConfig, s: PlugStatus) -> PlugStatus:
        self.known[d.name] = (time.monotonic(), bool(s.on), s.power_w)
        return s

    async def status(self, name: str = "") -> dict[str, Any]:
        d = self.resolve(name)
        try:
            return self.to_dict(d, self._remember(d, await self._client(d).status()))
        except PlugError as e:
            return self.to_dict(d, None, str(e))

    async def list(self) -> list[dict[str, Any]]:
        return [await self.status(n) for n in self.devices]

    async def set(self, name: str, on: bool | None, confirm: bool = False) -> dict[str, Any]:
        """on=None toggles. Raises PermissionError (critical off without confirm), PlugError, LookupError."""
        d = self.resolve(name)
        c = self._client(d)
        if d.critical and not confirm:
            turning_off = on is False or (on is None and (await c.status()).on)
            if turning_off:
                raise PermissionError(
                    f"'{d.name}' is marked critical: switching it off needs an explicit confirmation"
                )
        if self.before_set is not None:
            await self.before_set(d.name)
        self.known.pop(d.name, None)  # the write may have landed even if the read-back fails
        if on is None:
            await c.toggle()
        else:
            await c.set(on)
        return self.to_dict(d, self._remember(d, await c.status()))

    async def pulse(self, name: str, on: bool) -> None:
        """Only the switch command: no read-back, and `known` stays as it is (one beat of a party)."""
        await self._client(self.devices[name]).set(on)

    async def set_all(self, on: bool) -> list[dict[str, Any]]:
        """Switch every plug ("all lights off"). Critical plugs are never switched off; unreachable ones
        are reported, not raised."""
        out: list[dict[str, Any]] = []
        for d in self.devices.values():
            if d.critical and not on:
                out.append({**self.to_dict(d, None, "critical: left on"), "skipped": True})
                continue
            try:
                out.append(await self.set(d.name, on))
            except PlugError as e:
                out.append(self.to_dict(d, None, str(e)))
        return out

    @staticmethod
    def line(r: dict[str, Any]) -> str:
        if not r["reachable"]:
            return f"{r['name']}: {r.get('error') or 'unreachable'}"
        parts = ["on" if r["on"] else "off"]
        if r.get("power_w") is not None:
            parts.append(f"{r['power_w']:.1f} W")
        if r.get("energy_wh") is not None:
            parts.append(f"{r['energy_wh'] / 1000:.2f} kWh total")
        return f"{r['name']}: " + ", ".join(parts)
