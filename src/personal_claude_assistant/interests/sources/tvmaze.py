"""TV source (TVmaze, free, no key) for `show` interests.

Events: an episode airing today/tonight or released today (`episode`, local time from the user's timezone),
a season premiere announced or near (`show_near`) and a show that ended/was cancelled (`show_ended`).
Only the show's public name goes out. The show id is resolved once (best match of the search) and kept in
`source_ids["tvmaze"]`; if the match was ambiguous the id is marked `ambiguous` and the user can fix it by
editing the interest's source id. Calls are paced (~20 per 10 s) and answers cached in memory.

Also keeps tonight's extra picks for the "Watch tonight" My day item (`watch_picks`): schedule entries that
share genres with the followed shows (only with two or more show interests)."""

from __future__ import annotations

import asyncio
import json
import re
import time
from collections import deque
from collections.abc import Awaitable, Callable
from datetime import date, datetime, timedelta, tzinfo
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from ..model import Event, Interest
from ..store import InterestsStore

NAME = "tvmaze"
BASE = "https://api.tvmaze.com"
RATE_CALLS, RATE_WINDOW = 20, 10.0
CACHE_TTL = 3600.0
PREMIERE_DAYS = 45
ENDED_DAYS = 30
MAX_PICKS = 2
PICKS_KEY = "interests:watch_picks"


def show_id(interest: Interest) -> int | None:
    ids = interest.source_ids.get(NAME) or {}
    return int(ids["id"]) if ids.get("id") else None


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def best_match(name: str, results: list[dict[str, Any]]) -> tuple[dict[str, Any], bool] | None:
    """Best search hit and whether it was ambiguous (no exact title match, or two exact ones)."""
    shows = [r for r in results if isinstance(r.get("show"), dict)]
    if not shows:
        return None
    exact = [r for r in shows if _norm(r["show"].get("name", "")) == _norm(name)]
    pool = exact or shows
    pool.sort(key=lambda r: -float(r.get("score") or 0))
    return pool[0]["show"], len(exact) != 1 and len(shows) > 1


def episode_tag(ep: dict[str, Any]) -> str:
    return f"S{ep.get('season')}E{ep.get('number')}"


def is_streaming(show: dict[str, Any]) -> bool:
    return not show.get("network") and bool(show.get("webChannel"))


