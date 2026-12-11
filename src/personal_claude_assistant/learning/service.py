"""LearningService: the feature's operations over the store (sessions, answers, units, stories, settings).

Everything that needs the model goes through `oneshot` (bare words and the level only, see vocab.py);
scheduling, streak and XP stay local.
"""

from __future__ import annotations

import json
import logging
import re
import unicodedata
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta, tzinfo
from typing import Any

from . import fsrs
from .immersion import SURFACES, Decision, is_french_day, language_for
from .session import (
    STREAK_MIN_MINUTES,
    SessionResult,
    advance_new_item,
    build_session,
    finish_session,
    goal_progress,
    review_card,
)
from .stats import activity_map, weekly_report
from .store import SKILLS, LearningStore
from .streak import evaluate, local_day
from .vocab import extract_vocab

log = logging.getLogger("assistant")

OneShot = Callable[..., Awaitable[str | None]]
TRANSIT_WORDS = [
    "Bahnhof",
    "Gleis",
    "Haltestelle",
    "Fahrkarte",
    "Abfahrt",
    "Ankunft",
    "Verspätung",
    "Umsteigen",
]
DAYS = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6,
        "mo": 0, "di": 1, "mi": 2, "do": 3, "fr": 4, "sa": 5, "so": 6}  # fmt: skip
DAY_NAMES = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
FALLBACK_PHRASES = {
    "A1": ("Bonjour, ça va ?", "Hallo, wie geht's?"),
    "A2": ("Je voudrais un café, s'il vous plaît.", "Ich hätte gern einen Kaffee, bitte."),
    "B1": ("Je suis en train d'apprendre le français.", "Ich bin gerade dabei, Französisch zu lernen."),
}
MAX_SESSION_MIN = 60.0
PRACTICE_XP = 1
PRACTICE_PER_DAY = 5
PRACTICE_MIN = 0.2


VOCAB_STATUSES = ("new", "learning", "known", "due")
VOCAB_SOURCES = ("lesson", "life", "mistake")
VOCAB_SOURCE = {"life": "life", "correction": "mistake"}  # lesson, story and manual cards count as lesson
KNOWN_STABILITY_DAYS = 21.0


def fold(text: str) -> str:
    """Case- and accent-insensitive form for searching and sorting."""
    return "".join(
        ch for ch in unicodedata.normalize("NFKD", text.casefold()) if not unicodedata.combining(ch)
    )


def card_status(mem: fsrs.MemState, now: datetime) -> str:
    if mem.state == fsrs.NEW:
        return "new"
    if mem.due is not None and mem.due <= now:
        return "due"
    if mem.state == fsrs.REVIEW and mem.stability >= KNOWN_STABILITY_DAYS:
        return "known"
    return "learning"


def parse_days(items: Any) -> list[int]:
    """Weekday numbers from names ("sat", "so"), digits or a comma-separated string."""
    if isinstance(items, str):
        items = [x for x in re.split(r"[,\s]+", items) if x]
    out: set[int] = set()
    for it in items or []:
        key = str(it).strip().lower()
        if key.isdigit() and 0 <= int(key) <= 6:
            out.add(int(key))
        elif key[:3] in DAYS or key in DAYS:
            out.add(DAYS.get(key, DAYS.get(key[:3], -1)))
        else:
            raise ValueError(f"unknown weekday: {it}")
    return sorted(out)


def parse_json(text: str | None) -> Any:
    """First JSON object or array in a model answer (it may be wrapped in prose or a code fence)."""
    if not text:
        return None
    for open_, close in (("{", "}"), ("[", "]")):
        a, b = text.find(open_), text.rfind(close)
        if 0 <= a < b:
            try:
                return json.loads(text[a : b + 1])
            except ValueError:
                continue
    return None


@dataclass
class Live:
    """The session in progress (in memory; a restart just starts a new one)."""

    start: datetime
    ratings: list[int] = field(default_factory=list)
    mistakes: list[dict[str, str]] = field(default_factory=list)
    xp: int = 0
    skill: str = "read"


