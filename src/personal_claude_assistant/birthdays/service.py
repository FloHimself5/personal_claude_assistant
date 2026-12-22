"""Birthday service: sync from the phone (through the Contacts connection), upcoming list, gift ideas,
and the daily reminder pass (7 days ahead + on the day)."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import date, datetime
from typing import Any

from ..connections.commands import DONE
from .store import BirthdayStore, key, next_occurrence, parse_birthday

log = logging.getLogger("assistant")

NOT_CONNECTED = "Contacts are not connected (enable them in the app's Connections screen)."
Post = Callable[[str, str, str], Awaitable[None]]
"""(text, "ahead" | "today", title): posted through the notice system."""


class BirthdayService:
    def __init__(
        self,
        store: BirthdayStore,
        connections: Any,
        post: Post,
        *,
        lead_days: int = 7,
        hour: int = 9,
        sync_hours: float = 24.0,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.store, self.connections, self.post = store, connections, post
        self.lead_days, self.hour, self.sync_s = lead_days, hour, sync_hours * 3600
        self.clock = clock or (lambda: datetime.now().astimezone())
        self.interest_ideas: Callable[[str], Awaitable[list[str]]] | None = None
        """Gift ideas from interests the person consented to share (set by the feature)."""

    # -- sync --------------------------------------------------------------------------------
    def connected(self) -> bool:
        return self.connections is not None and bool(self.connections.enabled("contacts"))

    async def sync(self) -> str | None:
        """Ask the phone for name + birthday of contacts that have one. None = ok, else the reason."""
        if not self.connected():
            return NOT_CONNECTED
        timeout = self.connections.settings.connections.media_timeout_seconds
        out = await self.connections.commands.send("contacts.birthdays", {}, timeout=timeout)
        if out.state != DONE:
            return f"The phone could not be reached ({out.state}); using the saved list."
        people = []
        for c in (out.result or {}).get("contacts") or []:
            if isinstance(c, dict) and (b := parse_birthday(str(c.get("birthday") or ""))):
                people.append((str(c.get("name") or "").strip(), *b))
        self.store.replace_people(people)
        return None

    async def refresh(self) -> str | None:
        at = self.store.synced_at()
        if at is not None and self.clock().timestamp() - at < self.sync_s:
            return None
        try:
            return await self.sync()
        except Exception:
            log.exception("birthdays: sync failed")
            return "Sync failed; using the saved list."

    # -- reads -------------------------------------------------------------------------------
    def upcoming(self, days: int = 30, today: date | None = None) -> list[tuple[dict[str, Any], date, int]]:
        today = today or self.clock().date()
        out = []
        for p in self.store.people():
            d = next_occurrence(p["month"], p["day"], today)
            if (left := (d - today).days) <= days:
                out.append((p, d, left))
        return sorted(out, key=lambda t: (t[2], t[0]["name"]))

    @staticmethod
    def age_text(p: dict[str, Any], on: date) -> str:
        return f" (turns {on.year - p['year']})" if p.get("year") else ""

    def line(self, p: dict[str, Any], on: date, left: int) -> str:
        when = "today" if left == 0 else "tomorrow" if left == 1 else f"in {left} days ({on:%a %d %b})"
        return f"{p['name']}: {when}{self.age_text(p, on)}"

    def add_gift(self, name: str, idea: str) -> str:
        if not name.strip() or not idea.strip():
            return "Error: name and idea are required."
        self.store.add_gift(name.strip(), idea.strip())
        return f"Saved a gift idea for {name.strip()}: {idea.strip()}"

    def ideas_text(self, name: str) -> str:
        ideas = [g["idea"] for g in self.store.gifts(name)]
        if not ideas:
            return f"No gift ideas saved for {name.strip()}."
        return f"Gift ideas for {name.strip()}:\n" + "\n".join(f"- {i}" for i in ideas)

    async def ideas_text_full(self, name: str) -> str:
        """Saved ideas plus the ones from shared interests (the tool and /gifts use this)."""
        saved = [g["idea"] for g in self.store.gifts(name)]
        extra = await self.interest_gifts(name)
        if not extra:
            return self.ideas_text(name)
        lines = [f"Gift ideas for {name.strip()}:", *(f"- {i}" for i in saved)] if saved else []
        return "\n".join([*lines, "From shared interests:", *(f"- {i}" for i in extra)])

    # -- reminders ---------------------------------------------------------------------------
    def reminder_text(self, p: dict[str, Any], on: date, left: int, extra: list[str] | None = None) -> str:
        when = "is today" if left == 0 else f"is in {left} days ({on:%a %d %b})"
        text = f"{p['name']}'s birthday {when}{self.age_text(p, on)}."
        if ideas := [g["idea"] for g in self.store.gifts(p["name"])]:
            text += " Gift ideas: " + "; ".join(ideas) + "."
        if extra:
            text += " From shared interests: " + "; ".join(extra) + "."
        return text

    async def interest_gifts(self, name: str) -> list[str]:
        if self.interest_ideas is None:
            return []
        try:
            return await self.interest_ideas(name)
        except Exception:
            log.exception("birthdays: interest gift ideas failed")
            return []

    async def check(self, now: datetime | None = None) -> int:
        """Post the due reminders once each; returns how many went out."""
        now = now or self.clock()
        if now.hour < self.hour:
            return 0
        await self.refresh()
        sent = 0
        for p, on, left in self.upcoming(self.lead_days, now.date()):
            if left not in (0, self.lead_days):
                continue
            kind = "today" if left == 0 else "ahead"
            tag = f"{key(p['name'])}|{on.isoformat()}|{kind}"
            if self.store.was_sent(tag):
                continue
            await self.post(
                self.reminder_text(p, on, left, await self.interest_gifts(p["name"])), kind, "Birthday"
            )
            self.store.mark_sent(tag)  # after the post: one that failed is tried again
            sent += 1
        return sent

    async def run(self, stop: asyncio.Event, every: float = 900.0) -> None:
        while not stop.is_set():
            try:
                await self.check()
            except Exception:
                log.exception("birthdays: reminder pass failed")
            try:
                await asyncio.wait_for(stop.wait(), every)
            except TimeoutError:
                pass