class TvmazeSource:
    name = NAME
    kinds = ("show",)
    interval = 6 * 3600.0

    def __init__(
        self,
        store: InterestsStore | None,
        transport: httpx.AsyncBaseTransport | None = None,
        tz: tzinfo | None = None,
        country: str = "US",
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.store = store
        self.transport = transport
        self.tz = tz or ZoneInfo("Europe/Berlin")
        self.country = country
        self._clock, self._sleep = clock, sleep
        self._calls: deque[float] = deque()
        self._cache: dict[str, tuple[float, Any]] = {}

    # -- http -----------------------------------------------------------------------------------------
    async def _pace(self) -> None:
        while True:
            now = self._clock()
            while self._calls and now - self._calls[0] >= RATE_WINDOW:
                self._calls.popleft()
            if len(self._calls) < RATE_CALLS:
                self._calls.append(now)
                return
            await self._sleep(RATE_WINDOW - (now - self._calls[0]) + 0.01)

    async def _get(self, path: str, **params: Any) -> Any:
        key = path + "?" + "&".join(f"{k}={v}" for k, v in sorted(params.items()))
        hit = self._cache.get(key)
        if hit and self._clock() - hit[0] < CACHE_TTL:
            return hit[1]
        for attempt in range(2):
            await self._pace()
            async with httpx.AsyncClient(base_url=BASE, timeout=15, transport=self.transport) as c:
                r = await c.get(path, params=params)
            if r.status_code == 429 and attempt == 0:
                await self._sleep(RATE_WINDOW)
                continue
            r.raise_for_status()
            data = r.json()
            self._cache[key] = (self._clock(), data)
            return data

    # -- resolve --------------------------------------------------------------------------------------
    async def resolve(self, interest: Interest) -> int | None:
        """The show id, looked up once and stored on the interest."""
        if (sid := show_id(interest)) is not None:
            return sid
        found = best_match(interest.name, await self._get("/search/shows", q=interest.name) or [])
        if found is None:
            return None
        show, ambiguous = found
        if self.store is not None:
            ids = dict(interest.source_ids)
            ids[NAME] = {"id": show["id"], "name": show.get("name", ""), "ambiguous": ambiguous}
            interest.source_ids = ids
            self.store.update(interest.id, source_ids=ids)
        return int(show["id"])

    # -- poll -----------------------------------------------------------------------------------------
    def _at(self, ep: dict[str, Any]) -> datetime | None:
        stamp = ep.get("airstamp")
        if not stamp:
            return None
        try:
            return datetime.fromisoformat(stamp).astimezone(self.tz)
        except ValueError:
            return None

    async def poll(self, interest: Interest, now: datetime) -> list[Event]:
        now = now.astimezone(self.tz) if now.tzinfo else now.replace(tzinfo=self.tz)
        sid = await self.resolve(interest)
        if sid is None:
            return []
        show = await self._get(f"/shows/{sid}", embed="episodes")
        eps = (show.get("_embedded") or {}).get("episodes") or []
        out = self._episodes(interest, show, eps, now) + self._seasons(interest, eps, now)
        out += self._ended(interest, show, eps, now)
        if self.store is not None:
            self.store.set(f"interests:genres:{interest.id}", json.dumps(show.get("genres") or []))
            await self._picks(now)
        return out

    def _episodes(
        self, it: Interest, show: dict[str, Any], eps: list[dict[str, Any]], now: datetime
    ) -> list[Event]:
        out = []
        streaming = is_streaming(show)
        for ep in eps:
            when = self._at(ep)
            if when is None or when.date() != now.date():
                continue
            tag = episode_tag(ep)
            clock = "" if streaming else f" {when:%H:%M}"
            word = "released today" if streaming else "tonight" if when.hour >= 17 else "today"
            title = f"{it.name} {tag}"
            if ep.get("name"):
                title += f" “{ep['name']}”"
            out.append(
                Event(
                    it.id, "episode", f"{title} {word}{clock}", when.timestamp(), str(ep.get("id")), NAME,
                    str(ep.get("url") or ""),
                    payload={
                        "spoiler_title": f"{it.name} {tag} {word}{clock}",
                        "tag": tag, "streaming": streaming, "when": word, "time": f"{when:%H:%M}",
                    },
                )
            )  # fmt: skip
        return out

    def _seasons(self, it: Interest, eps: list[dict[str, Any]], now: datetime) -> list[Event]:
        """Premiere of a season (or the first one) still ahead: announced / near."""
        aired = {int(e["season"]) for e in eps if (w := self._at(e)) and w <= now and e.get("season")}
        out = []
        for ep in eps:
            when = self._at(ep)
            season = ep.get("season")
            if when is None or not season or ep.get("number") != 1 or when.date() <= now.date():
                continue
            if int(season) in aired or when - now > timedelta(days=PREMIERE_DAYS):
                continue
            first = not aired and int(season) == 1
            title = f"{it.name} {'premieres' if first else f'season {season} starts'} {when:%a %d.%m.}"
            out.append(
                Event(
                    it.id, "show_near", title, when.timestamp(), f"s{season}", NAME, str(ep.get("url") or ""),
                    payload={"spoiler_title": title, "season": season},
                )
            )  # fmt: skip
        return out

    def _ended(
        self, it: Interest, show: dict[str, Any], eps: list[dict[str, Any]], now: datetime
    ) -> list[Event]:
        if str(show.get("status", "")).lower() != "ended":
            return []
        last = max((w for e in eps if (w := self._at(e))), default=None)
        if last is None or now - last > timedelta(days=ENDED_DAYS):
            return []
        title = f"{it.name} has ended"
        return [
            Event(
                it.id, "show_ended", title, last.timestamp(), "ended", NAME, payload={"spoiler_title": title}
            )
        ]

    # -- watch tonight picks --------------------------------------------------------------------------
    async def _picks(self, now: datetime) -> None:
        """Up to two schedule entries for tonight that share genres with the followed shows."""
        assert self.store is not None
        shows = [i for i in self.store.all() if i.kind == "show" and i.status == "active"]
        day = now.date().isoformat()
        if len(shows) < 2:
            self.store.set(PICKS_KEY, json.dumps({"day": day, "picks": []}))
            return
        genres: set[str] = set()
        for s in shows:
            genres |= set(json.loads(self.store.get(f"interests:genres:{s.id}") or "[]"))
        sig = "|".join(sorted(genres))
        old = json.loads(self.store.get(PICKS_KEY) or "{}")
        if old.get("day") == day and old.get("sig") == sig:
            return
        picks: list[dict[str, Any]] = []
        followed = {_norm(s.name) for s in shows}
        if genres:
            scored = []
            for ep in await self._schedule(now.date()):
                sh = ep.get("show") or (ep.get("_embedded") or {}).get("show") or {}
                when = self._at(ep)
                if (
                    not sh
                    or when is None
                    or when.date() != now.date()
                    or _norm(sh.get("name", "")) in followed
                ):
                    continue
                shared = len(genres & set(sh.get("genres") or []))
                if shared:
                    rating = float((sh.get("rating") or {}).get("average") or 0)
                    scored.append((shared, rating, sh, ep, when))
            scored.sort(key=lambda t: (-t[0], -t[1]))
            seen: set[str] = set()
            for _, _, sh, ep, when in scored:
                if sh["name"] in seen:
                    continue
                seen.add(sh["name"])
                picks.append(
                    {"show": sh["name"], "tag": episode_tag(ep), "time": f"{when:%H:%M}",
                     "streaming": is_streaming(sh), "ts": when.timestamp()}
                )  # fmt: skip
                if len(picks) >= MAX_PICKS:
                    break
        self.store.set(PICKS_KEY, json.dumps({"day": day, "sig": sig, "picks": picks}))

    async def _schedule(self, day: date) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for path in ("/schedule", "/schedule/web"):
            try:
                out += await self._get(path, country=self.country, date=day.isoformat()) or []
            except httpx.HTTPError:
                continue
        return out
