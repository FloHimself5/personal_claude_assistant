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

log = logging.getLogger(__name__)

TOPICS = ("health", "calendar", "all")
SOURCE_TIMEOUT = 6.0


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
        cache_seconds: float = 600,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """health: HealthService (`days(n)`); calendar: GoogleCalendarClient (`day(d)`);
        private_chats: session keys of the configured main channels (DMs are always private)."""
        self.kv = kv
        self.health = health
        self.calendar = calendar
        self.weather = weather
        self.tz = tz
        self.private_chats = private_chats or set()
        self.private_only = private_only
        self.default_enabled = enabled
        self.cache_seconds = cache_seconds
        self.clock = clock
        self._cache: dict[str, tuple[float, Any]] = {}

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
        if not self.enabled or not self.is_private(chat_key, is_dm) or self.muted("time", now.date()):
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
        if not self.enabled:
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

    async def _sources(self, now: datetime) -> tuple[Any, Any, Any, bool]:
        d = now.date()
        self._cache = {k: v for k, v in self._cache.items() if k.endswith(str(d))}  # drop older days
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
        hit = self._cache.get(key)
        if hit and self.clock() - hit[0] < self.cache_seconds:
            return hit[1]
        try:
            value = await asyncio.wait_for(fetch(), SOURCE_TIMEOUT)
        except Exception as e:  # network, auth, timeout: no facts from this source
            log.warning("day context: %s unavailable (%s)", key, type(e).__name__)
            value = _FAILED  # cached too: a dead source must not slow every message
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
