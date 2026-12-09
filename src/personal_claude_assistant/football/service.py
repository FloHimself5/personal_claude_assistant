"""Per configured club: resolve the team in each league for the current season, merge matches, format."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, tzinfo
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from .client import KV, OpenLigaClient, season_of
from .format import Match, parse, pick, team_lines

log = logging.getLogger(__name__)

BERLIN = ZoneInfo("Europe/Berlin")


class FootballService:
    def __init__(
        self,
        teams: list[Any],
        kv: KV | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        tz: tzinfo | None = None,
    ) -> None:
        """teams: config.FootballTeamConfig items (``team``, ``leagues``)."""
        self.teams = teams
        self.client = OpenLigaClient(kv, transport)
        self.tz = tz or BERLIN

    async def _matches(self, name: str, leagues: list[str], season: int) -> list[Match]:
        async def one(league: str) -> list[Match]:
            try:
                team = await self.client.team(league, season, name)
                if team is None:
                    return []
                return [parse(m, team[0]) for m in await self.client.team_matches(league, season, team)]
            except Exception as e:  # network, API change: skip this league
                log.warning("football %s/%s unavailable: %s", league, season, type(e).__name__)
                return []

        return [m for ms in await asyncio.gather(*(one(lg) for lg in leagues)) for m in ms]

    async def lines(self, now: datetime | None = None) -> list[str]:
        """Last result (within a week) + next fixture per club; [] when nothing relevant/unavailable."""
        now = (now or datetime.now(self.tz)).astimezone(self.tz)
        season = season_of(now.date())
        out: list[str] = []
        for t in self.teams:
            matches = await self._matches(t.team, list(t.leagues), season)
            if now.month == 6:  # summer break: next season's fixtures may already be out
                matches += await self._matches(t.team, list(t.leagues), season + 1)
            last, nxt = pick(matches, now)
            out += team_lines(t.team, last, nxt, now, self.tz)
        return out
