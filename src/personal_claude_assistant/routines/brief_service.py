"""brief2 delivery on the RoutineService: B11 prepare + wake, B12 commute anchor + nudge, B04 hero data,
B50 evening shutdown, B51 Monday edition, B52 travel day. Mixed into ``RoutineService``."""

from __future__ import annotations

import logging
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any

from ..core.autonomy_service import autonomy
from ..core.card_list import brief_summary_card
from ..core.device_actions import action_card, set_alarm
from ..core.interfaces import (
    ActionCallback,
    Card,
    CardButton,
    CardSection,
    OutgoingMessage,
    send_with_actions,
)
from ..core.notice import make_notice
from . import brief_editions as editions
from . import brief_timing as timing
from . import calm_morning as calm
from .brief import HEADINGS, WHY, Action, build_brief
from .brief_rules import hm, mins, timed
from .brief_timing import BriefDay, DayState
from .collectors import BRIEF2_EXTRA, BRIEF2_FRESH, BRIEF2_SKIP, REGISTRY, collect, destination_weather

log = logging.getLogger(__name__)

EVENING_CHOICES = 4


BRIEF = make_notice("report", "for_you", "today")
"""The briefing: a report that is for you (not held for a digest), opens Today."""


class Brief2Mixin:
    """Needs from the host: cfg, base_ctx, prefs, channel, _now, _post, _spawn, target, _over_budget,
    _absorb_held, _mail_facts, _mail_report, _brief_actions, _remember_leads, report_url, agent."""

    cfg: Any
    base_ctx: Any
    prefs: Any
    channel: Any
    agent: Any
    compose_model: Any
    report_url: Any
    _prepared: tuple[str, dict[str, Any]] | None = None
    _nudge_checked: datetime | None = None

    # --- state ---------------------------------------------------------------------------------

    @property
    def day_state(self) -> DayState:
        return DayState(self.base_ctx.kv)

    def wake_enabled(self) -> bool:
        b = self.cfg.briefing
        return b.enabled and b.style == "brief2" and b.wake_delivery

    def folds_night(self) -> bool:
        """The night shift may fold its morning card into the brief: brief2 is on and not yet delivered."""
        b = self.cfg.briefing
        if not (b.enabled and b.style == "brief2"):
            return False
        return not self.day_state.get(self._now().date()).delivered

    def person(self, person: str = "default") -> str:
        return self.cfg.briefing.person if person == "default" else person

    # --- B11: prepare ------------------------------------------------------------------------------

    async def _prepare(self) -> None:
        """05:30: collect the facts and hold them until the wake event (or the fallback time)."""
        now = self._now()
        day = self.day_state.get(now.date())
        if day.delivered or day.prepared:
            return
        ctx = replace(self.base_ctx, now=now, mail=lambda: self._mail_facts(False))
        facts = await collect("briefing", ctx, extra=BRIEF2_EXTRA, skip=BRIEF2_SKIP)
        self._prepared = (now.date().isoformat(), facts)
        day = self.day_state.get(now.date())
        day.prepared, day.leave = True, facts.get("leave")
        self.day_state.put(day)

    async def _facts(self, now: datetime, manual: bool) -> dict[str, Any]:
        ctx = replace(self.base_ctx, now=now, mail=lambda: self._mail_facts(manual))
        held = self._prepared
        if manual or held is None or held[0] != now.date().isoformat():
            return await collect("briefing", ctx, extra=BRIEF2_EXTRA, skip=BRIEF2_SKIP)
        facts = dict(held[1])
        fresh = await collect("briefing", ctx, extra=BRIEF2_EXTRA, skip=BRIEF2_SKIP, only=BRIEF2_FRESH)
        for k in BRIEF2_FRESH:  # time-critical facts replace the held ones (gone = gone)
            facts.pop(k, None)
        facts.update(fresh)
        return facts

    # --- A27: calm morning after a short night ----------------------------------------------------------

    def calm_morning(self, now: datetime) -> bool:
        """Today is a calm morning (last night's sleep clearly short, kind allowed to act): decided once the
        sleep data is there and kept for the day; the first time it is recorded in the done-log."""
        day = self.day_state.get(now.date())
        if "calm" in day.extra:
            return bool(day.extra["calm"])
        minutes = calm.last_night_sleep_min(self.base_ctx.health, now.date())
        if minutes is None:
            return False  # no sleep data yet: ask again at the next wake event / delivery
        auto = autonomy()
        d = auto.policy.decide(calm.KIND) if auto is not None else None
        short = calm.is_short(minutes, self.cfg.briefing.calm_sleep_hours)
        act = bool(short and d is not None and d.allowed)
        day.extra["calm"] = bool(act and d is not None and d.level != "ask")
        self.day_state.put(day)
        if act:
            self._spawn("calm_morning", self._calm_apply(minutes))
        return bool(day.extra["calm"])

    async def _calm_apply(self, minutes: int) -> None:
        auto = autonomy()
        if auto is None:
            return
        until = self.cfg.briefing.calm_hold_until
        await auto.propose(
            calm.KIND,
            {"slept_min": minutes},
            title=f"Short night ({calm.hours_text(minutes)}): calmer morning, notices held until {until}",
            source="routines",
        )

    def _calm_delivery(self, now: datetime) -> datetime:
        """When the held brief is delivered: `calm_delay_min` after the first wake event."""
        day = self.day_state.get(now.date())
        if raw := day.extra.get("calm_at"):
            return datetime.fromisoformat(raw)
        cfg = self.cfg.briefing
        end = timing.window(cfg)[1]
        at = now + timedelta(minutes=cfg.calm_delay_min)
        limit = datetime.combine(now.date(), datetime.min.time()) + timedelta(minutes=end - 1)
        at = min(at, limit)
        day.extra["calm_at"] = at.isoformat(timespec="minutes")
        self.day_state.put(day)
        return at

    # --- B11: wake event, B12: commute anchor --------------------------------------------------------

    def _claim(self, reason: str) -> bool:
        """Mark today's brief delivered (once per day); False when it already was."""
        now = self._now()
        day = self.day_state.get(now.date())
        if day.delivered:
            return False
        day.delivered, day.delivered_at = reason, now.isoformat(timespec="minutes")
        self.day_state.put(day)
        return True

    def wake(self, reason: str) -> dict[str, Any]:
        """The phone woke up: deliver the brief now (inside the wake window, once per day)."""
        if reason not in timing.REASONS:
            raise ValueError(f"reason must be one of: {', '.join(timing.REASONS)}")
        if not self.wake_enabled():
            return {"ok": True, "delivered": False, "why": "disabled"}
        now = self._now()
        if not timing.in_window(self.cfg.briefing, now):
            return {"ok": True, "delivered": False, "why": "outside_window"}
        if not self.day_state.get(now.date()).delivered and self.calm_morning(now):
            if now < self._calm_delivery(now):  # a short night: the brief comes a bit later (tick_brief)
                return {"ok": True, "delivered": False, "why": "calm_morning"}
        if not self._claim(reason):
            return {"ok": True, "delivered": False, "why": "already_delivered"}
        self._spawn("briefing_wake", self._brief2(reason=reason, claimed=True))
        return {"ok": True, "delivered": True, "why": reason}

    def tick_brief(self, now: datetime) -> None:
        """Every tick: the commute anchor delivers early, then one nudge if the leave-by moved."""
        if not self.wake_enabled():
            return
        day = self.day_state.get(now.date())
        cfg = self.cfg.briefing
        if not day.delivered and (raw := day.extra.get("calm_at")):
            if now >= datetime.fromisoformat(raw) and timing.in_window(cfg, now) and self._claim("calm"):
                self._spawn("briefing_calm", self._brief2(reason="calm", claimed=True))
                return
        if not day.delivered:
            at = timing.anchor_time(cfg, now, day.leave)
            if at and now >= at and timing.in_window(cfg, now) and self._claim("commute"):
                self._spawn("briefing_commute", self._brief2(reason="commute", claimed=True))
            return
        if day.nudged or not cfg.commute_anchor or not day.leave_at_brief or now.weekday() >= 5:
            return
        left = mins(day.leave_at_brief) - (now.hour * 60 + now.minute)
        if left < 0:
            day.nudged = True
            self.day_state.put(day)
            return
        last = self._nudge_checked
        if left <= timing.NUDGE_WINDOW_MIN and (
            last is None or (now - last).total_seconds() >= timing.RECHECK_SECONDS
        ):
            self._nudge_checked = now
            self._spawn("briefing_nudge", self._nudge(now))

    async def _nudge(self, now: datetime) -> None:
        day = self.day_state.get(now.date())
        fn = REGISTRY.get("leave")
        if fn is None or day.nudged:
            return
        fresh = await fn(replace(self.base_ctx, now=now), "briefing")
        text = timing.nudge_text(
            day.leave_at_brief, str((fresh or {}).get("time", "")), (fresh or {}).get("via", ""), now
        )
        if text is None:
            return
        if mins(fresh["time"]) - (now.hour * 60 + now.minute) > timing.NUDGE_LEAD_MIN:
            return  # moved, but not yet time to say so
        day.nudged = True
        self.day_state.put(day)
        await self.channel.send(
            OutgoingMessage(
                chat_id=await self.target(),
                text=text,
                card=Card(title=text, kind="quiet"),
                importance="normal",
                notice=make_notice("time_critical", open="route"),
            )
        )

    # --- the brief --------------------------------------------------------------------------------

    async def _brief2(self, manual: bool = False, reason: str = "latest", claimed: bool = False) -> None:
        now = self._now()
        if manual:
            self._claim("manual")  # a run by hand counts as the day's delivery
        elif not claimed and not self._claim(reason):
            return  # once per day: the wake event (or the commute) was first
        absorbed = await self._absorb_held()
        agent = None if await self._over_budget("briefing") else self.agent
        facts = await self._facts(now, manual)
        report = self._mail_report()
        today = now.date()
        extra = await self._edition(facts, now)
        quiet = self.calm_morning(now) or bool(self.day_state.get(today).extra.get("calm"))
        if quiet:
            extra.pop("ask_goals", None)  # a calm morning: no question to answer
        brief = await build_brief(
            facts,
            now,
            self.prefs,
            self.cfg.briefing,
            agent,
            self.compose_model,
            person=self.person(),
            absorbed=absorbed,
            report_url=self.report_url,
            can_block=self.base_ctx.calendar is not None,
            mail_needs_reply=len(report.needs_reply) if report else 0,
            calm=quiet,
            **extra,
        )
        if extra.get("ask_goals"):
            self.prefs.mark_goals_asked(today)
        day = self.day_state.get(today)
        day.leave_at_brief = str((brief.leave or {}).get("time", ""))
        day.extra["edition"] = "travel" if extra.get("travel") else "week" if extra.get("week") else "day"
        self.day_state.put(day)
        self._snapshot(brief, now, str(day.extra["edition"]))
        self._remember_leads(brief.card.subtitle.splitlines(), now)
        actions = {**self._draft_actions(), **self._brief_actions(brief.actions, brief.one)}
        brief.card.buttons = [CardButton(label) for label in actions] + brief.card.buttons
        await send_with_actions(
            self.channel,
            await self.target(),
            brief.text,
            actions,
            card=brief_summary_card(brief.card) if getattr(self.channel, "name", "") == "app" else brief.card,
            importance="normal",
            notice=BRIEF,
        )

    def _snapshot(self, brief: Any, now: datetime, edition: str) -> None:
        """What the app's Today hero shows: lead lines, sections and why, the leave-by, the closing line."""
        try:
            self.prefs.save_last(
                {
                    "date": now.date().isoformat(), "at": now.isoformat(timespec="minutes"),
                    "edition": edition, "title": brief.card.title, "leads": brief.lead_meta,
                    "leave": brief.leave, "closing": brief.closing,
                    "sections": brief.sections, "context": brief.context, "spoken": brief.spoken,
                    "switches": brief.switches,
                    "card_sections": [
                        {"key": s.key, "heading": s.heading, "lines": s.lines, "why": s.why}
                        for s in brief.card.sections
                    ],
                }
            )  # fmt: skip
        except Exception:
            log.exception("briefing: could not store the snapshot")

    # --- editions (B51 Monday, B52 travel) --------------------------------------------------------------

    async def _edition(self, facts: dict[str, Any], now: datetime) -> dict[str, Any]:
        out: dict[str, Any] = {}
        today = now.date()
        travel = self._travel(facts, now)
        if travel:
            out["travel"] = travel
            if place := travel.get("destination"):
                if dw := await destination_weather(replace(self.base_ctx, now=now), place):
                    facts["destination_weather"] = dw
        goals = self.prefs.goals(today)
        if goals:
            out["goals"] = goals
        if now.weekday() == 0 and not travel:
            if lines := await self._week_lines(now):
                out["week"] = lines + ([f"Goals: {' · '.join(goals)}"] if goals else [])
            if len(goals) < 3 and not self.prefs.goals_asked(today):
                todos = [t.text for t in self.base_ctx.todos.list("open")]
                if choices := editions.goal_choices(todos, 5):
                    out["ask_goals"] = choices
        return out

    def _travel(self, facts: dict[str, Any], now: datetime) -> dict[str, str] | None:
        extra = self.base_ctx.extra
        groups: list[dict[str, Any]] = []
        counts: list[dict[str, Any]] = []
        try:
            if (ex := extra.get("expenses")) is not None:
                groups = ex.store.groups()
            if (us := extra.get("us")) is not None:
                counts = us.countdowns(now.date(), 0)
        except Exception:
            log.exception("travel mode: sources unavailable")
        return editions.travel_mode(facts.get("events") or [], groups, counts, now.date())

    async def _week_events(self, start: datetime, days: int) -> dict[Any, list[dict[str, Any]]]:
        fn = REGISTRY["events"]
        out: dict[Any, list[dict[str, Any]]] = {}
        for i in range(days):
            d = start + timedelta(days=i)
            out[d.date()] = await fn(replace(self.base_ctx, now=d), "briefing") or []
        return out

    async def _week_lines(self, now: datetime) -> list[str]:
        if self.base_ctx.calendar is None:
            return []
        try:
            days = await self._week_events(now, 7)
            partner = None
            us = self.base_ctx.extra.get("us")
            if us is not None and hasattr(us, "partner_busy"):
                partner = {d: us.partner_busy(d) for d in days}
            return editions.week_shape(days, partner)
        except Exception:
            log.exception("week shape unavailable")
            return []

    async def _add_goal(self, text: str) -> None:
        goals = self.prefs.add_goal(text, self._now().date())
        await self._post(f"Goals this week: {' · '.join(goals)}")

    # --- B04: the Today hero -------------------------------------------------------------------------

    async def briefing_hero(self, refresh: bool = False) -> dict[str, Any]:
        """``briefing_today()`` plus today's lead lines (with `until`), sections + why, leave-by, prefs.

        `refresh`: re-check the leave-by now (delay) — the app polls this while the countdown runs."""
        now = self._now()
        out = self.briefing_today()
        snap = self.prefs.last(now.date())
        out.update(
            leads=snap.get("leads", []), sections=snap.get("sections", []), closing=snap.get("closing", ""),
            context=snap.get("context", ""), card_sections=snap.get("card_sections", []),
            switches=snap.get("switches", {}),
            edition=snap.get("edition", ""), leave=snap.get("leave"), prefs=self.prefs.get(self.person()),
            tomorrow=self.prefs.tomorrow(now.date() + timedelta(days=1)),
            delivered=self.day_state.get(now.date()).delivered,
        )  # fmt: skip
        if refresh and snap.get("leave") and (fn := REGISTRY.get("leave")):
            try:
                live = await fn(replace(self.base_ctx, now=now), "briefing")
            except Exception:
                live = None
            if live and live.get("time"):
                out["leave_live"] = {
                    **live, "delay_min": mins(live["time"]) - mins(str(snap["leave"]["time"])),
                }  # fmt: skip
        return out

    def briefing_spoken(self) -> dict[str, Any]:
        """``GET /briefing/spoken``: today's brief as short spoken sentences ("" before it exists)."""
        snap = self.prefs.last(self._now().date())
        return {"text": snap.get("spoken", ""), "at": snap.get("at")}

    def set_tomorrow(self, text: str) -> str:
        return self.prefs.set_tomorrow(text, self._now())

    # --- B50: evening shutdown ------------------------------------------------------------------------

    async def _evening2(self) -> None:
        now = self._now()
        today = now.date()
        ctx = replace(self.base_ctx, now=now)
        todos = self.base_ctx.todos
        done = [
            t.text
            for t in todos.list("done")
            if (w := ctx.local(t.done_at)) is not None and w.date() == today
        ]
        iso = today.isoformat()
        carried = [t.text for t in todos.list("open") if t.due and t.due[:10] <= iso]
        events = (
            (await REGISTRY["events"](replace(ctx, now=now + timedelta(days=1)), "evening"))
            if self.base_ctx.calendar
            else []
        )
        events = events or []
        ev = timed(events)
        if not (done or carried or events):
            return  # an empty day: no shutdown card
        first = ev[0] if ev else None
        leave = await self._tomorrow_leave(now)
        open_todos = [t.text for t in todos.list("open")]
        choices = editions.one_thing_choices(carried + open_todos, events, EVENING_CHOICES)
        alarm = editions.alarm_time(leave or (first["start"] if first else None), 60 if leave else 75)
        lines: list[CardSection] = []
        if done:
            lines.append(
                CardSection(
                    "Done today",
                    [f"✓ {x}" for x in done[:5]] + ([f"… +{len(done) - 5} more"] if len(done) > 5 else []),
                    key="done",
                )
            )
        if carried:
            lines.append(CardSection("Carried over", [f"↩ {x}" for x in carried[:5]], key="carried"))
        tom = [f"{e['start']}–{e['end']} {e['title']}" for e in ev[:4]] + [
            f"all day {e['title']}" for e in events if e.get("all_day")
        ][:2]
        if leave:
            tom.insert(0, f"Leave by {leave}")
        if tom:
            lines.append(CardSection("Tomorrow", tom, key="tomorrow"))
        subtitle = f"{len(done)} done · {len(carried)} carried over · " + (
            f"first: {first['start']}" if first else "tomorrow is open"
        )
        title = f"Evening — {now:%A}"
        actions: dict[str, ActionCallback] = {}
        card = Card(
            title=title,
            subtitle=subtitle,
            sections=lines,
            footer="Pick tomorrow's one thing:" if choices else "",
        )
        for c in choices:
            actions[f"One: {c[:36]}"] = lambda c=c: self._pick_tomorrow(c)
        if first or leave:
            actions[f"Set alarm {alarm}?"] = lambda a=alarm: self._offer_alarm(a)
        card.buttons = [CardButton(label) for label in actions]
        text = "\n".join([title, subtitle, *(f"{s.heading}: " + "; ".join(s.lines) for s in lines)])
        self._save_evening(card, now)
        await send_with_actions(
            self.channel, await self.target(), text, actions, card=card, importance="normal", notice=BRIEF
        )

    async def _tomorrow_leave(self, now: datetime) -> str | None:
        """Leave-by (HH:MM) of tomorrow's first located appointment, via the transit plan; None = unknown."""
        cal, transit = self.base_ctx.calendar, self.base_ctx.extra.get("transit")
        if cal is None or transit is None or not hasattr(transit, "trip_for_event"):
            return None
        try:
            for e in await cal.day(now.date() + timedelta(days=1)):
                if e.location and not e.all_day and (t := await transit.trip_for_event(e)):
                    return str(t.leave_by)[11:16] or None
        except Exception:
            log.exception("tomorrow's leave-by unavailable")
        return None

    def _save_evening(self, card: Card, now: datetime) -> None:
        try:
            self.prefs.save_last(
                {
                    "date": now.date().isoformat(), "at": now.isoformat(timespec="minutes"),
                    "edition": "evening", "title": card.title,
                    "leads": [{"text": card.subtitle, "kind": "evening", "until": None}],
                    "leave": None, "closing": "",
                    "sections": [
                        {"key": s.key, "heading": s.heading, "lines": s.lines, "why": ""}
                        for s in card.sections
                    ],
                }
            )  # fmt: skip
        except Exception:
            log.exception("evening: could not store the snapshot")

    async def _pick_tomorrow(self, text: str) -> None:
        self.prefs.set_tomorrow(text, self._now())
        await self._post(f"Tomorrow's one thing: {text}")

    async def _offer_alarm(self, at: str) -> None:
        """The phone app runs the alarm (device action ``set_alarm``)."""
        text, card = action_card([set_alarm(at, "Jarvis")], auto=True)
        await self.channel.send(
            OutgoingMessage(
                chat_id=await self.target(),
                text=text,
                card=card,
                importance="normal",
                notice=make_notice("nudge", open="today"),
            )
        )


__all__ = ["Action", "Brief2Mixin", "HEADINGS", "WHY", "BriefDay", "hm"]
