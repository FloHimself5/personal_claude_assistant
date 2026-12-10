"""Learning feature: tools, immersion, rescue, quiz timing, briefing, French practice, app API."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from fastapi import APIRouter, FastAPI
from httpx import ASGITransport, AsyncClient

from personal_claude_assistant.config import LearningConfig
from personal_claude_assistant.core.feature import ApiDeps, FeatureContext
from personal_claude_assistant.core.interfaces import IncomingMessage
from personal_claude_assistant.learning.detect import is_french
from personal_claude_assistant.learning.feature import LearningFeature
from personal_claude_assistant.learning.nudges import briefing_lines, quiz_tick, rescue_check
from personal_claude_assistant.learning.service import LearningService
from personal_claude_assistant.learning.store import LearningStore
from personal_claude_assistant.learning.tools import build_tools
from personal_claude_assistant.tts.text import pick_language

TZ = ZoneInfo("Europe/Berlin")
SAT = datetime(2026, 12, 12, 11, 0, tzinfo=TZ)  # a Saturday
MON = datetime(2026, 12, 14, 11, 0, tzinfo=TZ)

UNIT = json.dumps(
    {
        "title": "Einkaufen",
        "items": [
            {"front": "le lait", "back": "die Milch", "example": "Je bois du lait.", "tags": ["food"]},
            {
                "front": "le pain",
                "back": "das Brot",
                "example": "Un pain, s'il vous plaît.",
                "tags": ["food"],
            },
        ],
    }
)


class Clock:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


def make(cfg: dict | None = None, now: datetime = MON, **kw) -> tuple[LearningService, Clock, list]:
    clock = Clock(now)
    sent: list = []

    async def alert(text, actions=None):
        sent.append((text, actions))

    svc = LearningService(LearningConfig(**(cfg or {})), LearningStore(), TZ, clock=clock, alert=alert, **kw)

    async def oneshot(prompt, **k):
        return UNIT

    svc.oneshot = oneshot
    return svc, clock, sent


def tools_of(svc):
    return {t.name: t.handler for t in build_tools(svc)}


def out(res) -> str:
    return res["content"][0]["text"]


class FakeCal:
    def __init__(self, events=()):
        self.events_ = list(events)

    async def events(self, start, end):
        return self.events_

    async def day(self, d):
        return self.events_


def ev(title, start, minutes=60):
    return SimpleNamespace(title=title, start=start, end=start + timedelta(minutes=minutes))


async def test_tools_session_flow():
    svc, _, _ = make()
    t = tools_of(svc)
    started = out(await t["learn_start"]({}))
    assert "New (unit Einkaufen): le lait = die Milch" in started and "0 cards due" in started
    cards = svc.store.all_cards()
    assert [c.front for c in cards] == ["le lait"]
    assert "rated 3" in out(await t["learn_answer"]({"card_id": cards[0].id, "rating": 3}))
    bad = out(
        await t["learn_answer"](
            {
                "answer": "je suis faim",
                "correct_answer": "j'ai faim",
                "reason": "avoir, nicht être",
                "meaning": "Ich habe Hunger",
            }
        )
    )
    assert "~~je suis faim~~" in bad and "**j'ai faim**" in bad
    assert out(await t["learn_answer"]({"answer": "le pain", "correct_answer": "le pain"})).startswith("✓")
    summary = out(await t["learn_finish"]({"minutes": 6}))
    assert "Mistakes" in summary and "1 new correction card" in summary and "streak 1" in summary
    assert any(c.source == "correction" and c.back == "j'ai faim" for c in svc.store.all_cards())
    assert "Error" in out(await t["learn_answer"]({"card_id": cards[0].id, "rating": 9}))


async def test_tools_placement_story_settings_add_progress():
    svc, _, _ = make()
    t = tools_of(svc)
    assert "Placement chat" in out(await t["learn_placement"]({}))
    assert "read B1" in out(await t["learn_placement"]({"read": "B1", "speak": "A2"}))
    assert "Error" in out(await t["learn_placement"]({"read": "Z9"}))
    assert svc.level() == "B1"
    assert "level B1" in out(await t["learn_story"]({"topic": "Markt"}))
    saved = out(
        await t["learn_story"]({"text": "Il fait beau.", "new_words": [{"front": "beau", "back": "schön"}]})
    )
    assert "1 new word" in saved
    assert "Card #" in out(await t["learn_add"]({"front": "la gare", "back": "der Bahnhof"}))
    assert "Already" in out(await t["learn_add"]({"front": "la gare", "back": "der Bahnhof"}))
    shown = out(await t["learn_settings"]({"surfaces": ["chat"], "french_days": ["sat", "sun"]}))
    assert "chat" in shown and "sat, sun" in shown
    assert "Error" in out(await t["learn_settings"]({"french_days": ["xyz"]}))
    assert "Streak" in out(await t["learn_progress"]({}))


def test_immersion_switches_language_and_keeps_safety_german():
    svc, _, _ = make({"immersion": {"surfaces": ["chat", "voice"], "french_days": ["sat"]}})
    line = svc.immersion_line("chat", SAT)
    assert line and "French" in line and "German" in line and "warnings" in line.lower()
    assert svc.immersion_line("chat", MON) is None
    assert svc.immersion_line("briefing", SAT) is None  # surface not switched
    assert svc.decision("warning", SAT).language == "de" and svc.decision("health", SAT).bilingual
    svc.update_settings(full_switch=True)
    assert svc.immersion_line("briefing", MON)  # full switch beats surfaces


async def test_turn_context_uses_voice_surface():
    f = LearningFeature()
    ctx = FeatureContext(None, {}, None, tz=TZ)
    f.svc, _, _ = make({"immersion": {"surfaces": ["voice"], "french_days": ["sat"]}})
    assert await f.turn_context("app:1", SAT) is None
    f.svc.voice_sessions.add("app:1")
    assert "French" in await f.turn_context("app:1", SAT)
    assert ctx.tz is TZ


async def test_rescue_sets_french_once_and_session_clears_it():
    svc, clock, sent = make({"immersion": {"surfaces": ["chat"], "rescue": True, "rescue_hour": 19}})
    clock.now = MON.replace(hour=15)
    assert not await rescue_check(svc) and not sent
    clock.now = MON.replace(hour=19, minute=30)
    assert await rescue_check(svc) and len(sent) == 1
    assert svc.immersion_line("chat", clock.now)  # French now
    assert not await rescue_check(svc) and len(sent) == 1  # one notice only
    summary = svc.finish(6)
    assert "rescue ended" in summary and svc.immersion_line("chat", clock.now) is None


async def test_briefing_collector_phrase_cards_streak():
    svc, clock, _ = make(calendar=FakeCal([ev("Zahnarzt mit Anna", MON.replace(hour=14))]))
    prompts = []

    async def oneshot(prompt, **k):
        prompts.append(prompt)
        return "J'ai rendez-vous chez le dentiste. | Ich habe einen Termin beim Zahnarzt."

    svc.oneshot = oneshot
    svc.store.add_card("a", "b", now=MON - timedelta(days=2))
    svc.store.save_review(
        1,
        __import__("personal_claude_assistant.learning.fsrs", fromlist=["x"]).review(
            svc.store.get_card(1).mem, 3, MON - timedelta(days=2)
        ),
        3,
        (MON - timedelta(days=2)).date(),
        MON - timedelta(days=2),
    )
    lines = await briefing_lines(svc, MON)
    assert "Zahnarzt" in prompts[0] and "Anna" not in prompts[0]  # event type only
    assert lines[0].startswith("Französisch: J'ai rendez-vous") and "Karten fällig" in lines[1]


async def test_collectors_registered_in_kinds():
    from personal_claude_assistant.routines.collectors import KINDS

    f = LearningFeature()
    f.svc, _, _ = make()
    cols = f.collectors()
    assert "learning" in KINDS["briefing"] and "learning_week" in KINDS["weekly"]
    assert (await cols["learning_week"](None, "weekly"))[0].startswith("French week")


def _due_svc(**kw):
    svc, clock, sent = make(**kw)
    for i in range(4):
        svc.store.add_card(f"f{i}", f"b{i}", now=MON - timedelta(days=5))
        card = svc.store.get_card(i + 1)
        from personal_claude_assistant.learning import fsrs

        svc.store.save_review(
            card.id, fsrs.review(card.mem, 3, MON - timedelta(days=5)), 3, MON.date(), MON - timedelta(days=5)
        )
    return svc, clock, sent


async def test_quiz_sends_buttons_and_answer_rates_card():
    svc, clock, sent = _due_svc()
    clock.now = MON.replace(hour=12)
    assert await quiz_tick(svc) == "quiz"
    text, actions = sent[0]
    assert "Was heißt" in text and 2 <= len(actions) <= 3
    card = svc.store.get_card(int(text.split("„f")[1][0]) + 1)
    await actions[card.back]()
    assert svc.store.get_card(card.id).mem.reps == 2 and "Richtig" in sent[1][0]
    assert await quiz_tick(svc) is None  # gap of 3 h


async def test_quiz_skips_night_events_and_daily_cap():
    cal = FakeCal([ev("Meeting", MON.replace(hour=12), 60)])
    svc, clock, sent = _due_svc(calendar=cal)
    clock.now = MON.replace(hour=23)
    assert await quiz_tick(svc) is None  # night
    clock.now = MON.replace(hour=7)
    assert await quiz_tick(svc) is None  # before the window
    clock.now = MON.replace(hour=12, minute=10)
    assert await quiz_tick(svc) is None  # inside an event
    clock.now = MON.replace(hour=11, minute=45)
    assert await quiz_tick(svc) is None  # an event starts in 15 min
    cal.events_ = []
    assert await quiz_tick(svc) == "quiz"
    clock.now += timedelta(hours=4)
    assert await quiz_tick(svc) == "quiz"
    clock.now += timedelta(hours=4)
    assert await quiz_tick(svc) is None and len(sent) == 2  # quiz_per_day = 2


async def test_train_ride_offer_prefers_session_text():
    ride = (MON.replace(hour=12, minute=10)).isoformat()
    trip = SimpleNamespace(ride_departure=ride, dt=lambda k: datetime.fromisoformat(ride))

    class Transit:
        async def candidates(self, now):
            return [object()]

        async def trip_for_event(self, e):
            return trip

    svc, clock, sent = _due_svc(transit=Transit())
    clock.now = MON.replace(hour=12)
    assert await quiz_tick(svc) == "train"
    assert "10-Minuten-Session" in sent[0][0]


def test_french_detector_and_tts_voice():
    assert is_french("Bonjour, je voudrais un café s'il vous plaît")
    assert not is_french("Wie spät ist es heute und was gibt es zu essen")
    assert not is_french("Salut")
    assert pick_language("Je suis très content de te voir aujourd'hui", ["de", "en", "fr"]) == "fr"
    assert pick_language("Das ist ein Test mit dem Haus", ["de", "en", "fr"]) == "de"


async def test_incoming_hook_logs_french_practice_with_cap():
    f = LearningFeature()
    f.svc, _, _ = make()
    hook = f.incoming_hooks()[0]
    for _ in range(7):
        await hook(IncomingMessage("app", "c", "u", "Bonjour, je voudrais un café avec du lait"))
    await hook(IncomingMessage("app", "c", "u", "Guten Morgen, wie geht es dir heute"))
    sessions = f.svc.store.sessions_between(MON.date(), MON.date())
    assert len(sessions) == 5 and sessions[0]["xp"] == 1


def test_seed_from_config_once():
    svc, _, _ = make(
        {"daily_goal_min": 15, "immersion": {"surfaces": ["chat", "bogus"], "french_days": ["sa", 6]}}
    )
    s = svc.store.get_settings()
    assert s.daily_goal_min == 15 and s.surfaces == ["chat"] and s.french_days == [5, 6]


@pytest.fixture
async def client():
    svc, _, _ = make({"immersion": {"surfaces": ["chat"]}})
    f = LearningFeature()
    f.svc = svc
    router = APIRouter(prefix="/api/v1")

    async def auth() -> None:
        return None

    f.api_routes(router, ApiDeps(auth=auth))
    app = FastAPI()
    app.include_router(router)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        yield c, svc


async def test_api_today_review_progress_settings(client):
    c, svc = client
    await svc.start()
    svc.store.add_card("a", "b", now=MON - timedelta(days=3))
    today = (await c.get("/api/v1/learn/today")).json()
    assert today["level"] == "A1" and today["goal_min"] == 10 and "streak" in today
    card = svc.store.all_cards()[0]
    r = (await c.post("/api/v1/learn/review", json={"card_id": card.id, "rating": 3, "seconds": 300})).json()
    assert r["xp"] >= 2 and r["streak"] == 0 and 0 < r["goal_progress"] < 1  # 2 min of 5 so far
    assert (await c.post("/api/v1/learn/review", json={"card_id": 999, "rating": 3})).status_code == 404
    assert (await c.post("/api/v1/learn/review", json={"card_id": card.id, "rating": 7})).status_code == 422
    p = (await c.get("/api/v1/learn/progress")).json()
    assert len(p["activity"]) == 84 and len(p["due_forecast"]) == 7 and p["levels"]["read"] == "A1"
    assert p["streak"]["current"] == 0 and "minutes" in p["week"]
    s = (await c.post("/api/v1/learn/settings", json={"french_days": ["sat"], "full_switch": True})).json()
    assert s["french_days"] == ["sat"] and s["full_switch"] is True
    assert (await c.post("/api/v1/learn/settings", json={"french_days": ["nope"]})).status_code == 400
    assert (await c.get("/api/v1/learn/settings")).json()["surfaces"] == ["chat"]


def test_feature_contract(tmp_path):
    f = LearningFeature()
    assert f.name == "learning" and f.app_capability == "learning" and not f.enabled(LearningConfig())
    assert f.enabled(LearningConfig(enabled=True))
    svc = f.build(FeatureContext(None, {}, tmp_path, TZ), LearningConfig(enabled=True))
    assert (tmp_path / "learning.db").exists() and "learn_start" in f.prompt()
    assert set(f.mcp_servers()) == {"learning"} and set(f.commands()) == {"learn"} and svc is f.svc
