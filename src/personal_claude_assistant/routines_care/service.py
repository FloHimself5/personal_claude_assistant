"""Care reminders: announce each routine with a "Taken ✓" button, one follow-up, then stop; keep a log."""

from __future__ import annotations

import asyncio
import logging
from collections import Counter
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from typing import Any

from ..config import CareConfig
from ..core.device_actions import parse_days
from .logic import DAYS, Med, Slot, plan
from .store import CareStore

log = logging.getLogger(__name__)

TAKEN = "Taken ✓"
Send = Callable[[str, dict[str, Callable[[], Awaitable[None]]] | None], Awaitable[None]]
USAGE = (
    "/meds — list · /meds add HH:MM <text> [weekdays|mon,thu] · /meds rm <id> · "
    "/meds taken [id|text] · /meds log"
)


def days_text(m: Med) -> str:
    return "daily" if len(m.days) == 7 else ",".join(m.days)


class CareService:
    def __init__(
        self,
        cfg: CareConfig,
        store: CareStore,
        send: Send | None,
        clock: Callable[[], datetime] = datetime.now,
    ) -> None:
        self.cfg, self.store, self.send, self.clock = cfg, store, send, clock

    # -- background loop -------------------------------------------------------------------------
    async def tick(self, now: datetime | None = None) -> None:
        now = now or self.clock()
        meds = {m.id: m for m in self.store.meds()}
        for step in plan(
            list(meds.values()),
            self.store.slots_open(now),
            now,
            self.cfg.followup_minutes,
            self.cfg.grace_hours,
        ):
            try:
                if step.kind == "remind" and step.med is not None:
                    slot = self.store.open_slot(step.med.id, now)
                    if slot is not None:
                        await self._say(f"💊 {step.med.text}", slot)
                elif step.slot is not None:
                    med = meds.get(step.slot.med_id)
                    self.store.followed_up(step.slot.id, now)
                    if med is not None:
                        await self._say(f"💊 Still open: {med.text}. Taken?", step.slot)
            except Exception:
                log.exception("care reminder failed")

    async def _say(self, text: str, slot: Slot) -> None:
        if self.send is None:
            return

        async def taken() -> None:
            self.store.mark_taken(slot.id, self.clock())

        await self.send(text, {TAKEN: taken})

    async def run(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            await self.tick()
            try:
                await asyncio.wait_for(stop.wait(), 30)
            except TimeoutError:
                pass

    # -- user operations -------------------------------------------------------------------------
    def add(self, text: str, time: str, days: Any = None) -> Med:
        return self.store.add(text, time, parse_days(days) or None)

    def take(self, ref: str = "") -> str:
        """Mark the routine `ref` (id/text; empty = the only open one) as taken."""
        now = self.clock()
        if ref.strip():
            med = self.store.find(ref)
            if med is None:
                return f"No routine matches {ref!r}."
            slot = self.store.latest_slot(med.id)
            if slot is None or slot.status == "taken":
                return f"{med.text}: nothing open."
            self.store.mark_taken(slot.id, now)
            return f"✓ {med.text} taken."
        open_ = [(s, m) for s, m in self.store.pending_slots() if s.status == "pending" and m is not None]
        if len(open_) != 1:
            return (
                "Nothing open."
                if not open_
                else "Several are open: " + ", ".join(f"#{m.id} {m.text}" for _, m in open_)
            )
        slot, med = open_[0]
        self.store.mark_taken(slot.id, now)
        return f"✓ {med.text} taken."

    def list_text(self) -> str:
        meds = self.store.meds()
        if not meds:
            return "No routines yet. " + USAGE
        return "Routines:\n" + "\n".join(f"• #{m.id} {m.time} {days_text(m)} — {m.text}" for m in meds)

    def log_text(self, days: int = 7) -> str:
        since = f"{self.clock() - timedelta(days=days):%Y-%m-%d}"
        rows = self.store.log(since)
        if not rows:
            return f"No care reminders in the last {days} days."
        by: dict[str, Counter] = {}
        for _, text, status in rows:
            by.setdefault(text, Counter())[status] += 1
        lines = [
            f"• {text}: {c['taken']} taken, {c['missed']} missed"
            + (f", {c['pending']} open" if c["pending"] else "")
            for text, c in by.items()
        ]
        return f"Last {days} days:\n" + "\n".join(lines)

    async def command(self, msg: Any, arg: str) -> str:
        verb, _, rest = arg.strip().partition(" ")
        verb = verb.lower()
        try:
            if verb in ("", "list"):
                return self.list_text()
            if verb == "add":
                time, _, tail = rest.strip().partition(" ")
                words = tail.rsplit(" ", 1)
                days = None
                if len(words) == 2 and (
                    words[1].lower() in ("daily", "weekdays", "weekend") or words[1][:3].lower() in DAYS
                ):
                    tail, days = words[0], words[1]
                m = self.add(tail, time, days)
                return f"Added #{m.id}: {m.time} {days_text(m)} — {m.text}"
            if verb in ("rm", "remove", "del"):
                return "Removed." if self.store.remove(int(rest.strip().lstrip("#"))) else "No such routine."
            if verb in ("taken", "done"):
                return self.take(rest)
            if verb == "log":
                return self.log_text()
        except ValueError as e:
            return f"Error: {e}"
        return USAGE
