"""Google Calendar REST v3 over httpx: calendar list, events in a range, create/update/delete."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta, tzinfo
from typing import Any, Protocol
from urllib.parse import quote

import httpx

from ..diagnostics.redact import redact

API = "https://www.googleapis.com/calendar/v3"
CACHE_SECONDS = 120

log = logging.getLogger(__name__)


class CalendarError(RuntimeError):
    pass


class TokenSource(Protocol):
    async def token(self) -> str: ...


@dataclass(frozen=True)
class Cal:
    id: str
    name: str
    primary: bool = False
    selected: bool = True


@dataclass(frozen=True)
class Event:
    id: str
    calendar_id: str
    calendar: str
    title: str
    start: datetime | date
    """Aware datetime in the configured zone, or a date for all-day events."""
    end: datetime | date
    """Exclusive end (Google semantics: an all-day event on the 9th ends on the 10th)."""
    location: str = ""

    @property
    def all_day(self) -> bool:
        return not isinstance(self.start, datetime)


def display_name(name: str, primary: bool = False) -> str:
    """The calendar name shown in agenda lines (chat, the model). Google names a calendar after its
    account when nobody renamed it: an address there becomes `primary`, or the part before the `@` for
    someone else's shared calendar. The id still resolves the calendar."""
    name = name.strip()
    local, at, domain = name.partition("@")
    if not at or " " in name or "." not in domain or not local:
        return name
    return "primary" if primary else local


def _parse_when(w: dict[str, Any], tz: tzinfo) -> datetime | date:
    if "dateTime" in w:
        return datetime.fromisoformat(w["dateTime"].replace("Z", "+00:00")).astimezone(tz)
    return date.fromisoformat(w["date"])


def _sort_key(e: Event, tz: tzinfo) -> tuple:
    s = e.start
    dt = s if isinstance(s, datetime) else datetime(s.year, s.month, s.day, tzinfo=tz)
    return (dt.date(), not e.all_day, dt, e.title)


