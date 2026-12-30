"""The agent's own connection to the server: event stream in, wake word and display answers out.

It reconnects by itself (1 s doubling to 30 s, with jitter; a stream without a byte for 45 s counts as dead,
the server pings every 15 s). A wake word heard while the server is away is dropped, not sent late."""

from __future__ import annotations

import asyncio
import json
import logging
import random
from collections.abc import Callable
from typing import Any

import aiohttp

from ..kiosk.display import KioskDisplay
from ..kiosk.screens import DISPLAY_EVENT

log = logging.getLogger(__name__)

API = "/api/v1"
BACKOFF_MIN, BACKOFF_MAX = 1.0, 30.0
UNPAIRED_WAIT = 60.0
STALL = 45.0
CALL = aiohttp.ClientTimeout(total=10, connect=5)
STREAM = aiohttp.ClientTimeout(total=None, connect=10, sock_read=STALL)
MAX_BLOCK = 256 * 1024
FAILURES = (aiohttp.ClientError, OSError, TimeoutError, ValueError)


class NotPaired(Exception):
    """No token, a refused one, or one with more than kiosk rights."""


def parse_block(block: str) -> tuple[str, dict[str, Any]]:
    """One SSE block -> (type, data); comments and broken frames give ("", {})."""
    kind, data = "", ""
    for line in block.splitlines():
        if line.startswith("event:"):
            kind = line[6:].strip()
        elif line.startswith("data:"):
            data += line[5:].strip()
    try:
        value = json.loads(data) if data else {}
    except ValueError:
        return "", {}
    return (kind, value) if isinstance(value, dict) else ("", {})


async def check_token(session: aiohttp.ClientSession, server: str, token: str) -> None:
    """The token must work and must be a kiosk token: this machine never holds more than kiosk rights."""
    head = {"Authorization": f"Bearer {token}"}
    async with session.get(server + API + "/status", headers=head, timeout=CALL, allow_redirects=False) as r:
        if r.status in (401, 403):
            raise NotPaired("the server refused the token (revoked?)")
        if r.status != 200:
            raise ConnectionError(f"status answered {r.status}")
        if (await r.json()).get("kiosk") is not True:
            raise NotPaired("the token is not a kiosk token; pair again with `assistant kiosk create`")


class Link:
    def __init__(
        self,
        session: aiohttp.ClientSession,
        server: str,
        screen: str,
        token: Callable[[], str | None],
        display: KioskDisplay,
    ):
        self._http, self._server, self._screen = session, server, screen
        self._token, self._display = token, display
        self._lock = asyncio.Lock()  # one display command at a time
        self._tasks: set[asyncio.Task[Any]] = set()
        self._state = ""
        self.connected = False

    def _spawn(self, coro: Any) -> None:
        task = asyncio.ensure_future(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _say(self, state: str, level: int, msg: str, *args: object) -> None:
        """Log a change of state once, not every attempt."""
        if state != self._state:
            self._state = state
            log.log(level, msg, *args)

    def _head(self) -> dict[str, str]:
        token = self._token()
        if not token:
            raise NotPaired("no token yet; run the `pair` command")
        return {"Authorization": f"Bearer {token}"}

    async def _post(self, path: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        url = self._server + API + path
        async with self._http.post(
            url, json=body, headers=self._head(), timeout=CALL, allow_redirects=False
        ) as r:
            return r.status, (await r.json() if r.status == 200 else {})

    async def _register(self) -> None:
        status, _ = await self._post(
            "/kiosk/screen", {"screen": self._screen, "display": self._display.enabled}
        )
        if status in (403, 404):
            raise NotPaired("the server does not know screen agents: update the server")
        if status != 200:
            raise ConnectionError(f"registering answered {status}")

    # ---- wake word ----------------------------------------------------------------------------

    def wake(self, score: float, at: str) -> None:
        """`Emit` of the wake listener: only the score and the time go out, never audio."""
        self._spawn(self._wake(score, at))

    async def _wake(self, score: float, at: str) -> None:
        if not self.connected:
            log.info("wake word heard while the server is away; ignored")
            return
        body = {"score": score, "at": at}
        try:
            status, answer = await self._post("/kiosk/screen/wake", body)
            if status == 409:  # the server restarted a moment ago
                await self._register()
                status, answer = await self._post("/kiosk/screen/wake", body)
        except (*FAILURES, NotPaired) as e:
            log.warning("wake word: the server did not take it (%s)", type(e).__name__)
            return
        if status != 200:
            log.warning("wake word: the server answered %d", status)
        elif not answer.get("delivered"):
            log.warning("wake word: no paired kiosk page is open on this screen")

    # ---- display ------------------------------------------------------------------------------

    async def _on_display(self, data: dict[str, Any]) -> None:
        key, percent = data.get("id"), data.get("percent")
        if not isinstance(key, str) or isinstance(percent, bool) or not isinstance(percent, int | None):
            return
        async with self._lock:
            if not self._display.enabled:
                result = None
            elif percent is None:
                result = await self._display.get_percent()
            else:
                result = await self._display.set_percent(percent)
        try:
            await self._post("/kiosk/screen/display", {"id": key, "percent": result})
        except (*FAILURES, NotPaired) as e:
            log.info("display: the answer did not reach the server (%s)", type(e).__name__)

    # ---- the stream ---------------------------------------------------------------------------

    async def _stream(self) -> None:
        head = self._head()
        await check_token(self._http, self._server, head["Authorization"].removeprefix("Bearer "))
        url = self._server + API + "/events"
        async with self._http.get(url, headers=head, timeout=STREAM, allow_redirects=False) as r:
            if r.status != 200:
                raise ConnectionError(f"events answered {r.status}")
            await self._register()  # after the stream is open, so no request can fall in between
            self.connected = True
            self._say("up", logging.INFO, "connected to the server")
            buf = b""
            async for chunk in r.content.iter_any():
                buf += chunk
                while (i := buf.find(b"\n\n")) >= 0:
                    kind, data = parse_block(buf[:i].decode("utf-8", "replace"))
                    buf = buf[i + 2 :]
                    if kind == DISPLAY_EVENT:
                        self._spawn(self._on_display(data))
                if len(buf) > MAX_BLOCK:
                    raise ConnectionError("oversized event")

    async def run(self) -> None:
        delay = BACKOFF_MIN
        while True:
            wait = 0.0
            try:
                await self._stream()
                self._say("down", logging.WARNING, "the server closed the connection; reconnecting")
            except NotPaired as e:
                self._say("unpaired", logging.WARNING, "not paired: %s", e)
                wait = UNPAIRED_WAIT if self._token() else 5.0  # pairing needs no restart
            except FAILURES as e:
                self._say("down", logging.WARNING, "server unreachable (%s); retrying", type(e).__name__)
            finally:
                was, self.connected = self.connected, False
            if was:
                delay = BACKOFF_MIN
            await asyncio.sleep(wait or delay * random.uniform(0.5, 1.0))
            delay = min(delay * 2, BACKOFF_MAX)

    async def close(self) -> None:
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
