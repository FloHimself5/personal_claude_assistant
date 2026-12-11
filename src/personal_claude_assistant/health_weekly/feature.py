"""One calm weekly health card: steps, sleep and activity of the last 7 days next to the 7 before.

No scores, no streaks, no goals: plain numbers and how they differ from last week. The data is the health
archive (`HealthService.days`); the workouts count comes from the `workouts` feature when it is active
(a safe optional lookup), else from the exercises Health Connect already delivered."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from datetime import date, datetime, timedelta
from pathlib import Path
from statistics import mean
from typing import Any

from ..config import HealthWeeklyConfig
from ..core.feature import BackgroundTask, Feature, FeatureContext
from ..core.interfaces import Card, CardSection
from ..health.format import dur
from ..health.models import DaySummary

log = logging.getLogger("assistant")

DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
Post = Callable[[str, Card], Awaitable[None]]


def _avg(days: list[DaySummary], attr: str) -> float | None:
    vals = [v for d in days if (v := getattr(d, attr))]
    return mean(vals) if vals else None


def _vs(cur: float, prev: float | None, *, minutes: bool = False) -> str:
    """A calm comparison phrase; empty without a previous week."""
    if not prev:
        return ""
    diff = cur - prev
    if abs(diff) / prev < 0.05:
        return " - about the same as the week before"
    more = "more" if diff > 0 else "less"
    amount = dur(round(abs(diff))) if minutes else f"{abs(diff) / prev * 100:.0f}%"
    return f" - {amount} {more} than the week before"


def _workout_stats(days: list[DaySummary]) -> tuple[int, int]:
    return sum(len(d.workouts) for d in days), sum(w.minutes for d in days for w in d.workouts)


def build_card(
    week: list[DaySummary], prev: list[DaySummary], workouts: tuple[int, int | None] | None = None
) -> tuple[str, Card] | None:
    """(text, card) or None when the week has nothing. `workouts` = (count this week, count before) from the
    workouts feature; None = use the exercises in the health data."""
    lines: list[str] = []
    if (steps := _avg(week, "steps")) is not None:
        total = sum(d.steps or 0 for d in week)
        lines.append(
            f"Steps: {total:,} in total, about {round(steps):,} a day{_vs(steps, _avg(prev, 'steps'))}"
        )
    if (sleep := _avg(week, "sleep_min")) is not None:
        lines.append(
            f"Sleep: about {dur(round(sleep))} a night{_vs(sleep, _avg(prev, 'sleep_min'), minutes=True)}"
        )
    n, mins = _workout_stats(week)
    pn, _ = _workout_stats(prev)
    if workouts is not None:
        n, pn = workouts[0], workouts[1] if workouts[1] is not None else pn
    if n or mins:
        extra = f", {dur(mins)} of movement" if mins else ""
        before = f" (week before: {pn})" if prev or workouts and workouts[1] is not None else ""
        lines.append(f"Workouts: {n}{extra}{before}")
    if (kcal := _avg(week, "kcal")) is not None:
        lines.append(f"Active energy: about {round(kcal):,} kcal a day{_vs(kcal, _avg(prev, 'kcal'))}")
    if not lines:
        return None
    text = "Your week in numbers\n" + "\n".join(lines)
    card = Card(
        title="Your week in numbers",
        subtitle=f"{len(week)} day(s) with data",
        kind="quiet",
        sections=[CardSection("This week", lines)],
        footer="Compared with the 7 days before. Just a look back.",
    )
    return text, card


class WeeklyHealth:
    def __init__(
        self,
        cfg: HealthWeeklyConfig,
        health: Any,
        post: Post,
        state_path: Path,
        workouts: Callable[[date, date], int | None] | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.cfg, self.health, self.post, self.state_path = cfg, health, post, state_path
        self.workouts = workouts
        self.clock = clock or (lambda: datetime.now().astimezone())

    def _last(self) -> str:
        try:
            return str(json.loads(self.state_path.read_text(encoding="utf-8")).get("last", ""))
        except (OSError, ValueError):
            return ""

    def due(self, now: datetime) -> bool:
        hh, mm = (int(x) for x in self.cfg.time.split(":"))
        if DAYS[now.weekday()] != self.cfg.day or (now.hour, now.minute) < (hh, mm):
            return False
        return self._last() != now.date().isoformat()

    def _count(self, start: date, end: date) -> int | None:
        if self.workouts is None:
            return None
        try:
            return self.workouts(start, end)
        except Exception:  # an optional lookup must never break the card
            log.exception("health weekly: workouts lookup failed")
            return None

    async def send(self, now: datetime | None = None) -> bool:
        now = now or self.clock()
        self.state_path.write_text(json.dumps({"last": now.date().isoformat()}), encoding="utf-8")
        today = now.date()
        days = await self.health.days(14)
        cut = (today - timedelta(days=6)).isoformat()
        week = [d for d in days if d.date >= cut]
        prev = [d for d in days if d.date < cut]
        w_now = self._count(today - timedelta(days=6), today)
        w_prev = self._count(today - timedelta(days=13), today - timedelta(days=7))
        built = build_card(week, prev, (w_now, w_prev) if w_now is not None else None)
        if built is None:
            return False
        await self.post(*built)
        return True

    async def run(self, stop: asyncio.Event, every: float = 300.0) -> None:
        while not stop.is_set():
            try:
                if self.due(self.clock()):
                    await self.send()
            except Exception:
                log.exception("weekly health card failed")
            try:
                await asyncio.wait_for(stop.wait(), every)
            except TimeoutError:
                pass


class HealthWeeklyFeature(Feature):
    name = "health_weekly"
    config_model = HealthWeeklyConfig
    config_section = "health_weekly"
    after = ("workouts",)  # its service is looked up at build time

    def __init__(self) -> None:
        self.svc: WeeklyHealth | None = None

    def build(self, ctx: FeatureContext, cfg: HealthWeeklyConfig) -> Any:
        health, notify = ctx.get("health"), ctx.notify
        if health is None or notify is None:
            return None

        async def post(text: str, card: Card) -> None:
            await notify.send(text, None, card=card, kind="report", open="today")

        self.svc = WeeklyHealth(
            cfg, health, post, ctx.data_dir / "health_weekly.json", workouts_lookup(ctx.get("workouts"))
        )
        return self.svc

    def background(self) -> list[BackgroundTask]:
        return [self.svc.run] if self.svc else []


def workouts_lookup(svc: Any) -> Callable[[date, date], int | None] | None:
    """Count of workouts in [start, end] from the optional `workouts` feature: it must offer
    `count_between(start, end)`; anything else (feature off, other shape) = no lookup."""
    fn = getattr(svc, "count_between", None) if svc is not None else None
    return fn if callable(fn) else None
