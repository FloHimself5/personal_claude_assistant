"""Remote kiosk screens: the server side of the kiosk screen agent (`kiosk_screen/`, docs/kiosk.md).

When the browser runs on another machine than the server, a small agent there owns what is local (microphone
for the wake word, display brightness). It is an ordinary kiosk device with its own event stream. The page's
requests pass through the agent's loopback proxy, which adds the header `X-Jarvis-Screen: <random id>`; the
agent registers the same id, so a wake word only reaches the page(s) on that machine and a brightness request
only its own display. A page without the header is on the one-machine setup: nothing here applies to it.

The id links, it does not authorize: every caller needs a kiosk token, and none gains more than kiosk rights.
All state is in memory; after a restart the agent registers again and each page request renews its link."""

from __future__ import annotations

import asyncio
import math
import re
import secrets
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException

from ..core.kiosk import kiosk_chat_id
from .wake import EVENT as WAKE_EVENT

HEADER = "X-Jarvis-Screen"
DISPLAY_EVENT = "kiosk.screen.display"
ANSWER_TIMEOUT = 8.0
REGISTER_WAIT = 3.0
"""A page that loads right after a restart may ask before its agent is back: wait this long for it."""
_ID = re.compile(r"[0-9a-f]{32}")


@dataclass
class _Agent:
    screen: str
    display: bool


class RemoteDisplay:
    """Same interface as `KioskDisplay`, but the agent of `screen` runs the command."""

    enabled = True

    def __init__(self, hub: ScreenHub, screen: str):
        self._hub, self._screen = hub, screen

    async def get_percent(self) -> int | None:
        return await self._hub.ask_display(self._screen, None)

    async def set_percent(self, percent: int) -> int | None:
        return await self._hub.ask_display(self._screen, max(1, min(100, int(percent))))


class ScreenHub:
    def __init__(self, channel: Any, answer_timeout: float = ANSWER_TIMEOUT, wait: float = REGISTER_WAIT):
        self._channel = channel
        self._timeout, self._wait = answer_timeout, wait
        self._agents: dict[int, _Agent] = {}  # device id of the agent
        self._pages: dict[int, str] = {}  # device id of the page -> screen id
        self._asked: dict[str, tuple[int, asyncio.Future[int | None]]] = {}

    def note(self, device: Any, headers: Mapping[str, str]) -> None:
        """Called for every authenticated kiosk request: remember which screen the page is on."""
        screen = headers.get(HEADER, "")
        if _ID.fullmatch(screen):
            self._pages[device.id] = screen
        else:
            self._pages.pop(device.id, None)

    def display_for(self, device: Any) -> RemoteDisplay | None:
        """The remote display of the page's screen; None = the page is not behind an agent."""
        screen = self._pages.get(device.id)
        return RemoteDisplay(self, screen) if screen else None

    def wake(self, device: Any, score: float, at: str) -> int:
        """Send the wake word event to the pages on this agent's screen; returns how many streams got it."""
        agent = self._agents.get(device.id)
        if agent is None:
            raise LookupError("not registered")
        data = {"score": score, "at": at}
        pages = [d for d, screen in self._pages.items() if screen == agent.screen]
        return sum(self._channel.send_kiosk(kiosk_chat_id(d), WAKE_EVENT, data) for d in pages)

    async def ask_display(self, screen: str, percent: int | None) -> int | None:
        """Have the agent read (`percent` None) or set the brightness; None = it cannot or is away."""
        loop = asyncio.get_running_loop()
        end = loop.time() + self._wait
        while True:
            # the newest registration first: a re-paired agent leaves its old device behind
            for dev, agent in reversed(list(self._agents.items())):
                if agent.screen != screen:
                    continue
                if not agent.display:
                    return None
                key, fut = secrets.token_hex(8), loop.create_future()
                self._asked[key] = (dev, fut)
                try:
                    data = {"id": key, "percent": percent}
                    if self._channel.send_kiosk(kiosk_chat_id(dev), DISPLAY_EVENT, data):
                        return await asyncio.wait_for(fut, self._timeout)
                except TimeoutError:
                    return None
                finally:
                    self._asked.pop(key, None)
            if loop.time() >= end:
                return None
            await asyncio.sleep(0.1)

    # ---- routes (kiosk devices only) ----------------------------------------------------------

    def api_routes(self, router: APIRouter, deps: Any) -> None:
        def kiosk_only(device: Any = Depends(deps.auth)) -> Any:  # noqa: B008
            if not getattr(device, "is_kiosk", False):
                raise HTTPException(403, "only for a kiosk device")
            return device

        @router.post("/kiosk/screen")
        async def register(
            data: dict[str, Any] = Body(...),  # noqa: B008
            device: Any = Depends(kiosk_only),  # noqa: B008
        ) -> dict[str, Any]:
            """{"screen": <32 hex>, "display": bool}: the agent is there, sent after each (re)connect."""
            screen = data.get("screen")
            if not isinstance(screen, str) or not _ID.fullmatch(screen):
                raise HTTPException(400, "screen must be 32 hex characters")
            self._agents.pop(device.id, None)  # the newest registration goes last
            self._agents[device.id] = _Agent(screen, data.get("display") is True)
            return {"ok": True}

        @router.post("/kiosk/screen/wake")
        async def wake(
            data: dict[str, Any] = Body(...),  # noqa: B008
            device: Any = Depends(kiosk_only),  # noqa: B008
        ) -> dict[str, Any]:
            """{"score": 0..1, "at": iso time}: the wake word was heard on the screen machine. No audio."""
            score, at = data.get("score"), data.get("at")
            if isinstance(score, bool) or not isinstance(score, int | float) or not math.isfinite(score):
                raise HTTPException(400, "score must be a number")
            if not isinstance(at, str) or len(at) > 40:
                raise HTTPException(400, "at must be a time")
            try:
                return {"ok": True, "delivered": self.wake(device, float(score), at)}
            except LookupError:
                raise HTTPException(409, "register the screen first") from None

        @router.post("/kiosk/screen/display")
        async def answer(
            data: dict[str, Any] = Body(...),  # noqa: B008
            device: Any = Depends(kiosk_only),  # noqa: B008
        ) -> dict[str, Any]:
            """{"id", "percent": 1..100 | null}: the agent's answer to a `kiosk.screen.display` event."""
            percent = data.get("percent")
            if percent is not None and (
                isinstance(percent, bool) or not isinstance(percent, int) or not 1 <= percent <= 100
            ):
                raise HTTPException(400, "percent must be an integer from 1 to 100 or null")
            dev, fut = self._asked.get(str(data.get("id")), (None, None))
            if fut is None or dev != device.id or fut.done():
                raise HTTPException(404, "no such request")
            fut.set_result(percent)
            return {"ok": True}
