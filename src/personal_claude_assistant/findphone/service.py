"""Find my phone: send `phone.ring` / `phone.ring_stop` over the app command channel and report honestly.

Success is only claimed after the phone acked that it is ringing; offline phones are reported as such."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from ..connections.commands import DONE, FAILED, CommandQueue

NOT_REACHABLE = (
    "I could not reach your phone (offline, or the app is not connected), so nothing is ringing. "
    "Try again when it has a connection."
)


@dataclass
class RingResult:
    ok: bool
    text: str
    status: int = 200
    """HTTP-style: 200 ok, 403 not allowed, 429 too soon, 502 phone not reachable / failed."""


def authorize(requester: str, owner: str, allow_others: bool = False) -> str | None:
    """None when `requester` may ring `owner`'s phones, else the reason. Nobody (the admin included) may ring
    another user's phone unless that user switched on "let others ring my phone" (phone side, default off)."""
    if requester == owner or allow_others:
        return None
    return "You can only ring your own phone (the other person has not allowed it)."


class FindPhoneService:
    def __init__(
        self,
        commands: CommandQueue,
        ack_seconds: float = 8.0,
        min_interval: float = 10.0,
        auto_stop: int = 60,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.commands, self.ack_seconds = commands, ack_seconds
        self.min_interval, self.auto_stop, self.clock = min_interval, auto_stop, clock
        self._last: float | None = None

    async def ring(self, device: str = "", requester: str = "", owner: str = "") -> RingResult:
        if requester and owner and (why := authorize(requester, owner)):
            return RingResult(False, why, 403)
        now = self.clock()
        if self._last is not None and now - self._last < self.min_interval:
            wait = int(self.min_interval - (now - self._last)) + 1
            return RingResult(False, f"Already rang a moment ago; wait {wait} s.", 429)
        self._last = now
        payload: dict[str, Any] = {"seconds": self.auto_stop, "by": "self"}
        if device.strip():
            payload["device"] = device.strip()
        out = await self.commands.send("phone.ring", payload, timeout=self.ack_seconds)
        if out.state == FAILED:
            return RingResult(False, f"The phone could not ring: {out.error}", 502)
        if out.state != DONE:
            return RingResult(False, NOT_REACHABLE, 502)
        name = str((out.result or {}).get("device") or "")
        where = f" ({name})" if name else ""
        return RingResult(True, f"Your phone{where} is ringing. It stops by itself after {self.auto_stop} s.")

    async def stop(self, device: str = "") -> RingResult:
        payload = {"device": device.strip()} if device.strip() else {}
        out = await self.commands.send("phone.ring_stop", payload, timeout=self.ack_seconds)
        if out.state == DONE:
            return RingResult(True, "Stopped ringing.")
        if out.state == FAILED:
            return RingResult(False, f"The phone could not stop: {out.error}", 502)
        return RingResult(False, "I could not reach your phone; it stops by itself after the timeout.", 502)
