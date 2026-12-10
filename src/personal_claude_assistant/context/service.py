"""Day context for Jarvis: at most one compact `[context: …]` line per conversation-day.

State lives in the kv table (prefix `context:`): on/off, mutes, per-chat day state, facts already given."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Awaitable, Callable
from datetime import date, datetime, timedelta, tzinfo
from typing import Any, Protocol

from .facts import Fact, compute_facts
from .glance import format_glance

log = logging.getLogger(__name__)

TOPICS = ("health", "calendar", "all")
SOURCE_TIMEOUT = 6.0
BUDGET_SECONDS = 1.5
"""A turn never waits longer than this for a source: stale cache or nothing, the fetch finishes later."""


class Kv(Protocol):
    def get(self, key: str) -> str | None: ...
    def set(self, key: str, value: str) -> None: ...
    def delete(self, key: str) -> None: ...


class ContextService:
    def __init__(
        self,
        kv: Kv,
        *,
        health: Any | None = None,
        calendar: Any | None = None,
        weather: Callable[[], Awaitable[dict[str, Any] | None]] | None = None,
        tz: tzinfo | None = None,
        private_chats: set[str] | None = None,
        private_only: bool = True,
        enabled: bool = True,
        remarks: bool = True,
        todos: Any | None = None,
        cache_seconds: float = 900,
        budget_seconds: float = BUDGET_SECONDS,
        clock: Callable[[], float] = time.monotonic,
        place: Callable[[], str | None] | None = None,
    ) -> None:
        """health: HealthService (`days(n)`); calendar: GoogleCalendarClient (`day(d)`);
        private_chats: session keys of the configured main channels (DMs are always private).
        remarks: False = never a `[context: …]` line (the glance block still works); todos: TodoStore."""
        self.kv = kv
        self.health = health
        self.calendar = calendar
        self.weather = weather
        self.tz = tz
        self.private_chats = private_chats or set()
        self.private_only = private_only
        self.default_enabled = enabled
        self.remarks = remarks
        self.todos = todos
        self.cache_seconds = cache_seconds
        self.budget_seconds = budget_seconds
        self.clock = clock
        self.place = place
        """Current zone name (location service) for the glance's "at <zone>"; None = unknown."""
        self._cache: dict[str, tuple[float, Any]] = {}
        self._inflight: dict[str, asyncio.Task[Any]] = {}

    # --- switches --------------------------------------------------------------------------------

    @property
    def enabled(self) -> bool:
        v = self.kv.get("context:enabled")
        return self.default_enabled if v is None else v == "1"

    def set_enabled(self, on: bool) -> None:
        self.kv.set("context:enabled", "1" if on else "0")
        if on:
            for t in TOPICS:
                self.kv.delete(f"context:mute:{t}")

    def mute(self, topic: str, days: int, today: date) -> str:
        if topic not in TOPICS:
            return f"Unknown topic '{topic}' (health|calendar|all)."
        days = max(0, min(int(days), 365))
        if days == 0:
            self.kv.delete(f"context:mute:{topic}")
            return f"Unmuted {topic}."
        until = today + timedelta(days=days)
        self.kv.set(f"context:mute:{topic}", until.isoformat())
        return f"Muted {topic} context until {until.isoformat()}."

    def muted(self, topic: str, today: date) -> bool:
        for t in (topic, "all"):
            until = self.kv.get(f"context:mute:{t}")
            if until and today.isoformat() < until:
                return True
        return False

    def status(self, now: datetime) -> str:
        today = self.local(now).date()
        until = {t: self.kv.get(f"context:mute:{t}") or "" for t in TOPICS}
        mutes = [f"{t} until {u}" for t, u in until.items() if today.isoformat() < u]
        state = "on" if self.enabled else "off"
        scope = "private chats only" if self.private_only else "all chats"
        return f"Day context: {state} ({scope}). Mutes: {', '.join(mutes) or 'none'}."

    # --- the line --------------------------------------------------------------------------------

    def local(self, now: datetime) -> datetime:
        return now.astimezone(self.tz) if self.tz is not None or now.tzinfo is not None else now

    def is_private(self, chat_key: str, is_dm: bool) -> bool:
        return is_dm or chat_key in self.private_chats or not self.private_only

    async def line(self, chat_key: str, now: datetime, *, is_dm: bool = False) -> str | None:
        """The `[context: …]` line for a user turn, or None. Never raises."""
        try:
            return await self._line(chat_key, self.local(now), is_dm)
        except Exception:
            log.exception("day context failed")
            return None

    async def _line(self, chat_key: str, now: datetime, is_dm: bool) -> str | None:
        if not self.remarks or not self.enabled or not self.is_private(chat_key, is_dm):
            return None
        if self.muted("time", now.date()):
            return None
        today = now.date().isoformat()
        state_key = f"context:day:{chat_key}"
        state = _load(self.kv.get(state_key))
        if state.get("date") != today:
            state = {"date": today, "seen": False, "injected": False}
        given_key = f"context:given:{today}"
        given = set(_load(self.kv.get(given_key)).get("ids", []))

        first = not state["seen"]
        need_sources = first or not state["injected"]
        days, events, weather, ok = (None, None, None, True)
        if need_sources:
            days, events, weather, ok = await self._sources(now)
        facts = [f for f in compute_facts(now, days, events, weather) if not self.muted(f.topic, now.date())]
        facts = self._episodes(facts, days)
        new = [f for f in facts if f.id not in given]
        if first:
            pick = new
        else:
            allowed = {"late_reply"} if state["injected"] else {"late_reply", "next_event"}
            pick = [f for f in new if f.key in allowed]

        if first and ok:
            state["seen"] = True
        if any(f.key != "late_reply" for f in pick):
            state["injected"] = state["seen"] = True
        self.kv.set(state_key, json.dumps(state))
        if not pick:
            return None
        self.kv.set(given_key, json.dumps({"ids": sorted(given | {f.id for f in pick})}))
        if any(f.key == "rhr_up" for f in pick):
            self.kv.set("context:rhr_episode", "1")
        return "[context: " + " · ".join(str(f) for f in pick) + "]"

    async def remark(self, now: datetime) -> str | None:
        """Today's day-context facts as one line (no model call, no state changes: Jarvis's own
        `[context: …]` injection is unaffected). None when off or nothing to say. Never raises."""
        if not self.remarks or not self.enabled:
            return None
        try:
            now = self.local(now)
            days, events, weather, _ = await self._sources(now)
            facts = compute_facts(now, days, events, weather)
            facts = [f for f in facts if not self.muted(f.topic, now.date())]
            if self.kv.get("context:rhr_episode"):
                facts = [f for f in facts if f.key != "rhr_up"]
        except Exception:
            log.exception("day context remark failed")
            return None
        return " · ".join(str(f) for f in facts) or None

    def _episodes(self, facts: list[Fact], days: list[Any] | None) -> list[Fact]:
        """rhr_up once per episode: suppressed while flagged, flag cleared once the rise is over."""
        if days is None:  # unknown: keep the flag, drop nothing (no health facts anyway)
            return facts
        if any(f.key == "rhr_up" for f in facts):
            if self.kv.get("context:rhr_episode"):
                return [f for f in facts if f.key != "rhr_up"]
        else:
            self.kv.delete("context:rhr_episode")
        return facts

    # --- glance --------------------------------------------------------------------------------

    async def glance(self, chat_key: str, now: datetime, *, is_dm: bool = False) -> str | None:
        """`[glance: …]` block (open todos, next events) for private chats; ignores /context off.
        None when empty. Never raises."""
        try:
            now = self.local(now)
            if not self.is_private(chat_key, is_dm):
                return None
            todos = self.todos.list("open") if self.todos is not None else []
            events: list[Any] = []
            if self._calendar_ok():
                d = now.date()
                self._prune(d)
                tomorrow = d + timedelta(days=1)
                days = await asyncio.gather(
                    self._cached(f"calendar:{d}", lambda: self.calendar.day(d)),
                    self._cached(f"calendar:{tomorrow}", lambda: self.calendar.day(tomorrow)),
                )
                events = [e for r in days if r is not _FAILED and r for e in r]
            place = self.place() if self.place is not None else None
            return format_glance(now, todos, events, place)
        except Exception:
            log.exception("glance failed")
            return None

    def invalidate_calendar(self) -> None:
        """Drop cached calendar lookups (call after an event was created/changed/deleted)."""
        self._cache = {k: v for k, v in self._cache.items() if not k.startswith("calendar:")}

    # --- sources -------------------------------------------------------------------------------

    def _prune(self, d: date) -> None:
        """Drop cache entries of past days (keys end in an ISO date)."""
        self._cache = {k: v for k, v in self._cache.items() if k.rsplit(":", 1)[-1] >= str(d)}

    async def _sources(self, now: datetime) -> tuple[Any, Any, Any, bool]:
        d = now.date()
        self._prune(d)
        results = await asyncio.gather(
            self._cached(f"health:{d}", self._health) if self.health is not None else _none(),
            self._cached(f"calendar:{d}", lambda: self.calendar.day(d)) if self._calendar_ok() else _none(),
            self._cached(f"weather:{d}", self.weather) if self.weather is not None else _none(),
        )
        ok = all(r is not _FAILED for r in results)
        h, c, w = (None if r is _FAILED else r for r in results)
        return h, c, w, ok

    def _calendar_ok(self) -> bool:
        if self.calendar is None:
            return False
        tokens = getattr(self.calendar, "tokens", None)
        return bool(getattr(tokens, "available", lambda: True)())

    async def _health(self) -> Any:
        return await self.health.days(15)

    async def _cached(self, key: str, fetch: Callable[[], Awaitable[Any]]) -> Any:
        """Fresh cache hit, else fetch (one in flight per key) for at most budget_seconds; on timeout
        the stale value (or _FAILED) and the fetch completes in the background for the next turn."""
        hit = self._cache.get(key)
        if hit and self.clock() - hit[0] < self.cache_seconds:
            return hit[1]
        task = self._inflight.get(key)
        if task is None:
            task = asyncio.create_task(self._fetch(key, fetch))
            self._inflight[key] = task
        try:
            return await asyncio.wait_for(asyncio.shield(task), self.budget_seconds)
        except TimeoutError:
            log.info("day context: %s slow, using %s", key, "stale cache" if hit else "nothing")
            return hit[1] if hit else _FAILED

    async def _fetch(self, key: str, fetch: Callable[[], Awaitable[Any]]) -> Any:
        try:
            value = await asyncio.wait_for(fetch(), SOURCE_TIMEOUT)
        except Exception as e:  # network, auth, timeout: no facts from this source
            log.warning("day context: %s unavailable (%s)", key, type(e).__name__)
            value = _FAILED  # cached too: a dead source must not slow every message
        finally:
            self._inflight.pop(key, None)
        self._cache[key] = (self.clock(), value)
        return value


_FAILED = object()


async def _none() -> None:
    return None


def _load(raw: str | None) -> dict[str, Any]:
    try:
        v = json.loads(raw) if raw else {}
    except ValueError:
        return {}
    return v if isinstance(v, dict) else {}