class GoogleCalendarClient:
    """`calendars`: ids to read (empty = all calendars selected in Google)."""

    def __init__(
        self,
        tokens: TokenSource,
        calendars: list[str] | None = None,
        tz: tzinfo | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.tokens = tokens
        self.configured = list(calendars or [])
        self.tz = tz or datetime.now().astimezone().tzinfo
        self.transport = transport
        self._cals: list[Cal] | None = None
        self._cache: dict[tuple[str, str], tuple[float, list[Event]]] = {}
        self._inflight: dict[tuple[str, str], asyncio.Future[list[Event]]] = {}
        """Range -> the listing being fetched right now: callers asking at the same time share it."""
        self._changes = 0
        """Counts create/update/delete: a listing fetched before a change is not cached after it."""
        self._cal_of: dict[str, str] = {}
        """event id -> calendar id, learned from listings (lets update/delete omit the calendar)."""
        self.on_change: list[Callable[[], None]] = []
        """Called after every create/update/delete (e.g. to drop other caches of events)."""

    def _changed(self) -> None:
        self._cache.clear()
        self._inflight.clear()  # a listing still on its way is older than the change: ask again
        self._changes += 1
        for cb in self.on_change:
            try:
                cb()
            except Exception:
                log.exception("calendar on_change callback failed")

    # --- http ----------------------------------------------------------------------------------

    async def _req(self, method: str, path: str, **kw: Any) -> Any:
        headers = {"Authorization": f"Bearer {await self.tokens.token()}"}
        async with httpx.AsyncClient(timeout=10, transport=self.transport) as c:
            try:
                r = await c.request(method, API + path, headers=headers, **kw)
            except httpx.TransportError as e:
                raise CalendarError(f"Google Calendar unreachable: {type(e).__name__}") from e
        if r.status_code >= 400:
            try:
                msg = r.json()["error"]["message"]
            except Exception:
                msg = r.text[:200]
            # this text reaches the chat and the model; Google may quote a calendar id (an address) in it
            raise CalendarError(f"Google Calendar {r.status_code}: {redact(str(msg))[:200]}")
        return r.json() if r.content else None

    # --- calendars -----------------------------------------------------------------------------

    async def calendar_list(self) -> list[Cal]:
        if self._cals is None:
            data = await self._req("GET", "/users/me/calendarList", params={"maxResults": 250})
            self._cals = [
                Cal(
                    i["id"],
                    display_name(
                        i.get("summaryOverride") or i.get("summary") or i["id"], bool(i.get("primary"))
                    ),
                    bool(i.get("primary")),
                    bool(i.get("selected") or i.get("primary")),
                )
                for i in data.get("items", [])
            ]
        return self._cals

    async def active(self) -> list[Cal]:
        cals = await self.calendar_list()
        if not self.configured:
            return [c for c in cals if c.selected]
        by_id = {c.id: c for c in cals}
        return [by_id.get(i) or Cal(i, display_name(i)) for i in self.configured]

    async def resolve(self, name: str | None) -> Cal:
        """Calendar by name or id (case-insensitive); None = primary (or the first configured)."""
        active = await self.active()
        if not name:
            if not self.configured:
                for c in await self.calendar_list():
                    if c.primary:
                        return c
            if active:
                return active[0]
            return Cal("primary", "primary", True)
        n = name.strip().lower()
        for c in [*active, *await self.calendar_list()]:
            if n in (c.id.lower(), c.name.lower()):
                return c
        names = ", ".join(c.name for c in active)
        raise CalendarError(f"unknown calendar {name!r} (known: {names})")

    def _name(self, cal_id: str) -> str:
        for c in self._cals or []:
            if c.id == cal_id:
                return c.name
        return cal_id

    # --- events --------------------------------------------------------------------------------

    def _event(self, cal: Cal, i: dict[str, Any]) -> Event:
        return Event(
            id=i["id"],
            calendar_id=cal.id,
            calendar=cal.name,
            title=i.get("summary") or "(no title)",
            start=_parse_when(i["start"], self.tz),
            end=_parse_when(i["end"], self.tz),
            location=i.get("location") or "",
        )

    async def _list_one(self, cal: Cal, start: datetime, end: datetime) -> list[Event]:
        params = {
            "timeMin": start.isoformat(),
            "timeMax": end.isoformat(),
            "singleEvents": "true",
            "orderBy": "startTime",
            "maxResults": 250,
        }
        data = await self._req("GET", f"/calendars/{quote(cal.id, safe='')}/events", params=params)
        return [self._event(cal, i) for i in data.get("items", []) if i.get("status") != "cancelled"]

    async def events(self, start: datetime, end: datetime) -> list[Event]:
        """Events overlapping [start, end) across the active calendars, sorted (all-day first per day)."""
        key = (start.isoformat(), end.isoformat())
        hit = self._cache.get(key)
        if hit and time.monotonic() - hit[0] < CACHE_SECONDS:
            return hit[1]
        task = self._inflight.get(key)
        if task is None:  # the briefing, the Today feed and a chat turn often ask for the same day at once
            task = self._inflight[key] = asyncio.ensure_future(self._fetch(key, start, end, self._changes))
            task.add_done_callback(lambda t: t.cancelled() or t.exception())  # never "not retrieved"
        return await asyncio.shield(task)  # one caller giving up does not cancel it for the others

    async def _fetch(self, key: tuple[str, str], start: datetime, end: datetime, changes: int) -> list[Event]:
        """`changes`: the change count when the listing was asked for."""
        try:
            cals = await self.active()
            lists = await asyncio.gather(*(self._list_one(c, start, end) for c in cals))
        finally:
            if self._inflight.get(key) is asyncio.current_task():
                del self._inflight[key]
        out = sorted((e for lst in lists for e in lst), key=lambda e: _sort_key(e, self.tz))
        for e in out:
            self._cal_of[e.id] = e.calendar_id
        if changes == self._changes:
            now = time.monotonic()
            self._cache = {k: v for k, v in self._cache.items() if now - v[0] < CACHE_SECONDS}
            self._cache[key] = (now, out)
        return out

    def today(self) -> date:
        return datetime.now(self.tz).date()

    async def day(self, d: date) -> list[Event]:
        start = datetime(d.year, d.month, d.day, tzinfo=self.tz)
        return await self.events(start, start + timedelta(days=1))

    def calendar_of(self, event_id: str) -> str | None:
        return self._cal_of.get(event_id)

    async def get(self, cal_id: str, event_id: str) -> Event:
        data = await self._req("GET", f"/calendars/{quote(cal_id, safe='')}/events/{quote(event_id)}")
        return self._event(Cal(cal_id, self._name(cal_id)), data)

    async def create(self, cal_id: str, body: dict[str, Any]) -> Event:
        data = await self._req("POST", f"/calendars/{quote(cal_id, safe='')}/events", json=body)
        self._changed()
        ev = self._event(Cal(cal_id, self._name(cal_id)), data)
        self._cal_of[ev.id] = cal_id
        return ev

    async def update(self, cal_id: str, event_id: str, patch: dict[str, Any]) -> Event:
        path = f"/calendars/{quote(cal_id, safe='')}/events/{quote(event_id)}"
        data = await self._req("PATCH", path, json=patch)
        self._changed()
        return self._event(Cal(cal_id, self._name(cal_id)), data)

    async def delete(self, cal_id: str, event_id: str) -> None:
        await self._req("DELETE", f"/calendars/{quote(cal_id, safe='')}/events/{quote(event_id)}")
        self._changed()
        self._cal_of.pop(event_id, None)
