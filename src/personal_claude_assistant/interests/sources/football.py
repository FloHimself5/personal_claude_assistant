"""Football source (OpenLigaDB, free, no key): wraps the football/ client for `team` interests.

Events: the last result (past week), the next match (today -> `match_today`, else `match_soon`) and a table
position change (league tables only; shown for 3 days after the change). OpenLigaDB has no transfer feed,
so transfers are not covered. Only the club's public name goes out (the same calls as /football)."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, tzinfo
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from ...football.client import KV, OpenLigaClient, season_of
from ...football.format import Match, parse, pick
from ..model import Event, Interest

NAME = "openligadb"
DEFAULT_LEAGUES = ["bl1", "bl2", "bl3", "dfb"]
TABLE_DAYS = 3
MATCH_H = 2
"""A match counts as over ~2 h after kickoff (the result's timestamp)."""


def leagues_of(interest: Interest) -> list[str]:
    ids = interest.source_ids.get(NAME) or {}
    return list(ids.get("leagues") or DEFAULT_LEAGUES)


def _ordinal(n: int) -> str:
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


class FootballSource:
    name = NAME
    kinds = ("team",)
    interval = 3 * 3600.0

    def __init__(
        self, kv: KV | None, transport: httpx.AsyncBaseTransport | None = None, tz: tzinfo | None = None
    ) -> None:
        self.kv = kv
        self.client = OpenLigaClient(kv, transport)
        self.tz = tz or ZoneInfo("Europe/Berlin")

    async def _league(
        self, league: str, season: int, name: str
    ) -> tuple[list[Match], tuple[int, str] | None]:
        team = await self.client.team(league, season, name)
        if team is None:
            return [], None
        return [parse(m, team[0]) for m in await self.client.team_matches(league, season, team)], team

    async def poll(self, interest: Interest, now: datetime) -> list[Event]:
        now = now.astimezone(self.tz) if now.tzinfo else now.replace(tzinfo=self.tz)
        season = season_of(now.date())
        leagues = leagues_of(interest)
        res = await asyncio.gather(
            *(self._league(lg, season, interest.name) for lg in leagues), return_exceptions=True
        )
        errors = [r for r in res if isinstance(r, BaseException)]
        if errors and len(errors) == len(res):
            raise errors[0]
        matches: list[Match] = []
        found: dict[str, tuple[int, str]] = {}
        for lg, r in zip(leagues, res, strict=True):
            if isinstance(r, BaseException):
                continue
            matches += r[0]
            if r[1] is not None:
                found[lg] = r[1]
        last, nxt = pick(matches, now)
        out = [e for e in (self._result(interest, last), self._next(interest, nxt, now)) if e]
        for lg, team in found.items():
            if lg != "dfb":
                out += await self._table(interest, lg, season, team, now)
        return out

    def _result(self, it: Interest, m: Match | None) -> Event | None:
        if m is None:
            return None
        gf, ga = m.goals_for or 0, m.goals_against or 0
        verb = "won" if gf > ga else "lost" if gf < ga else "drew"
        where = "vs" if m.home else "at"
        return Event(
            it.id, "result", f"{it.name} {verb} {gf}–{ga} {where} {m.opponent} ({m.competition})",
            (m.kickoff + timedelta(hours=MATCH_H)).timestamp(), f"{m.kickoff:%Y%m%d%H%M}-{m.opponent}", NAME,
            payload={"spoiler_title": f"{it.name}: the result is in. Open to see.", "score": f"{gf}–{ga}"},
        )  # fmt: skip

    def _next(self, it: Interest, m: Match | None, now: datetime) -> Event | None:
        if m is None:
            return None
        when = m.kickoff.astimezone(self.tz)
        today = when.date() == now.date()
        live = " (live)" if m.kickoff <= now else ""
        day = "today" if today else f"{when:%a %d.%m.}"
        where = "vs" if m.home else "at"
        return Event(
            it.id, "match_today" if today else "match_soon",
            f"{it.name} play {day} {when:%H:%M}{live} {where} {m.opponent} ({m.competition})",
            m.kickoff.timestamp(), f"{m.kickoff:%Y%m%d%H%M}-{m.opponent}", NAME,
        )  # fmt: skip

    async def _table(
        self, it: Interest, league: str, season: int, team: tuple[int, str], now: datetime
    ) -> list[Event]:
        try:
            rows: list[dict[str, Any]] = await self.client._get(f"/getbltable/{league}/{season}") or []
        except Exception:
            return []  # a cup or an unavailable table: no table events
        pos = next((n for n, r in enumerate(rows, 1) if r.get("teamInfoId") == team[0]), None)
        if pos is None or self.kv is None:
            return []
        key = f"interests:table:{it.id}:{league}:{season}"
        old = (self.kv.get(key) or "").split("|")
        prev, changed_ts = (int(old[0]), float(old[2])) if len(old) == 3 and old[0] else (None, 0.0)
        if prev is None:
            self.kv.set(key, f"{pos}|{pos}|0")
            return []
        if prev != pos:
            changed_ts = now.timestamp()
            self.kv.set(key, f"{pos}|{prev}|{changed_ts}")
        else:
            prev = int(old[1]) if old[1] else pos
        if prev == pos or now.timestamp() - changed_ts > TABLE_DAYS * 86400:
            return []
        trend = "up" if pos < prev else "down"
        return [
            Event(
                it.id, "table", f"{it.name} {trend} to {_ordinal(pos)} in the table (was {_ordinal(prev)})",
                changed_ts, f"{league}:{season}:{pos}", NAME,
            )
        ]  # fmt: skip
