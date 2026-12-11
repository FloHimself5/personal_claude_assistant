"""Match-day live mode (I6): while a followed club plays, poll the live match every ~2 min and keep one
live card per match for My day (score, minute, last goal). No push notifications; a spoiler interest only
shows "Live — tap to reveal". The window runs from `live_before_min` before kick-off to `live_after_min`
after it, or until the final whistle; then the normal result event takes over (the card is dropped and the
sources are polled once so the result reaches For you, deduped by its own key)."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, tzinfo
from typing import Any

from ..config import InterestsConfig
from ..football.client import OpenLigaClient, season_of
from .model import Event, Interest
from .sources.football import leagues_of

log = logging.getLogger("assistant")
MATCH_TYPES = ("match_today", "match_soon")


@dataclass
class LiveMatch:
    interest_id: int
    name: str
    opponent: str
    home: bool
    kickoff: float
    started: bool = False
    finished: bool = False
    home_goals: int = 0
    away_goals: int = 0
    minute: str = ""
    last_goal: str = ""
    league: str = ""

    def score(self) -> str:
        return f"{self.home_goals}–{self.away_goals}"

    def title(self, tz: tzinfo | None) -> str:
        pair = (self.name, self.opponent) if self.home else (self.opponent, self.name)
        if not self.started:
            return f"{pair[0]} vs {pair[1]} · kick-off {datetime.fromtimestamp(self.kickoff, tz):%H:%M}"
        return f"{pair[0]} {self.score()} {pair[1]} · {self.minute}"

    def as_dict(self, tz: tzinfo | None = None) -> dict[str, Any]:
        return {
            "interest_id": self.interest_id, "interest": self.name, "opponent": self.opponent,
            "home": self.home, "kickoff": datetime.fromtimestamp(self.kickoff, tz).isoformat(),
            "started": self.started, "finished": self.finished, "score": self.score(),
            "home_goals": self.home_goals, "away_goals": self.away_goals, "minute": self.minute,
            "last_goal": self.last_goal, "title": self.title(tz),
        }  # fmt: skip


def minute_of(elapsed_min: float) -> str:
    """OpenLigaDB has no live clock: estimate it from kick-off (15 min break after the 45th minute)."""
    m = int(elapsed_min)
    if m < 1:
        return "1'"
    if m <= 45:
        return f"{m}'"
    if m <= 60:
        return "HT"
    return f"{m - 15}'" if m - 15 <= 90 else "90+'"


def read(raw: dict[str, Any], it: Interest, kickoff: float, now: float, team_id: int) -> LiveMatch:
    """One raw OpenLigaDB match -> LiveMatch (score from the last goal, else the latest result)."""
    home = raw["team1"]["teamId"] == team_id
    opp = raw["team2" if home else "team1"]
    goals = sorted(raw.get("goals") or [], key=lambda g: g.get("goalID") or 0)
    results = sorted(raw.get("matchResults") or [], key=lambda r: r.get("resultOrderID") or 0)
    h = a = 0
    if goals:
        h, a = int(goals[-1].get("scoreTeam1") or 0), int(goals[-1].get("scoreTeam2") or 0)
    elif results:
        h, a = int(results[-1].get("pointsTeam1") or 0), int(results[-1].get("pointsTeam2") or 0)
    last = ""
    if goals:
        g = goals[-1]
        who = g.get("goalGetterName") or "goal"
        last = f"{who} {g['matchMinute']}'" if g.get("matchMinute") is not None else str(who)
    elapsed = (now - kickoff) / 60
    return LiveMatch(
        it.id, it.name, str(opp.get("shortName") or opp.get("teamName") or "?"), home, kickoff,
        started=elapsed >= 0, finished=bool(raw.get("matchIsFinished")),
        home_goals=h, away_goals=a, minute=minute_of(elapsed) if elapsed >= 0 else "",
        last_goal=last,
    )  # fmt: skip


class LiveTracker:
    """Holds the current live matches; `tick()` refreshes them (a network call only inside a window)."""

    def __init__(
        self,
        client: OpenLigaClient,
        events: Callable[[int], list[Event]],
        interests: Callable[[], list[Interest]],
        cfg: InterestsConfig,
        tz: tzinfo | None,
        on_finish: Callable[[], Awaitable[Any]] | None = None,
    ) -> None:
        self.client, self.events, self.interests = client, events, interests
        self.cfg, self.tz, self.on_finish = cfg, tz, on_finish
        self.matches: dict[int, LiveMatch] = {}
        self.done: set[tuple[int, float]] = set()

    def window(self, it: Interest, now: datetime) -> float | None:
        """Kick-off (epoch) of a match of this interest inside the live window, else None."""
        t = now.timestamp()
        lo, hi = t - self.cfg.live_after_min * 60, t + self.cfg.live_before_min * 60
        for e in self.events(it.id):
            if e.type in MATCH_TYPES and lo <= e.ts <= hi and (it.id, e.ts) not in self.done:
                return e.ts
        return None

    async def _fetch(self, it: Interest, kickoff: float, now: datetime) -> LiveMatch | None:
        season = season_of(now.date())
        for lg in leagues_of(it):
            team = await self.client.team(lg, season, it.name)
            if team is None:
                continue
            for raw in await self.client.team_matches(lg, season, team):
                ko = datetime.fromisoformat(str(raw["matchDateTimeUTC"]).replace("Z", "+00:00"))
                if abs(ko.timestamp() - kickoff) < 60:
                    m = read(raw, it, kickoff, now.timestamp(), team[0])
                    m.league = lg
                    return m
        return None

    async def tick(self, now: datetime | None = None) -> int:
        """Refresh every followed club in its window; returns how many live cards are showing."""
        now = now or datetime.now(self.tz).astimezone()
        finished = False
        for it in [i for i in self.interests() if i.kind == "team"]:
            ko = self.window(it, now)
            if ko is None:
                self.matches.pop(it.id, None)
                continue
            try:
                m = await self._fetch(it, ko, now)
            except Exception as e:  # keep the last card, retry next tick
                log.debug("interests: live poll for %s failed (%s)", it.name, type(e).__name__)
                continue
            if m is None:
                continue
            if m.finished:
                self.matches.pop(it.id, None)
                self.done.add((it.id, ko))
                finished = True
            else:
                self.matches[it.id] = m
        if finished and self.on_finish is not None:
            try:
                await self.on_finish()
            except Exception:
                log.exception("interests: poll after the final whistle failed")
        return len(self.matches)

    def items(self, interests: dict[int, Interest]) -> list[dict[str, Any]]:
        """My day cards: one per live match; spoiler interests only say "tap to reveal"."""
        out = []
        for m in sorted(self.matches.values(), key=lambda m: m.kickoff):
            it = interests.get(m.interest_id)
            if it is None:
                continue
            ko = datetime.fromtimestamp(m.kickoff, self.tz).isoformat()
            item: dict[str, Any] = {
                "time": ko, "kind": "interest", "done": False, "interest_id": it.id, "live": True,
                "spoiler": it.spoiler,
            }  # fmt: skip
            if it.spoiler:
                item["title"] = f"Live — tap to reveal · {it.name} vs {m.opponent}"
                item["detail"] = f"Live · {it.name}"
            else:
                item["title"] = m.title(self.tz)
                item["detail"] = f"Live · last goal: {m.last_goal}" if m.last_goal else "Live"
            out.append(item)
        return out
