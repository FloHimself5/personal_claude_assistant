"""Thin OpenLigaDB client: team lookup by name (cached in the KV store) and a team's season matches."""

from __future__ import annotations

from datetime import date
from typing import Any, Protocol
from urllib.parse import quote

import httpx

BASE_URL = "https://api.openligadb.de"


def season_of(day: date) -> int:
    """OpenLigaDB season = year the season starts (July onwards)."""
    return day.year if day.month >= 7 else day.year - 1


class KV(Protocol):
    def get(self, key: str) -> str | None: ...
    def set(self, key: str, value: str) -> None: ...


def pick_team(teams: list[dict[str, Any]], name: str) -> tuple[int, str] | None:
    """Exact team/short name (case-insensitive), else shortest team name containing it."""
    want = name.strip().lower()
    exact = [t for t in teams if want in (str(t.get("teamName")).lower(), str(t.get("shortName")).lower())]
    hits = exact or [t for t in teams if want in str(t.get("teamName") or "").lower()]
    if not hits:
        return None
    t = min(hits, key=lambda t: len(str(t["teamName"])))
    return int(t["teamId"]), str(t["teamName"])


class OpenLigaClient:
    def __init__(self, kv: KV | None = None, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.kv = kv
        self.transport = transport

    async def _get(self, path: str) -> Any:
        async with httpx.AsyncClient(base_url=BASE_URL, timeout=8, transport=self.transport) as c:
            r = await c.get(path)
            r.raise_for_status()
            return r.json()

    async def team(self, league: str, season: int, name: str) -> tuple[int, str] | None:
        """(team id, official name) in a league/season; misses are cached too (empty value)."""
        key = f"football:team:{league}:{season}:{name.strip().lower()}"
        cached = self.kv.get(key) if self.kv else None
        if cached is not None:
            tid, _, tname = cached.partition("\t")
            return (int(tid), tname) if tid else None
        found = pick_team(await self._get(f"/getavailableteams/{league}/{season}") or [], name)
        if self.kv:
            self.kv.set(key, f"{found[0]}\t{found[1]}" if found else "")
        return found

    async def team_matches(self, league: str, season: int, team: tuple[int, str]) -> list[dict[str, Any]]:
        tid, tname = team
        rows = await self._get(f"/getmatchdata/{league}/{season}/{quote(tname)}") or []
        return [m for m in rows if tid in (m["team1"]["teamId"], m["team2"]["teamId"])]
