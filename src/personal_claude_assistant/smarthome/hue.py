"""Async Philips Hue bridge client (CLIP v2) with a short resource cache and bridge discovery.

The bridge serves a self-signed certificate on the LAN, so TLS verification is off (the app key never
leaves the local network). Errors are redacted: the app key / client key never reach logs or replies.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import shutil
import sys
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

log = logging.getLogger(__name__)

KINDS = ("light", "room", "zone", "scene", "grouped_light", "device")
NUPNP_URL = "https://discovery.meethue.com"
Discover = Callable[[], Awaitable[str | None]]


class HueError(Exception):
    """A user-presentable Hue failure (no secrets inside)."""


@dataclass(frozen=True)
class HueCredentials:
    username: str
    clientkey: str = ""


def load_credentials(path: Path) -> HueCredentials | None:
    """``{"username": ..., "clientkey": ...}`` written when pairing the bridge; None if missing/invalid."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    user = data.get("username") if isinstance(data, dict) else None
    if not isinstance(user, str) or not user:
        return None
    return HueCredentials(user, str(data.get("clientkey") or ""))


def redact(text: str, secrets: list[str]) -> str:
    for s in secrets:
        if s:
            text = text.replace(s, "***")
    return text


_ADD = re.compile(r"\sAdd\s+\d+\s+\d+\s+\S+\s+_hue\._tcp\.\s+(.+?)\s*$")
_REACHED = re.compile(r"can be reached at (\S+?)\.?:(\d+)")


async def _first_match(cmd: list[str], pattern: re.Pattern[str], timeout: float) -> re.Match[str] | None:
    """Run a (never-ending) ``dns-sd`` command and return the first output line matching `pattern`."""
    proc = await asyncio.create_subprocess_exec(
        *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL
    )
    assert proc.stdout is not None
    deadline = time.monotonic() + timeout
    try:
        while (left := deadline - time.monotonic()) > 0:
            try:
                line = await asyncio.wait_for(proc.stdout.readline(), left)
            except TimeoutError:
                return None
            if not line:
                return None
            if m := pattern.search(line.decode(errors="replace")):
                return m
        return None
    finally:
        if proc.returncode is None:
            proc.kill()
        await proc.wait()


AVAHI_BROWSE = ["avahi-browse", "--resolve", "--terminate", "--parsable", "--no-db-lookup", "_hue._tcp"]
CmdRunner = Callable[[list[str], float], Awaitable[str]]


def parse_avahi(out: str) -> str | None:
    """The first resolved bridge in ``avahi-browse --resolve --parsable`` output, as its IPv4 address
    (``=;iface;IPv4;name;_hue._tcp;local;host;address;port;txt``). IPv6 rows are skipped: a link-local
    address needs a scope id and brackets in the URL."""
    for line in out.splitlines():
        cols = line.split(";")
        if len(cols) >= 8 and cols[0] == "=" and cols[2] == "IPv4" and cols[4] == "_hue._tcp" and cols[7]:
            return cols[7]
    return None


async def _run_out(cmd: list[str], timeout: float) -> str:
    """stdout of a short command; "" on a timeout (the process is killed) or when it cannot start."""
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL
        )
    except OSError:
        return ""
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout)
    except TimeoutError:
        proc.kill()
        await proc.wait()
        return ""
    return out.decode(errors="replace")


async def discover_avahi(
    timeout: float = 3.0,
    *,
    which: Callable[[str], str | None] = shutil.which,
    run: CmdRunner = _run_out,
) -> str | None:
    """Linux: browse ``_hue._tcp`` with ``avahi-browse`` (package ``avahi-utils``); None without it."""
    if which(AVAHI_BROWSE[0]) is None:
        return None
    return parse_avahi(await run(AVAHI_BROWSE, timeout))


async def discover_mdns(timeout: float = 3.0, platform: str = sys.platform) -> str | None:
    """Find the bridge on the LAN: ``dns-sd`` on macOS (browse ``_hue._tcp``, resolve the first bridge to
    its ``.local`` host), ``avahi-browse`` on Linux. None elsewhere or when the tool is missing."""
    if platform.startswith("linux"):
        return await discover_avahi(timeout)
    if platform != "darwin" or shutil.which("dns-sd") is None:
        return None
    try:
        found = await _first_match(["dns-sd", "-B", "_hue._tcp", "local."], _ADD, timeout)
        if found is None:
            return None
        where = await _first_match(["dns-sd", "-L", found.group(1), "_hue._tcp", "local."], _REACHED, timeout)
    except OSError:
        return None
    return where.group(1) if where else None


async def discover_nupnp(
    timeout: float = 5.0, transport: httpx.AsyncBaseTransport | None = None
) -> str | None:
    """Philips' discovery endpoint (needs internet; rate limited)."""
    try:
        async with httpx.AsyncClient(timeout=timeout, transport=transport) as client:
            r = await client.get(NUPNP_URL)
            r.raise_for_status()
            items = r.json()
    except (httpx.HTTPError, ValueError):
        return None
    if isinstance(items, list) and items and isinstance(items[0], dict):
        ip = items[0].get("internalipaddress")
        return ip if isinstance(ip, str) and ip else None
    return None


