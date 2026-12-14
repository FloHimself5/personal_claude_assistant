"""Proactive parts: streak rescue, quiz notifications, train-ride offer, briefing and weekly lines."""

from __future__ import annotations

import asyncio
import logging
import random
from datetime import datetime, timedelta
from typing import Any

from . import fsrs
from .immersion import rescue_due
from .service import FALLBACK_PHRASES, LearningService
from .store import Card

log = logging.getLogger("assistant")

BUSY_BEFORE_MIN = 30
"""No quiz while an event runs or starts within this many minutes."""
QUIZ_GAP = timedelta(hours=3)
TRAIN_WINDOW_MIN = 20
"""A train ride starting within this many minutes triggers the session offer."""
TICK_SECONDS = 300


# -- streak rescue (L37) ----------------------------------------------------------------------


async def rescue_check(svc: LearningService, now: datetime | None = None) -> bool:
    """In the evening without a real session: switch to French until one happens, tell the user once."""
    now = now or svc.now()
    hour = svc.rescue_hour
    if not rescue_due(now, svc.immersion_state(now), svc.store.minutes_on(svc.today(now)), hour):
        return False
    svc.store.update_settings(rescue_active_until=svc.next_midnight(now))
    if svc.alert is not None:
        await svc.alert(
            "Dein Lern-Streak wartet noch. Ab jetzt antworte ich auf Französisch, "
            "bis du 5 Minuten geübt hast "
            "(sag „Französisch üben“ oder /learn start).",
        )
    return True


# -- quiz notifications (L54) and train offer (L56) --------------------------------------------


async def _busy(svc: LearningService, now: datetime) -> bool:
    if svc.calendar is None:
        return False
    try:
        events = await svc.calendar.events(now - timedelta(hours=6), now + timedelta(minutes=BUSY_BEFORE_MIN))
    except Exception as e:
        log.warning("learning: calendar unavailable for quiz timing: %s", type(e).__name__)
        return False
    for e in events:
        if not isinstance(e.start, datetime):
            continue
        if e.start <= now + timedelta(minutes=BUSY_BEFORE_MIN) and e.end > now:
            return True
    return False


async def _upcoming_ride(svc: LearningService, now: datetime) -> str | None:
    """Key of a train ride that starts within the window (and was not offered yet), else None."""
    if svc.transit is None or not svc.cfg.train_offer:
        return None
    try:
        for e in await svc.transit.candidates(now):
            trip = await svc.transit.trip_for_event(e)
            dep = trip.dt("ride_departure") if trip is not None else None
            if (
                dep
                and now <= dep <= now + timedelta(minutes=TRAIN_WINDOW_MIN)
                and svc.kv("offered") != trip.ride_departure
            ):
                return trip.ride_departure
    except Exception as e:
        log.warning("learning: train offer skipped: %s", type(e).__name__)
    return None


def pick_quiz(svc: LearningService, now: datetime) -> tuple[Card, list[str]] | None:
    """A due card and its answer options (the right one plus up to two other cards' answers)."""
    due = svc.store.due_cards(now, 1)
    if not due:
        return None
    card = due[0]
    others = list({c.back for c in svc.store.all_cards() if c.back != card.back})
    random.shuffle(others)
    options = [card.back, *others[:2]]
    random.shuffle(options)
    return card, options


async def send_quiz(svc: LearningService, now: datetime, prefix: str = "") -> bool:
    picked = pick_quiz(svc, now)
    if picked is None or svc.alert is None:
        return False
    card, options = picked

    def rate(choice: str):
        async def cb() -> None:
            t = svc.now()
            right = choice == card.back
            try:
                fsrs_rating = fsrs.GOOD if right else fsrs.AGAIN
                from .session import finish_session, review_card

                review_card(svc.store, card.id, fsrs_rating, t, svc.today(t))
                finish_session(svc.store, day=svc.today(t), minutes=0.5, ratings=[fsrs_rating])
            except Exception:
                log.exception("learning: quiz answer failed")
                return
            msg = "✓ Richtig!" if right else f"✗ Es heißt: {card.back}"
            await svc.alert(
                f"{msg}  {card.front} = {card.back}" + (f"\n{card.example}" if card.example else "")
            )

        return cb

    text = f"{prefix}Was heißt „{card.front}“?"
    await svc.alert(text, {o[:80]: rate(o) for o in options})
    return True


