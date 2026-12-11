"""`CalendarSource`: one calendar for every consumer (briefing, leave-by, day context, Today, tools).

provider auto: the phone's snapshot while it is fresh, else Google Calendar, else ICS (not implemented),
else "not connected". Looks like `GoogleCalendarClient` to the consumers (events/day/today/tz/tokens)."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from datetime import date, datetime, timedelta, tzinfo
from typing import Any

from ..calendar_g.client import CalendarError, Event
from .phone_calendar import PhoneCalendarStore

log = logging.getLogger(__name__)

AS_OF_AFTER_S = 3600


class _Available:
    def __init__(self, src: CalendarSource) -> None:
        self._src = src

    def available(self) -> bool:
        return self._src.active() is not None


class CalendarSource:
    def __init__(
        self,
        phone: PhoneCalendarStore,
        google: Any | None,
        tz: tzinfo,
        provider: str = "auto",
        fresh_hours: float = 6,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.phone, self.google, self.tz = phone, google, tz
        self.provider, self.fresh_s, self.clock = provider, fresh_hours * 3600, clock
        self.on_change: list[Callable[[], None]] = []
        self.connections: Any = None
        """The ConnectionsService (command queue + settings), set by the connections feature."""
        self.tokens = _Available(self)
        if google is not None:
            google.on_change.append(self.changed)

    def changed(self) -> None:
        for cb in list(self.on_change):
            try:
                cb()
            except Exception:
                log.exception("calendar on_change callback failed")

    # -- which provider --------------------------------------------------------------------------

    def _google_ok(self) -> bool:
        g = self.google
        return g is not None and bool(getattr(getattr(g, "tokens", None), "available", lambda: True)())

    def phone_age(self) -> float | None:
        ts = self.phone.last_sync()
        return None if ts is None else max(0.0, self.clock() - ts)

    def active(self) -> str | None:
        """ "phone" | "google" | None (not connected)."""
        age = self.phone_age()
        if self.provider == "phone":
            return "phone" if age is not None else None
        if self.provider == "google":
            return "google" if self._google_ok() else None
        if self.provider == "ics":
            return None
        if age is not None and age <= self.fresh_s:
            return "phone"
        if self._google_ok():
            return "google"
        return "phone" if age is not None else None  # stale beats nothing (the briefing says "as of")

    def available(self) -> bool:
        return self.active() is not None

    def as_of(self) -> datetime | None:
        """When the phone data is older than 1 h and in use: its sync time, else None."""
        age = self.phone_age()
        if self.active() == "phone" and age is not None and age > AS_OF_AFTER_S:
            return datetime.fromtimestamp(self.clock() - age, self.tz)
        return None

    def as_of_note(self) -> str | None:
        at = self.as_of()
        return f"(calendar as of {at:%H:%M})" if at else None

    def google_client(self) -> Any:
        if not self._google_ok():
            raise CalendarError("Google Calendar is not connected")
        return self.google

    # -- the GoogleCalendarClient surface --------------------------------------------------------

    async def events(self, start: datetime, end: datetime) -> list[Event]:
        which = self.active()
        if which == "phone":
            return self.phone.events(start, end)
        if which == "google":
            return await self.google.events(start, end)  # type: ignore[union-attr]
        raise CalendarError("calendar not connected (link it in the app or set up Google Calendar)")

    def today(self) -> date:
        return datetime.now(self.tz).date()

    async def day(self, d: date) -> list[Event]:
        start = datetime(d.year, d.month, d.day, tzinfo=self.tz)
        return await self.events(start, start + timedelta(days=1))

    def calendar_of(self, event_id: str) -> str | None:
        if self.active() == "phone":
            e = self.phone.get_event(event_id)
            return e.calendar_id if e else None
        return self.google.calendar_of(event_id) if self.google is not None else None