async def discover_bridge() -> str | None:
    host = await discover_mdns()
    return host or await discover_nupnp()


class HueClient:
    """CLIP v2 client. `host` from config, else `discover()` (cached until a connection fails)."""

    def __init__(
        self,
        creds: HueCredentials,
        host: str | None = None,
        *,
        discover: Discover | None = discover_bridge,
        transport: httpx.AsyncBaseTransport | None = None,
        ttl: float = 30.0,
        timeout: float = 6.0,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        settle: float = 0.25,
    ) -> None:
        self._creds = creds
        self._sleep = sleep
        self._settle = settle
        self._written_at: float | None = None
        self._fixed_host = host or None
        self._host = host or None
        self._discover = discover
        self._transport = transport
        self.ttl = ttl
        self._timeout = timeout
        self._clock = clock
        self._cache: dict[str, list[dict[str, Any]]] | None = None
        self._cached_at = 0.0
        self._lock = asyncio.Lock()
        self._client: httpx.AsyncClient | None = None
        self._search: asyncio.Future[str | None] | None = None

    def _secrets(self) -> list[str]:
        return [self._creds.username, self._creds.clientkey]

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                verify=False,  # bridge uses a self-signed certificate on the LAN
                timeout=self._timeout,
                transport=self._transport,
                headers={"hue-application-key": self._creds.username},
            )
        return self._client

    def _search_done(self, search: asyncio.Future[str | None]) -> None:
        if self._search is search:
            self._search = None
        if not search.cancelled():
            search.exception()  # looked at, so a failed search nobody waits for is not reported at exit

    async def aclose(self) -> None:
        if self._search is not None:
            self._search.cancel()
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def host(self) -> str:
        if self._host:
            return self._host
        found = None
        if self._discover:
            # one screen load sends six requests side by side: they share one search for the bridge
            # (each search starts a helper process and asks the rate-limited cloud lookup)
            search = self._search
            if search is None:
                search = self._search = asyncio.ensure_future(self._discover())
                search.add_done_callback(self._search_done)
            found = await asyncio.shield(search)  # a cancelled caller does not end it for the others
        if self._host:
            return self._host
        if not found:
            raise HueError("Hue bridge not found (set smarthome.hue.host)")
        log.info("hue: discovered bridge")
        self._host = found
        return found

    async def request(
        self, method: str, path: str, body: dict[str, Any] | None = None
    ) -> list[dict[str, Any]]:
        """``/clip/v2/<path>``; returns the ``data`` list. Raises HueError (redacted)."""
        host = await self.host()
        url = f"https://{host}/clip/v2/{path.lstrip('/')}"
        try:
            r = await self._http().request(method, url, json=body)
        except httpx.HTTPError as e:
            if not self._fixed_host:
                self._host = None  # rediscover next time (bridge may have a new address)
            log.warning("hue: %s %s failed: %s", method, path, redact(type(e).__name__, self._secrets()))
            raise HueError("Hue bridge unreachable") from None
        try:
            payload = r.json()
        except ValueError:
            payload = {}
        errors = [e.get("description", "") for e in payload.get("errors", []) if isinstance(e, dict)]
        if r.status_code >= 400 or (errors and not payload.get("data")):
            detail = redact("; ".join(x for x in errors if x) or f"HTTP {r.status_code}", self._secrets())
            if r.status_code in (401, 403):
                detail = "not authorized (re-pair the bridge)"
            log.warning("hue: %s %s -> %s", method, path, detail)
            raise HueError(f"Hue: {detail}")
        data = payload.get("data")
        return data if isinstance(data, list) else []

    async def resources(self, force: bool = False) -> dict[str, list[dict[str, Any]]]:
        """All lights, rooms, zones, scenes, grouped lights and devices; cached for `ttl` seconds."""
        async with self._lock:
            if (
                not force
                and self._written_at is None
                and self._cache is not None
                and self._clock() - self._cached_at < self.ttl
            ):
                return self._cache
            if self._written_at is not None:
                # the bridge reports a write a moment late: let it settle before re-reading
                wait = self._settle - (self._clock() - self._written_at)
                if wait > 0:
                    await self._sleep(wait)
                self._written_at = None
            results = await asyncio.gather(*(self.request("GET", f"resource/{k}") for k in KINDS))
            self._cache = dict(zip(KINDS, results, strict=True))
            self._cached_at = self._clock()
            return self._cache

    def cached(self) -> dict[str, list[dict[str, Any]]] | None:
        return self._cache

    def invalidate(self) -> None:
        """After a write: the next resources() call re-reads (even a non-forced one)."""
        self._cached_at = 0.0
        self._written_at = self._clock()

    async def put(self, rtype: str, rid: str, body: dict[str, Any]) -> None:
        if not re.fullmatch(r"[A-Za-z0-9_-]+", rtype) or not re.fullmatch(r"[A-Za-z0-9-]+", rid):
            raise HueError("invalid Hue resource id")
        try:
            await self.request("PUT", f"resource/{rtype}/{rid}", body)
        finally:
            self.invalidate()  # also after a failure: a timed-out PUT may still have been applied
