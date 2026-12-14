"""Learning feature: tools, immersion, rescue, quiz timing, briefing, French practice, app API."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from fakes import DtClock as Clock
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
    svc.store.add_session(MON.date(), 10)  # practised on the first day
    clock.now = MON.replace(hour=15) + timedelta(days=1)
    assert not await rescue_check(svc) and not sent
    clock.now = MON.replace(hour=19, minute=30) + timedelta(days=1)
    assert await rescue_check(svc) and len(sent) == 1
    assert svc.immersion_line("chat", clock.now)  # French now
    assert not await rescue_check(svc) and len(sent) == 1  # one notice only
    summary = svc.finish(6)
    assert "rescue ended" in summary and svc.immersion_line("chat", clock.now) is None


async def test_rescue_never_on_first_day_or_without_recent_session():
    svc, clock, sent = make({"immersion": {"surfaces": ["chat"], "rescue": True, "rescue_hour": 19}})
    clock.now = MON.replace(hour=20)  # enabled today, no session: no rescue
    assert not await rescue_check(svc) and not sent
    clock.now = MON.replace(hour=20) + timedelta(days=1)  # next evening but never practised: nagging
    assert not await rescue_check(svc) and not sent
    svc.store.add_session(MON.date(), 10)
    assert await rescue_check(svc)
    svc.store.update_settings(rescue_active_until=None)
    clock.now = MON.replace(hour=20) + timedelta(days=5)  # last session older than 3 days
    assert not await rescue_check(svc)


def test_random_french_days_deterministic_spaced_and_counted():
    from personal_claude_assistant.learning.immersion import random_french_days

    for week in range(1, 53):
        d = random_french_days(2026, week, 2)
        assert d == random_french_days(2026, week, 2) and len(d) == 2
        assert all(abs(a - b) != 1 for a in d for b in d) and 6 not in d
        assert len(random_french_days(2026, week, 5)) == 5
    assert random_french_days(2026, 3, 0) == frozenset()
    assert len({random_french_days(2026, w, 2) for w in range(1, 53)}) > 3
    svc, clock, _ = make({"immersion": {"surfaces": ["chat"], "french_days_random_per_week": 2}})
    n = 0
    for i in range(14):
        clock.now = MON + timedelta(days=i)
        fr = svc.immersion_line("chat") is not None
        assert fr == svc.french_day() == svc.today_dict()["french_day"]
        n += fr
    assert n == 4  # two weeks, two each


async def test_random_day_announced_in_briefing_and_fixed_days_still_work():
    svc, clock, _ = make({"immersion": {"surfaces": ["chat"], "french_days": ["mon"]}})
    assert any("jour français" in ln for ln in await briefing_lines(svc, MON))
    clock.now = MON + timedelta(days=1)
    assert not any("jour français" in ln for ln in await briefing_lines(svc, clock.now))


async def test_pause_today_skips_french_until_midnight_and_blocks_rescue():
    svc, clock, sent = make({"immersion": {"surfaces": ["chat"], "french_days": ["mon"], "rescue_hour": 19}})
    svc.store.add_session(MON.date() - timedelta(days=1), 10)
    assert svc.immersion_line("chat") is not None
    out = await tools_of(svc)["learn_pause_today"]({})
    assert "kein Französisch" in out["content"][0]["text"]
    assert svc.immersion_line("chat") is None and svc.paused() and not svc.french_day()
    today = svc.today_dict()
    assert today["paused"] and not today["french_day"] and svc.settings_dict()["paused_until"]
    clock.now = MON.replace(hour=20)  # evening: rescue must stay quiet
    svc.store.update_settings(french_days=[])
    assert not await rescue_check(svc) and not sent
    clock.now = MON + timedelta(days=1)  # next day: pause over
    assert not svc.paused() and svc.settings_dict()["paused_until"] is None
    svc.pause_today(True)
    svc.pause_today(False)  # /learn on
    assert not svc.paused()


async def test_learn_command_off_today_and_on():
    f = LearningFeature()
    f.svc, _, _ = make({"immersion": {"surfaces": ["chat"], "french_days": ["mon"]}})
    learn = f.commands()["learn"]
    assert "kein Französisch" in await learn(None, "off today")
    assert f.svc.paused()
    assert "wieder an" in await learn(None, "on")
    assert not f.svc.paused()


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


async def test_model_calls_carry_no_persona_or_memory():
    """Unit, translation and phrase send bare words: each call asks for the minimal system prompt."""
    svc, _, _ = make()
    seen: dict[str, bool] = {}

    async def oneshot(prompt, **k):
        seen[k["ref"]] = k.get("minimal") is True
        if k["ref"] == "en":
            return json.dumps({"la rue": "street"})
        return UNIT if k["ref"] == "unit" else "Bonjour. | Guten Tag."

    svc.oneshot = oneshot
    await svc.ensure_unit(MON)
    svc.store.add_card("la rue", "die Straße", now=MON)
    await svc.backfill_en()
    await briefing_lines(svc, MON)
    assert seen == {"unit": True, "en": True, "phrase": True}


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


async def test_quiz_answer_from_a_notification_counts_in_history_and_xp():
    svc, clock, sent = _due_svc()
    clock.now = MON.replace(hour=12)
    assert await quiz_tick(svc) == "quiz"
    text, actions = sent[0]
    card = svc.store.get_card(int(text.split("„f")[1][0]) + 1)
    wrong = next(o for o in actions if o != card.back)
    await actions[wrong]()  # a wrong answer is a session entry too, without XP
    await actions[card.back]()
    rows = svc.store.sessions_between(MON.date(), MON.date())
    assert [r["reviews"] for r in rows] == [1, 1] and [r["correct"] for r in rows] == [0, 1]
    assert rows[1]["xp"] > 0 and rows[0]["xp"] == 0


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
    assert today["placed"] is False
    card = svc.store.all_cards()[0]
    r = (await c.post("/api/v1/learn/review", json={"card_id": card.id, "rating": 3, "seconds": 300})).json()
    assert r["xp"] >= 2 and r["streak"] == 0 and 0 < r["goal_progress"] < 1  # 2 min of 5 so far
    assert (await c.post("/api/v1/learn/review", json={"card_id": 999, "rating": 3})).status_code == 404
    assert (await c.post("/api/v1/learn/review", json={"card_id": card.id, "rating": 7})).status_code == 422
    p = (await c.get("/api/v1/learn/progress")).json()
    svc.store.set_level("read", "B1")
    assert (await c.get("/api/v1/learn/today")).json()["placed"] is True
    assert len(p["activity"]) == 84 and len(p["due_forecast"]) == 7 and p["levels"]["read"] == "A1"
    assert p["streak"]["current"] == 0 and "minutes" in p["week"]
    s = (await c.post("/api/v1/learn/settings", json={"french_days": ["sat"], "full_switch": True})).json()
    assert s["french_days"] == ["sat"] and s["full_switch"] is True
    assert (await c.post("/api/v1/learn/settings", json={"french_days": ["nope"]})).status_code == 400
    assert (await c.get("/api/v1/learn/settings")).json()["surfaces"] == ["chat"]
    s = (
        await c.post("/api/v1/learn/settings", json={"french_days_random_per_week": 2, "pause_today": True})
    ).json()
    assert s["french_days_random_per_week"] == 2 and s["paused_until"]
    t = (await c.get("/api/v1/learn/today")).json()
    assert t["paused"] is True and t["french_day"] is False
    assert (await c.post("/api/v1/learn/settings", json={"pause_today": False})).json()[
        "paused_until"
    ] is None


async def test_api_review_client_id_counts_once(client):
    c, svc = client
    await svc.start()
    svc.store.add_card("a", "b", now=MON - timedelta(days=3))
    card = svc.store.all_cards()[0]
    body = {"card_id": card.id, "rating": 3, "seconds": 60, "client_id": "r1"}
    first = (await c.post("/api/v1/learn/review", json=body)).json()
    again = (await c.post("/api/v1/learn/review", json=body)).json()
    assert again == first
    n = svc.store.db.execute("SELECT COUNT(*) FROM review_log").fetchone()[0]
    assert n == 1


def test_feature_contract(tmp_path):
    f = LearningFeature()
    assert f.name == "learning" and f.app_capability == "learning" and not f.enabled(LearningConfig())
    assert f.enabled(LearningConfig(enabled=True))
    svc = f.build(FeatureContext(None, {}, tmp_path, TZ), LearningConfig(enabled=True))
    assert (tmp_path / "learning.db").exists() and "learn_start" in f.prompt()
    assert set(f.mcp_servers()) == {"learning"} and set(f.commands()) == {"learn"} and svc is f.svc


async def test_config_rescue_false_wins_over_stored_setting():
    svc, clock, sent = make({"immersion": {"surfaces": ["chat"], "rescue": False, "rescue_hour": 19}})
    svc.store.update_settings(rescue_switch=True, rescue_active_until=MON + timedelta(hours=5))
    assert svc.immersion_line("chat") is None  # even a stale stored rescue window is ignored
    svc.update_settings(rescue_switch=True)
    assert not svc.settings_dict()["rescue_switch"]
    svc.store.update_settings(rescue_switch=True)
    svc2 = LearningService(svc.cfg, svc.store, TZ, clock=clock)  # restart: config enforced and stored
    assert not svc2.store.get_settings().rescue_switch
    svc.store.add_session(MON.date() - timedelta(days=1), 10)
    svc.store.update_settings(enabled_on=(MON.date() - timedelta(days=5)).isoformat())
    clock.now = MON.replace(hour=21)
    assert not await rescue_check(svc) and not sent


async def test_rescue_ends_at_local_midnight_and_pause_wins_mid_rescue():
    svc, clock, sent = make({"immersion": {"surfaces": ["chat"], "rescue": True, "rescue_hour": 19}})
    svc.store.add_session(MON.date() - timedelta(days=1), 10)
    svc.store.update_settings(enabled_on=(MON.date() - timedelta(days=5)).isoformat())
    clock.now = MON.replace(hour=20)
    assert await rescue_check(svc)
    assert svc.store.get_settings().rescue_active_until == (MON + timedelta(days=1)).replace(hour=0, minute=0)
    assert svc.immersion_line("chat") is not None
    clock.now = MON.replace(hour=23, minute=59)
    assert svc.immersion_line("chat") is not None
    svc.pause_today(True)
    assert svc.immersion_line("chat") is None
    clock.now = MON + timedelta(days=1, hours=1)
    assert svc.immersion_line("chat") is None  # next morning: German again


async def test_widgets_and_unlisted_surfaces_stay_german_and_line_lists_exclusions():
    svc, _, _ = make({"immersion": {"surfaces": ["chat"], "french_days": ["mon"]}})
    assert svc.immersion_line("widgets") is None and svc.immersion_line("notifications") is None
    line = svc.immersion_line("chat")
    assert line and "tool arguments" in line and "sub-agent" in line and "learn_pause_today" in line


async def test_api_vocab_filters_counts_and_practice(client):
    c, svc = client
    st = svc.store
    t = MON
    st.add_card("été", "Sommer", now=t, source="lesson")
    st.add_card("Zèbre", "Zebra", now=t, source="life")
    st.add_card("le pain", "das Brot", example="Un pain.", now=t, source="correction")
    ids = {x.front: x.id for x in st.all_cards()}
    from personal_claude_assistant.learning.fsrs import REVIEW, MemState

    def review(cid, stab, due):
        st.save_review(cid, MemState(REVIEW, stab, 5.0, due, t, 3, 0), 3, t.date(), t)

    review(ids["été"], 30.0, t + timedelta(days=20))  # known
    review(ids["le pain"], 2.0, t - timedelta(days=1))  # due
    r = (await c.get("/api/v1/learn/vocab")).json()
    assert [x["front"] for x in r["cards"]] == ["le pain", "été", "Zèbre"]  # due first, then A-Z
    assert r["counts"]["status"] == {"new": 1, "learning": 0, "known": 1, "due": 1}
    assert r["counts"]["source"] == {"lesson": 1, "life": 1, "mistake": 1} and r["total"] == 3
    assert r["cards"][0]["source"] == "mistake" and r["cards"][0]["reviews"] == 3
    assert [x["front"] for x in (await c.get("/api/v1/learn/vocab?q=ETE")).json()["cards"]] == ["été"]
    assert [x["front"] for x in (await c.get("/api/v1/learn/vocab?q=brot")).json()["cards"]] == ["le pain"]
    r = (await c.get("/api/v1/learn/vocab?status=new&limit=1")).json()
    assert [x["front"] for x in r["cards"]] == ["Zèbre"] and r["counts"]["source"]["life"] == 1
    assert (await c.get("/api/v1/learn/vocab?source=life")).json()["total"] == 1
    assert (await c.get("/api/v1/learn/vocab?status=bogus")).status_code == 400
    p = await c.post("/api/v1/learn/practice", json={"card_ids": [ids["été"], ids["Zèbre"], 999]})
    assert p.json() == {"updated": 2}
    due = [x.front for x in st.due_cards(svc.now())]
    assert due[:2] == ["été", "Zèbre"] or set(due[:2]) == {"été", "Zèbre"}
    assert set(due) == {"été", "Zèbre", "le pain"}
    assert (await c.post("/api/v1/learn/practice", json={"card_ids": []})).status_code == 422


def test_migration_adds_en_column_to_old_database(tmp_path):
    import sqlite3

    path = tmp_path / "old.db"
    con = sqlite3.connect(path)
    con.executescript(
        "CREATE TABLE decks (id INTEGER PRIMARY KEY, language TEXT UNIQUE NOT NULL);"
        "CREATE TABLE cards (id INTEGER PRIMARY KEY, deck_id INTEGER NOT NULL, front TEXT NOT NULL,"
        " back TEXT NOT NULL, example TEXT NOT NULL DEFAULT '', source TEXT NOT NULL DEFAULT 'manual',"
        " tags TEXT NOT NULL DEFAULT '', state INTEGER NOT NULL DEFAULT 0, stability REAL NOT NULL DEFAULT 0,"
        " difficulty REAL NOT NULL DEFAULT 0, due TEXT NOT NULL, last_review TEXT, reps INTEGER NOT NULL"
        " DEFAULT 0, lapses INTEGER NOT NULL DEFAULT 0, created TEXT NOT NULL, UNIQUE (deck_id, front));"
        "INSERT INTO decks VALUES (1, 'fr');"
        "INSERT INTO cards (deck_id, front, back, due, created) VALUES"
        " (1, 'le lait', 'die Milch', '2026-12-01T00:00:00', '2026-12-01T00:00:00');"
    )
    con.commit()
    con.close()
    store = LearningStore(path)
    card = store.all_cards()[0]
    assert card.front == "le lait" and card.back == "die Milch" and card.en == ""
    store.close()
    store = LearningStore(path)  # second open: migration is idempotent
    assert store.cards_missing_en() == [(card.id, "le lait")]
    store.close()


async def test_backfill_en_batches_bare_fronts_once(client):
    c, svc = client
    svc.store.add_card("le lait", "die Milch", example="Je bois du lait.", now=MON)
    svc.store.add_card("le pain", "das Brot", en="bread", now=MON)
    svc.store.add_card("la rue", "die Straße", now=MON)
    prompts: list[str] = []

    async def oneshot(prompt, **k):
        prompts.append(prompt)
        return json.dumps({"le lait": "milk", "la rue": "street"})

    svc.oneshot = oneshot
    r = (await c.get("/api/v1/learn/vocab")).json()
    assert len(prompts) == 1 and "le lait" in prompts[0] and "la rue" in prompts[0]
    assert "le pain" not in prompts[0] and "Je bois" not in prompts[0]  # bare missing fronts only
    by = {x["front"]: x for x in r["cards"]}
    assert by["le lait"]["en"] == "milk" and by["le lait"]["de"] == "die Milch"
    assert by["le pain"]["en"] == "bread"
    assert svc.store.cards_missing_en() == []
    assert await svc.backfill_en() == 0 and len(prompts) == 1  # nothing left: no second call
    assert [x["front"] for x in (await c.get("/api/v1/learn/vocab?q=STREET")).json()["cards"]] == ["la rue"]
    assert [x["front"] for x in (await c.get("/api/v1/learn/vocab?q=strasse")).json()["cards"]] == ["la rue"]


async def test_backfill_en_failure_is_swallowed_and_throttled(client):
    c, svc = client
    svc.store.add_card("le lait", "die Milch", now=MON)
    calls = []

    async def oneshot(prompt, **k):
        calls.append(1)
        raise RuntimeError("down")

    svc.oneshot = oneshot
    assert (await c.get("/api/v1/learn/vocab")).status_code == 200
    assert (await c.get("/api/v1/learn/vocab")).status_code == 200
    assert len(calls) == 1


async def test_base_language_setting(client):
    c, svc = client
    assert (await c.get("/api/v1/learn/settings")).json()["base_language"] == "de"
    s = (await c.post("/api/v1/learn/settings", json={"base_language": "en"})).json()
    assert s["base_language"] == "en"
    assert (await c.get("/api/v1/learn/settings")).json()["base_language"] == "en"
    assert (await c.post("/api/v1/learn/settings", json={"base_language": "fr"})).status_code == 400


async def test_new_cards_carry_english_from_unit_and_add():
    svc, _, _ = make()
    unit = json.dumps(
        {
            "title": "T",
            "items": [{"front": "le lait", "back": "die Milch", "en": "milk", "example": "x", "tags": []}],
        }
    )

    async def oneshot(prompt, **k):
        return unit

    svc.oneshot = oneshot
    svc.kv  # noqa: B018
    await svc.ensure_unit()
    await svc.start()
    assert svc.store.all_cards()[0].en == "milk"
    svc.add("le pain", "das Brot", en="bread")
    assert {c.front: c.en for c in svc.store.all_cards()}["le pain"] == "bread"
