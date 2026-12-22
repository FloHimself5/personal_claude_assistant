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
from .logic import DAYS, Med, Slot, doses_between, plan, runout
from .store import CareStore

log = logging.getLogger(__name__)

TAKEN = "Taken ✓"
Send = Callable[[str, dict[str, Callable[[], Awaitable[None]]] | None], Awaitable[None]]
USAGE = (
    "/meds — list · /meds add HH:MM <text> [weekdays|mon,thu] · /meds rm <id> · "
    "/meds taken [id|text] · /meds log · /meds pack <id> <pack size> [per dose] [rx] · "
    "/meds refilled <id> [packs]"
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
        kitchen: Any = None,
        todos: Any = None,
    ) -> None:
        self.cfg, self.store, self.send, self.clock = cfg, store, send, clock
        self.kitchen, self.todos = kitchen, todos
        """A28: the shopping list and the todos a refill goes on (both optional)."""
        self._refill_day = ""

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
                        try:
                            await self._say(f"💊 {step.med.text}", slot)
                        except Exception:
                            self.store.drop_slot(slot.id)  # not announced: the next tick tries again
                            raise
                elif step.slot is not None:
                    med = meds.get(step.slot.med_id)
                    if med is not None:
                        await self._say(f"💊 Still open: {med.text}. Taken?", step.slot)
                    self.store.followed_up(step.slot.id, now)
            except Exception:
                log.exception("care reminder failed")

    async def _say(self, text: str, slot: Slot) -> None:
        if self.send is None:
            return

        async def taken() -> None:
            self.store.mark_taken(slot.id, self.clock())

        await self.send(text, {TAKEN: taken})

    async def refill_check(self, now: datetime | None = None) -> int:
        """A28: once a day (the first call of the day), meds running out soon go on the list."""
        from .automations import propose_refills

        now = now or self.clock()
        if self._refill_day == f"{now:%Y-%m-%d}":
            return 0
        self._refill_day = f"{now:%Y-%m-%d}"
        try:
            return await propose_refills(self, now)
        except Exception:
            log.exception("care refill check failed")
            return 0

    async def run(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            await self.tick()
            await self.refill_check()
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

    def supply_text(self, m: Med) -> str:
        """ " · 12 left, runs out 2026-12-30" for a tracked medication, else ""."""
        ro = runout(m, self.clock())
        if m.supply is None:
            return ""
        left = max(
            0.0, m.supply - doses_between(m, datetime.fromisoformat(m.supply_day), self.clock()) * m.per_dose
        )
        return f" · {left:g} left" + (f", runs out {ro}" if ro else "")

    def list_text(self) -> str:
        meds = self.store.meds()
        if not meds:
            return "No routines yet. " + USAGE
        return "Routines:\n" + "\n".join(
            f"• #{m.id} {m.time} {days_text(m)} — {m.text}{self.supply_text(m)}" for m in meds
        )

    def set_pack(
        self, ref: str, pack_size: int, per_dose: float = 1.0, on_hand: float | None = None,
        needs_rx: bool | None = None,
    ) -> Med:  # fmt: skip
        """Track the stock: a pack holds `pack_size` units, one dose takes `per_dose`; `on_hand`
        (default a full pack) is what is left now."""
        med = self.store.find(ref)
        if med is None:
            raise ValueError(f"No routine matches {ref!r}.")
        out = self.store.set_supply(
            med.id,
            pack_size,
            per_dose,
            float(pack_size if on_hand is None else on_hand),
            self.clock(),
            needs_rx,
        )
        assert out is not None
        return out

    def refilled(self, ref: str, packs: float = 1.0) -> Med:
        """A new pack arrived: adds it to what is left now."""
        med = self.store.find(ref)
        if med is None or med.supply is None or not med.pack_size:
            raise ValueError("Track it first: /meds pack <id> <pack size>.")
        now = self.clock()
        left = max(
            0.0, med.supply - doses_between(med, datetime.fromisoformat(med.supply_day), now) * med.per_dose
        )
        out = self.store.set_supply(med.id, med.pack_size, med.per_dose, left + packs * med.pack_size, now)
        assert out is not None
        return out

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
            if verb == "pack":
                parts = rest.split()
                rx = "rx" in [p.lower() for p in parts]
                nums = [p for p in parts[1:] if p.lower() != "rx"]
                m = self.set_pack(
                    parts[0] if parts else "", int(nums[0]), float(nums[1]) if len(nums) > 1 else 1.0,
                    needs_rx=rx or None,
                )  # fmt: skip
                return f"Tracking {m.text}:{self.supply_text(m)}"
            if verb == "refilled":
                ref, _, n = rest.partition(" ")
                m = self.refilled(ref, float(n) if n.strip() else 1.0)
                return f"{m.text}:{self.supply_text(m)}"
        except (ValueError, IndexError) as e:
            return f"Error: {e}"
        return USAGE