class LearningService:
    def __init__(
        self,
        cfg: Any,
        store: LearningStore,
        tz: tzinfo | None = None,
        *,
        clock: Callable[[], datetime] | None = None,
        alert: Callable[..., Awaitable[None]] | None = None,
        calendar: Any = None,
        transit: Any = None,
        kitchen: Any = None,
    ) -> None:
        self.cfg, self.store, self.tz = cfg, store, tz
        self.clock = clock or (lambda: datetime.now(self.tz).astimezone(self.tz))
        self.alert, self.calendar, self.transit, self.kitchen = alert, calendar, transit, kitchen
        self.oneshot: OneShot | None = None
        self.rescue_hour = int(getattr(cfg.immersion, "rescue_hour", 19))
        self._en_tried: datetime | None = None
        self.live: Live | None = None
        self.voice_sessions: set[str] = set()
        self._seed()
        self._enforce_rescue_config()
        if not self.store.get_settings().enabled_on:  # first start (or a database from before this setting)
            self.store.update_settings(enabled_on=self.today().isoformat())

    # -- small helpers -------------------------------------------------------------------
    def now(self) -> datetime:
        return self.clock()

    def today(self, now: datetime | None = None) -> date:
        return local_day(now or self.now(), self.tz)

    def kv(self, key: str, default: Any = None) -> Any:
        r = self.store.db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return json.loads(r[0]) if r else default

    def set_kv(self, key: str, value: Any) -> None:
        with self.store.db:
            self.store.db.execute(
                "INSERT INTO settings VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, json.dumps(value)),
            )

    def _seed(self) -> None:
        """First start: copy the config's language, goal and immersion into the stored settings."""
        if self.kv("seeded"):
            return
        imm = self.cfg.immersion
        self.store.update_settings(
            language=self.cfg.language,
            daily_goal_min=self.cfg.daily_goal_min,
            surfaces=[s for s in imm.surfaces if s in SURFACES],
            french_days=parse_days(imm.french_days),
            full_switch=imm.full_switch,
            rescue_switch=imm.rescue,
            french_days_random_per_week=getattr(imm, "french_days_random_per_week", 0),
        )
        self.set_kv("seeded", True)

    @property
    def rescue_allowed(self) -> bool:
        """Per-instance config is authoritative: `immersion.rescue: false` always wins."""
        return bool(getattr(self.cfg.immersion, "rescue", True))

    def _enforce_rescue_config(self) -> None:
        if self.rescue_allowed:
            return
        s = self.store.get_settings()
        if s.rescue_switch or s.rescue_active_until is not None:
            log.warning(
                "learning: config has immersion.rescue=false but the stored setting differed; config wins"
            )
            self.store.update_settings(rescue_switch=False, rescue_active_until=None)

    def next_midnight(self, now: datetime | None = None) -> datetime:
        """The next local midnight (end of the local day), never `now + 24h`."""
        now = (now or self.now()).astimezone(self.tz) if self.tz else (now or self.now())
        return (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)

    def level(self) -> str:
        return self.store.get_levels()["read"]

    # -- immersion -----------------------------------------------------------------------
    def immersion_state(self, now: datetime | None = None):  # noqa: ANN201
        now = now or self.now()
        day = self.today(now)
        recent = bool(self.store.sessions_between(day - timedelta(days=3), day))
        state = self.store.get_settings().immersion(recent)
        if not self.rescue_allowed:
            state = replace(state, rescue_switch=False, rescue_active_until=None)
        return state

    def decision(self, surface: str, now: datetime | None = None) -> Decision:
        now = now or self.now()
        return language_for(surface, now, self.immersion_state(now))

    def paused(self, now: datetime | None = None) -> bool:
        p = self.store.get_settings().paused_until
        return bool(p and p > (now or self.now()))

    def french_day(self, now: datetime | None = None) -> bool:
        """Today is a scheduled French day and not skipped."""
        now = now or self.now()
        return not self.paused(now) and is_french_day(self.today(now), self.immersion_state(now))

    def pause_today(self, on: bool = True) -> str:
        """Skip French for the rest of the local day (on) or end the pause (off)."""
        now = self.now()
        if on:
            midnight = self.next_midnight(now)
            self.store.update_settings(paused_until=midnight, rescue_active_until=None)
            return "Okay, heute kein Französisch mehr. Morgen geht es weiter."
        self.store.update_settings(paused_until=None)
        return "Französisch ist wieder an."

    def immersion_line(self, surface: str, now: datetime | None = None) -> str | None:
        """The instruction to answer in French on `surface` right now, None when German applies."""
        d = self.decision(surface, now)
        if d.language != "fr":
            return None
        return (
            f"[immersion ({d.reason}): answer in French at the user's level {self.level()}: short sentences, "
            "mostly words the user knows, a short German hint in parentheses for each new word. This only "
            "sets the language of your own reply text to the user. Always German or unchanged: tool "
            "arguments, file contents, todos, shopping items, calendar events, saved notes, memory, "
            "sub-agent briefs and reports, approvals and questions, errors and alerts, mail summaries, "
            "messages to other people or instances, timers, reminders, medication, home/music control "
            "confirmations, warnings, money and health. If the user is stuck or asks to stop "
            '("heute kein Französisch"), switch to German and call learn_pause_today.]'
        )

    # -- session -------------------------------------------------------------------------
    def _path(self) -> list[str]:
        return self.kv("path", [])

    async def life_words(self, now: datetime | None = None) -> list[str]:
        """Bare words from the user's life: shopping, recipes, calendar event types, transit vocabulary."""
        now = now or self.now()
        shopping: list[str] = []
        ingredients: list[str] = []
        if self.kitchen is not None:
            try:
                shopping = [i.text for i in self.kitchen.store.shopping()]
                ingredients = [g.name for r in self.kitchen.store.recipes() for g in r.ingredients]
            except Exception:
                log.exception("learning: kitchen words unavailable")
        events: list[str] = []
        if self.calendar is not None:
            try:
                evs = await self.calendar.events(now, now + timedelta(days=2))
                events = [e.title for e in evs]
            except Exception as e:
                log.warning("learning: calendar words unavailable: %s", type(e).__name__)
        return extract_vocab(
            shopping=shopping,
            ingredients=ingredients,
            events=events,
            route_words=TRANSIT_WORDS,
            known=self.store.known_words(),
            limit=12,
        )

    async def ensure_unit(self, now: datetime | None = None) -> bool:
        """Append a model-written unit (5 items from life words) to the path; False when not possible."""
        if self.oneshot is None:
            return False
        words = await self.life_words(now)
        if not words:
            return False
        prompt = (
            f"Write a French lesson unit for a German speaker at level {self.level()} "
            "teaching these everyday "
            f"German words (bare words only): {', '.join(words)}. Pick up to 5 and answer with JSON only: "
            '{"title": "...", "items": [{"front": "French word or phrase", "back": "German meaning", '
            '"en": "English meaning", "example": "short French sentence", "tags": ["topic"]}]}'
        )
        try:
            data = parse_json(await self.oneshot(prompt, source="learning", ref="unit"))
        except Exception:
            log.exception("learning: unit generation failed")
            return False
        items = data.get("items") if isinstance(data, dict) else None
        if not items:
            return False
        steps = [
            json.dumps({**{k: str(it.get(k, "")) for k in ("front", "back", "en", "example")},
                        "tags": [str(t) for t in it.get("tags", [])][:3], "unit": str(data.get("title", ""))})
            for it in items
            if isinstance(it, dict) and it.get("front") and it.get("back")
        ]  # fmt: skip
        if not steps:
            return False
        self.set_kv("path", self._path() + steps)
        return True

    def _begin(self, now: datetime) -> Live:
        if self.live is None:
            self.live = Live(now)
        return self.live

    async def start(self) -> str:
        now = self.now()
        self._begin(now)
        if self.kv("path_pos", 0) >= len(self._path()):
            await self.ensure_unit(now)
        plan = build_session(self.store, now, path=self._path())
        st = evaluate(self.store.get_streak(), self.today(now))
        s = self.store.get_settings()
        lines = [
            f"Session started. Level {self.level()}, goal {s.daily_goal_min} min "
            f"({self.store.minutes_on(self.today(now)):.0f} done today), streak {st.current} "
            f"(freezes {st.freezes}), {plan.due_total} cards due.",
        ]
        if plan.due:
            lines.append("Due cards (ask the front, rate with learn_answer card_id + rating 1-4):")
            lines += [
                f"#{c.id} {c.front} = {c.back}" + (f" ({c.example})" if c.example else "") for c in plan.due
            ]
        item = plan.new_item
        if item and item.kind == "lesson":
            step = json.loads(str(item.ref))
            cid = self.store.add_card(
                step["front"],
                step["back"],
                en=step.get("en", ""),
                example=step["example"],
                source="lesson",
                tags=step["tags"],
                now=now,
            )
            advance_new_item(self.store, item)
            lines.append(
                f"New (unit {step['unit'] or 'life'}): {step['front']} = {step['back']}"
                + (f" ({step['example']})" if step["example"] else "")
                + (f" -> card #{cid}" if cid else " (already a card)")
                + ". Teach it in two sentences, then quiz it."
            )
        elif item and item.kind == "card":
            c = self.store.get_card(int(item.ref))
            if c:
                lines.append(f"New card #{c.id}: {c.front} = {c.back}. Teach it, then rate it.")
        else:
            lines.append("No new item: offer a story (learn_story) or a short free conversation.")
        if not plan.due and not item:
            lines.append("Nothing is due; keep it light.")
        return "\n".join(lines)

    def answer(
        self,
        *,
        card_id: int | None = None,
        rating: int | None = None,
        answer: str = "",
        correct_answer: str = "",
        correct: bool | None = None,
        reason: str = "",
        meaning: str = "",
        skill: str = "",
    ) -> str:
        now = self.now()
        live = self._begin(now)
        if skill in SKILLS:
            live.skill = skill
        if card_id is not None and rating is not None:
            if rating not in (1, 2, 3, 4):
                raise ValueError("rating must be 1 (again) to 4 (easy)")
            card = review_card(self.store, card_id, rating, now, self.today(now))
            live.ratings.append(rating)
            xp = 2 if rating >= fsrs.HARD else 0
            live.xp += xp
            days = max(0, (card.mem.due - now).days) if card.mem.due else 0
            return f"#{card_id} rated {rating}: next in {days or '<1'} day(s). +{xp} XP"
        norm = lambda t: re.sub(r"\W+", " ", t.casefold()).strip()  # noqa: E731
        mistake = correct is False or (
            correct is None and correct_answer and norm(answer) != norm(correct_answer)
        )
        if not mistake:
            live.ratings.append(fsrs.GOOD)
            live.xp += 1
            return f"✓ {answer or correct_answer}. +1 XP"
        live.ratings.append(fsrs.AGAIN)
        live.mistakes.append({"wrong": answer, "right": correct_answer, "reason": reason, "meaning": meaning})
        return f"✗ ~~{answer}~~ → **{correct_answer}**" + (f" — {reason}" if reason else "")

    def finish(self, minutes: float | None = None) -> str:
        now = self.now()
        live = self.live or Live(now)
        self.live = None
        mins = minutes if minutes is not None else (now - live.start).total_seconds() / 60
        mins = round(min(max(mins, 0.1), MAX_SESSION_MIN), 1)
        res = finish_session(
            self.store, day=self.today(now), minutes=mins, ratings=live.ratings, skill=live.skill
        )
        new_cards = 0
        for m in live.mistakes:
            if not m["right"]:
                continue
            front = m["meaning"] or f"Korrigiere: {m['wrong']}"
            if self.store.add_card(
                front, m["right"], example=m["reason"], source="correction", tags=["fehler"], now=now
            ):
                new_cards += 1
        return self._summary(res, live, new_cards)

    def _summary(self, res: SessionResult, live: Live, new_cards: int) -> str:
        n = len(live.ratings)
        good = sum(1 for r in live.ratings if r >= fsrs.HARD)
        lines = [
            f"Session done: {res.minutes_today:.0f} of {res.goal_min} min today, +{res.xp} XP, "
            f"{n} answers ({round(100 * good / n) if n else 0}% right), streak {res.streak.current} "
            f"(best {res.streak.best}, freezes {res.streak.freezes}).",
        ]
        if live.mistakes:
            lines.append("Mistakes:")
            lines += [
                f"- {m['wrong']} → {m['right']}" + (f" ({m['reason']})" if m["reason"] else "")
                for m in live.mistakes
            ]
            lines.append(f"{new_cards} new correction card(s) added.")
        if res.rescue_cleared:
            lines.append("Streak rescue ended: German replies again.")
        return "\n".join(lines)

    # -- cards, placement, stories, settings -----------------------------------------------
    def add(
        self, front: str, back: str, example: str = "", tags: list[str] | None = None, en: str = ""
    ) -> str:
        cid = self.store.add_card(
            front, back, en=en, example=example, source="manual", tags=tags, now=self.now()
        )
        return f"Card #{cid} saved: {front} = {back}" if cid else f"Already a card: {front}"

    def placement(self, levels: dict[str, str]) -> str:
        if not levels:
            return (
                "Placement chat: talk with the user in simple French and German for about 5 minutes. Ask 5-8 "
                "questions of rising difficulty: understand a short sentence (read), "
                "a spoken phrase (listen), "
                "say something about today (speak), write two sentences (write). Be kind, no grading talk. "
                "Then call learn_placement with a CEFR level (A1-C2) for each skill you could judge."
            )
        for skill, cefr in levels.items():
            self.store.set_level(skill, cefr.upper())
        return "Levels: " + ", ".join(f"{k} {v}" for k, v in self.store.get_levels().items())

    def story_brief(self, topic: str) -> str:
        known = sorted(self.store.known_words())[:150]
        return (
            f"Write a French story of about 120 words at level {self.level()}"
            + (f" about: {topic}" if topic else " about an everyday scene")
            + f". About 95% of the words must come from the known words ({', '.join(known) or 'none yet'}); "
            "at most 5 new words, each shown with its German meaning in parentheses on first use. Then call "
            "learn_story again with text and new_words (front=French, back=German) to save it."
        )

    def save_story(self, topic: str, text: str, new_words: list[dict[str, str]]) -> str:
        stories = self.kv("stories", [])
        stories.append({"topic": topic, "text": text, "day": self.today().isoformat()})
        self.set_kv("stories", stories[-50:])
        added = sum(
            1
            for w in new_words
            if w.get("front") and w.get("back")
            and self.store.add_card(
                w["front"], w["back"], en=str(w.get("en", "")), source="story", tags=["story"], now=self.now()
            )
        )  # fmt: skip
        return f"Story saved, {added} new word card(s)."

    def update_settings(self, **ch: Any) -> str:
        changes: dict[str, Any] = {}
        if ch.get("surfaces") is not None:
            changes["surfaces"] = list(ch["surfaces"])
        if ch.get("french_days") is not None:
            changes["french_days"] = parse_days(ch["french_days"])
        if ch.get("french_days_random_per_week") is not None:
            changes["french_days_random_per_week"] = int(ch["french_days_random_per_week"])
        for k in ("full_switch", "rescue_switch", "daily_goal_min", "language", "base_language"):
            if ch.get(k) is not None:
                changes[k] = ch[k]
        if changes.get("rescue_switch") and not self.rescue_allowed:
            changes["rescue_switch"] = False  # config says no rescue on this instance
        if changes:
            self.store.update_settings(**changes)
        if ch.get("pause_today") is not None:
            return self.pause_today(bool(ch["pause_today"]))
        return self.settings_text()

    def settings_dict(self) -> dict[str, Any]:
        s = self.store.get_settings()
        return {
            "language": s.language,
            "base_language": s.base_language,
            "daily_goal_min": s.daily_goal_min,
            "surfaces": s.surfaces,
            "french_days": [DAY_NAMES[d] for d in s.french_days],
            "french_days_random_per_week": s.french_days_random_per_week,
            "paused_until": s.paused_until.isoformat() if self.paused() else None,
            "full_switch": s.full_switch,
            "rescue_switch": s.rescue_switch and self.rescue_allowed,
            "rescue_active": bool(
                self.rescue_allowed and s.rescue_active_until and s.rescue_active_until > self.now()
            ),
        }

    def settings_text(self) -> str:
        d = self.settings_dict()
        rnd = d["french_days_random_per_week"]
        extra = f" + {rnd} random/week" if rnd else ""
        return (
            f"Immersion: surfaces {', '.join(d['surfaces']) or 'none'}; French days "
            f"{', '.join(d['french_days']) or 'none'}{extra}; "
            f"full switch {'on' if d['full_switch'] else 'off'}; "
            f"streak rescue {'on' if d['rescue_switch'] else 'off'}; goal {d['daily_goal_min']} min."
        )

    # -- progress ------------------------------------------------------------------------
    def due_forecast(self, days: int = 7) -> list[dict[str, Any]]:
        now = self.now()
        today = self.today(now)
        rows = self.store.db.execute(
            "SELECT substr(due, 1, 10), COUNT(*) FROM cards WHERE state != 0 GROUP BY 1"
        ).fetchall()
        by_day = {r[0]: r[1] for r in rows}
        overdue = self.store.count_due(now)
        out = []
        for i in range(days):
            d = today + timedelta(days=i)
            n = by_day.get(d.isoformat(), 0) if i else overdue
            out.append({"day": d.isoformat(), "due": n})
        return out

    def streak_dict(self) -> dict[str, Any]:
        st = evaluate(self.store.get_streak(), self.today())
        return {"current": st.current, "best": st.best, "freezes": st.freezes}

    def status_text(self) -> str:
        now = self.now()
        st = self.streak_dict()
        s = self.store.get_settings()
        m = self.store.minutes_on(self.today(now))
        return (
            f"Streak {st['current']} day(s) (best {st['best']}, freezes {st['freezes']}) · "
            f"{self.store.count_due(now)} cards due · today {m:.0f}/{s.daily_goal_min} min "
            f"({round(100 * goal_progress(self.store, self.today(now)))}%) · level {self.level()}"
        )

    def week_text(self) -> str:
        today = self.today()
        r = weekly_report(self.store, today)
        blocks = " ▁▃▅█"
        amap = "".join(blocks[a["intensity"]] for a in activity_map(self.store, today, 7))
        recall = f"{r['recall_pct']}%" if r["recall_pct"] is not None else "n/a"
        lv = ", ".join(f"{k} {v}" for k, v in r["levels"].items())
        lines = [
            f"French week: {r['minutes']:.0f} min in {r['sessions']} sessions, {r['new_words']} new words, "
            f"recall {recall}, {r['xp']} XP.",
            f"Days: {amap} (Mon-Sun of the last 7 days) · Levels: {lv}",
        ]
        if r["weak_tags"]:
            lines.append("Weak: " + ", ".join(r["weak_tags"]))
        return "\n".join(lines)

    def progress_text(self) -> str:
        return self.status_text() + "\n" + self.week_text()

    def progress_dict(self) -> dict[str, Any]:
        today = self.today()
        rep = weekly_report(self.store, today)
        rep["start"], rep["end"] = rep["start"].isoformat(), rep["end"].isoformat()
        return {
            "streak": self.streak_dict(),
            "activity": [{**a, "day": a["day"].isoformat()} for a in activity_map(self.store, today)],
            "levels": self.store.get_levels(),
            "due_forecast": self.due_forecast(),
            "week": rep,
        }

    def today_dict(self) -> dict[str, Any]:
        now = self.now()
        plan = build_session(self.store, now, path=self._path())
        s = self.store.get_settings()
        item = None
        if plan.new_item and plan.new_item.kind == "lesson":
            step = json.loads(str(plan.new_item.ref))
            item = {"kind": "lesson", **{k: step[k] for k in ("front", "back", "example")}}
        elif plan.new_item and plan.new_item.kind == "card":
            c = self.store.get_card(int(plan.new_item.ref))
            item = (
                {"kind": "card", "id": c.id, "front": c.front, "back": c.back, "example": c.example}
                if c
                else None
            )
        return {
            "streak": self.streak_dict(),
            "due": plan.due_total,
            "goal_min": s.daily_goal_min,
            "minutes_today": self.store.minutes_on(self.today(now)),
            "goal_progress": goal_progress(self.store, self.today(now)),
            "level": self.level(),
            "placed": self.store.has_levels(),
            "cards": [
                {"id": c.id, "front": c.front, "back": c.back, "example": c.example, "tags": c.tags}
                for c in plan.due
            ],
            "new_item": item,
            "immersion": self.settings_dict(),
            "french_day": self.french_day(now),
            "paused": self.paused(now),
        }

    def review(self, card_id: int, rating: int, seconds: float = 20.0) -> dict[str, Any]:
        """One card rating from the app: schedules it and counts the time toward goal, XP and streak."""
        now = self.now()
        card = review_card(self.store, card_id, rating, now, self.today(now))
        res = finish_session(
            self.store, day=self.today(now), minutes=round(min(seconds, 120) / 60, 2), ratings=[rating]
        )
        return {
            "card_id": card_id,
            "due": card.mem.due.isoformat() if card.mem.due else None,
            "xp": res.xp,
            "streak": res.streak.current,
            "goal_progress": res.goal_progress,
            "due_left": self.store.count_due(now),
        }

    # -- vocabulary list -------------------------------------------------------------------
    def vocab(
        self, q: str = "", status: str = "", source: str = "", limit: int = 50, offset: int = 0
    ) -> dict[str, Any]:
        """Browsable card list: filters, due-first/alphabetical order and chip counts (local only)."""
        now = self.now()
        needle = fold(q)
        rows = []
        for c in self.store.all_cards():
            if needle and not any(needle in fold(t) for t in (c.front, c.en, c.back)):
                continue
            rows.append((c, card_status(c.mem, now), VOCAB_SOURCE.get(c.source, "lesson")))
        by_status = {k: 0 for k in VOCAB_STATUSES}
        by_source = {k: 0 for k in VOCAB_SOURCES}
        for _, st, src in rows:
            if not source or src == source:
                by_status[st] += 1
            if not status or st == status:
                by_source[src] += 1
        picked = [r for r in rows if (not status or r[1] == status) and (not source or r[2] == source)]
        picked.sort(key=lambda r: (r[1] != "due", fold(r[0].front), r[0].id))
        limit = max(1, min(limit, 200))
        return {
            "cards": [
                {
                    "id": c.id,
                    "front": c.front,
                    "en": c.en,
                    "de": c.back,
                    "back": c.back,
                    "example": c.example,
                    "source": src,
                    "tags": c.tags,
                    "status": st,
                    "due": c.mem.due.isoformat() if c.mem.due else None,
                    "reviews": c.mem.reps,
                }  # fmt: skip
                for c, st, src in picked[max(0, offset) : max(0, offset) + limit]
            ],
            "total": len(picked),
            "counts": {"status": by_status, "source": by_source},
        }

    async def backfill_en(self, now: datetime | None = None) -> int:
        """Fill the English meaning of old cards with one batched model call (bare fronts only).

        Idempotent: only cards without `en` are sent; a failed try is not repeated for 10 minutes.
        Returns the number of cards filled.
        """
        now = now or self.now()
        if self.oneshot is None or (self._en_tried and now - self._en_tried < timedelta(minutes=10)):
            return 0
        missing = self.store.cards_missing_en()
        if not missing:
            return 0
        self._en_tried = now
        words = [front for _, front in missing]
        prompt = (
            "Translate these French words or phrases into English (bare words only, no context). "
            'Answer with JSON only: {"<french>": "<english>", ...}. Words: '
            + json.dumps(words, ensure_ascii=False)
        )
        try:
            data = parse_json(await self.oneshot(prompt, source="learning", ref="en"))
        except Exception:
            log.exception("learning: english backfill failed")
            return 0
        if not isinstance(data, dict):
            return 0
        n = 0
        for cid, front in missing:
            en = data.get(front)
            if isinstance(en, str) and en.strip():
                self.store.set_en(cid, en)
                n += 1
        return n

    def practice_cards(self, card_ids: list[int]) -> int:
        """Make the chosen cards due now so they come first in the next session (local schedule only)."""
        return self.store.practice_now(card_ids, self.now())

    # -- French practice from chat ---------------------------------------------------------
    def practice(self, now: datetime | None = None) -> bool:
        """A French message counts as a small practice event (a few per day)."""
        now = now or self.now()
        day = self.today(now)
        key = f"practice:{day.isoformat()}"
        n = self.kv(key, 0)
        if n >= PRACTICE_PER_DAY:
            return False
        self.set_kv(key, n + 1)
        self.store.add_session(day, PRACTICE_MIN, PRACTICE_XP, "speak", 0, 0)
        return True

    def has_session_today(self, now: datetime | None = None) -> bool:
        return self.store.minutes_on(self.today(now)) >= STREAK_MIN_MINUTES
