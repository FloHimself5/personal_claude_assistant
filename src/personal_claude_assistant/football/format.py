"""Match rows -> briefing lines: last result (recent only) and next fixture per team."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, tzinfo
from typing import Any

RECENT = timedelta(days=7)
LIVE = timedelta(hours=3)


@dataclass
class Match:
    kickoff: datetime
    """Aware (UTC)."""
    home: bool
    opponent: str
    competition: str
    finished: bool
    goals_for: int | None = None
    goals_against: int | None = None


def _competition(m: dict[str, Any]) -> str:
    name = str(m.get("leagueName") or m.get("leagueShortcut") or "")
    return re.sub(r"\s*\d{4}/\d{2,4}$", "", name).strip()


def parse(m: dict[str, Any], team_id: int) -> Match:
    home = m["team1"]["teamId"] == team_id
    opp = m["team2" if home else "team1"]
    kickoff = datetime.fromisoformat(str(m["matchDateTimeUTC"]).replace("Z", "+00:00"))
    results = sorted(m.get("matchResults") or [], key=lambda r: r.get("resultOrderID") or 0)
    gf = ga = None
    if results:
        r = results[-1]
        p1, p2 = r.get("pointsTeam1"), r.get("pointsTeam2")
        gf, ga = (p1, p2) if home else (p2, p1)
    return Match(
        kickoff=kickoff,
        home=home,
        opponent=str(opp.get("shortName") or opp.get("teamName") or "?"),
        competition=_competition(m),
        finished=bool(m.get("matchIsFinished")),
        goals_for=gf,
        goals_against=ga,
    )


def pick(matches: list[Match], now: datetime) -> tuple[Match | None, Match | None]:
    """(last finished result within RECENT, next unfinished match incl. one in progress)."""
    done = [m for m in matches if m.finished and m.goals_for is not None and m.kickoff <= now]
    last = max(done, key=lambda m: m.kickoff, default=None)
    if last is not None and now - last.kickoff > RECENT:
        last = None
    ahead = [m for m in matches if not m.finished and m.kickoff >= now - LIVE]
    return last, min(ahead, key=lambda m: m.kickoff, default=None)


def _where(m: Match) -> str:
    return "vs" if m.home else "at"


def team_lines(team: str, last: Match | None, nxt: Match | None, now: datetime, tz: tzinfo) -> list[str]:
    today = now.astimezone(tz).date()
    out = []
    if last is not None:
        gf, ga = last.goals_for or 0, last.goals_against or 0
        wdl = "W" if gf > ga else "L" if gf < ga else "D"
        when = last.kickoff.astimezone(tz)
        out.append(
            f"{team}: {wdl} {gf}–{ga} {_where(last)} {last.opponent} "
            f"({'home' if last.home else 'away'}, {last.competition}, {when:%a %d.%m.})"
        )
    if nxt is not None:
        when = nxt.kickoff.astimezone(tz)
        is_today = when.date() == today
        day = "**TODAY**" if is_today else f"{when:%a %d.%m.}"
        live = " (live)" if nxt.kickoff <= now else ""
        prefix = "⚽ " if is_today else ""
        out.append(
            f"{prefix}{team} next: {day} {when:%H:%M}{live} {_where(nxt)} {nxt.opponent} "
            f"({'home' if nxt.home else 'away'}, {nxt.competition})"
        )
    return out
