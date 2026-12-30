"""Find my phone: send `phone.ring` / `phone.ring_stop` over the app command channel and report honestly.

Success is only claimed after the phone acked that it is ringing; offline phones are reported as such."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from ..connections.commands import DONE, FAILED, CommandQueue

LATE_S = 20.0
"""A phone that starts to ring this long after it was asked is silenced at once: nobody waits for it now."""
PHONE_MAX_S = 120
"""The app never rings longer, whatever it is told."""
REFUSED = "ringing by others is off"
"""The app's answer when its switch "Let others ring my phone" is off."""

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
    reason: str = ""
    """Why not: pause | refused (the phone's own switch) | failed | unreachable."""
    wait: int = 0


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
        self._until = 0.0
        self._tasks: set[asyncio.Task[Any]] = set()

    @property
    def ringing_for(self) -> float:
        """Seconds the phone still rings (0 = it does not, as far as the server knows)."""
        return max(0.0, self._until - self.clock())

    async def ring(
        self,
        device: str = "",
        requester: str = "",
        owner: str = "",
        *,
        by: str = "self",
        timeout: float | None = None,
    ) -> RingResult:
        """`by` other than "self" (the kiosk): the phone rings only when its owner allows that in the app."""
        if requester and owner and (why := authorize(requester, owner)):
            return RingResult(False, why, 403)
        now = self.clock()
        if self._last is not None and now - self._last < self.min_interval:
            wait = int(self.min_interval - (now - self._last)) + 1
            return RingResult(False, f"Already rang a moment ago; wait {wait} s.", 429, "pause", wait)
        self._last = now
        payload: dict[str, Any] = {"seconds": self.auto_stop, "by": by}
        if device.strip():
            payload["device"] = device.strip()
        out = await self.commands.send(
            "phone.ring",
            payload,
            timeout=self.ack_seconds if timeout is None else min(self.ack_seconds, timeout),
            late=lambda result: self._late(now, result),
        )
        if out.state == FAILED:
            reason = "refused" if out.error == REFUSED else "failed"
            return RingResult(False, f"The phone could not ring: {out.error}", 502, reason)
        if out.state != DONE:
            return RingResult(False, NOT_REACHABLE, 502, "unreachable")
        self._until = self.clock() + min(self.auto_stop, PHONE_MAX_S)
        name = str((out.result or {}).get("device") or "")
        where = f" ({name})" if name else ""
        return RingResult(True, f"Your phone{where} is ringing. It stops by itself after {self.auto_stop} s.")

    def _late(self, asked: float, result: dict[str, Any]) -> None:
        """A phone says "ringing" after the answer was given: fine for a second phone within the first
        seconds of a ring that goes on; anything else (it was asleep, the ring is over) is stopped there."""
        if self.ringing_for and self.clock() - asked <= LATE_S:
            return
        task = asyncio.create_task(self._silence(str(result.get("device") or "")))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _silence(self, device: str) -> None:
        payload = {"device": device} if device else {}
        await self.commands.send("phone.ring_stop", payload, timeout=self.ack_seconds)

    async def stop(self, device: str = "") -> RingResult:
        payload = {"device": device.strip()} if device.strip() else {}
        out = await self.commands.send("phone.ring_stop", payload, timeout=self.ack_seconds)
        if out.state == DONE:
            self._until = 0.0
            return RingResult(True, "Stopped ringing.")
        if out.state == FAILED:
            return RingResult(False, f"The phone could not stop: {out.error}", 502)
        return RingResult(False, "I could not reach your phone; it stops by itself after the timeout.", 502)