async def quiz_tick(svc: LearningService, now: datetime | None = None) -> str | None:
    """One quiz check. Returns "quiz" / "train" when a message went out, else None."""
    now = now or svc.now()
    cfg = svc.cfg
    day = svc.today(now).isoformat()
    sent = svc.kv(f"quiz:{day}", 0)
    if cfg.quiz_per_day <= 0 or sent >= cfg.quiz_per_day or svc.alert is None:
        return None
    if not cfg.quiz_from_hour <= now.hour < cfg.quiz_until_hour:
        return None
    last = svc.kv("quiz_last")
    if last and now - datetime.fromisoformat(last) < QUIZ_GAP:
        return None
    if await _busy(svc, now) or not svc.store.due_cards(now, 1):
        return None
    ride = await _upcoming_ride(svc, now)
    prefix = "Eine 10-Minuten-Session passt in diese Fahrt. Kurz warm werden? " if ride else ""
    if not await send_quiz(svc, now, prefix):
        return None
    if ride:
        svc.set_kv("offered", ride)
    svc.set_kv(f"quiz:{day}", sent + 1)
    svc.set_kv("quiz_last", now.isoformat())
    return "train" if ride else "quiz"


# -- briefing (L50) and weekly report (L80) ----------------------------------------------------


async def briefing_lines(svc: LearningService, now: datetime, calendar: Any = None) -> list[str]:
    """French phrase for today's appointments (bare event-type words only), cards due, streak."""
    from .vocab import extract_vocab

    cal = calendar or svc.calendar
    types: list[str] = []
    if cal is not None:
        try:
            day = svc.today(now)
            titles = [e.title for e in await cal.day(day)]
            types = extract_vocab(events=titles, limit=3)
        except Exception as e:
            log.warning("learning: briefing calendar unavailable: %s", type(e).__name__)
    phrase = None
    if svc.oneshot is not None:
        topic = f"related to these German words: {', '.join(types)}" if types else "for an ordinary day"
        try:
            phrase = await svc.oneshot(
                f"One short French phrase at level {svc.level()} {topic}. "
                "Answer exactly: French phrase | German "
                "translation. Nothing else.",
                source="learning",
                ref="phrase",
                minimal=True,
            )
        except Exception:
            log.exception("learning: phrase failed")
    fr, de = (
        (p.strip() for p in phrase.split("|", 1))
        if phrase and "|" in phrase
        else FALLBACK_PHRASES.get(svc.level(), FALLBACK_PHRASES["A2"])
    )
    due = svc.store.count_due(now)
    st = svc.streak_dict()
    lines = []
    if svc.french_day(now):
        lines.append("🇫🇷 Aujourd'hui, c'est un jour français ! (Heute ist Französisch-Tag.)")
    if hint := svc.immersion_line("briefing", now):
        lines.append(hint.replace("answer in", "write this briefing in", 1))
    lines.append(f"Französisch: {fr} ({de})")
    lines.append(f"{due} Karten fällig · Streak {st['current']} Tage")
    return lines


async def loop(svc: LearningService, stop: asyncio.Event, tick: float = TICK_SECONDS) -> None:
    """Background: streak rescue and quiz checks every few minutes."""
    while not stop.is_set():
        for step in (rescue_check, quiz_tick):
            try:
                await step(svc)
            except Exception:
                log.exception("learning: %s failed", step.__name__)
        try:
            await asyncio.wait_for(stop.wait(), tick)
        except TimeoutError:
            pass
