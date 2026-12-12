"""The sectioned brief: fixed order, switches, adaptive weekend/travel, empty sections omitted, spoken text,
chat text, and the old fields still being there."""

from __future__ import annotations

from datetime import timedelta

from test_brief import FACTS, SAT, TUE, prefs, service

from personal_claude_assistant.config import BriefingConfig
from personal_claude_assistant.routines import brief_sections as bs
from personal_claude_assistant.routines.brief import build_brief

FOCUS = [
    {
        "id": 7,
        "text": "Pay invoice",
        "due": "2026-03-09",
        "priority": "high",
        "project": None,
        "overdue": True,
    },
    {
        "id": 8,
        "text": "Write report",
        "due": "2026-03-10",
        "priority": "none",
        "project": "work",
        "overdue": False,
    },
]
FULL = {
    **FACTS,
    "todos": {**FACTS["todos"], "focus": FOCUS, "more": 2},
    "parcels": ["Parcel from Shop arrives today"],
    "health": ["Sleep 7h 10m", "Steps 5,200"],
    "money": ["Card limit at 90%"],
    "for_you": ["FC Test plays tonight"],
    "warnings": "Storm warning 14:00",
}


async def brief(tmp_path, facts=FULL, now=TUE, cfg=None, **kw):
    cfg = cfg or BriefingConfig(style="brief2", template_only=True)
    return await build_brief(facts, now, prefs(tmp_path), cfg, None, None, **kw)


def keys(b):
    return [s["key"] for s in b.sections]


async def test_sections_fixed_order_and_shape(tmp_path):
    b = await brief(tmp_path)
    order = [k for k in bs.ORDER if k in keys(b)]
    assert keys(b) == order
    assert {
        "alerts",
        "weather",
        "appointments",
        "todos",
        "parcels",
        "mail",
        "health",
        "money",
        "foryou",
    } <= set(keys(b))
    for s in b.sections:
        assert {"key", "title", "icon", "lines", "priority"} <= set(s) and s["lines"]
    todos = next(s for s in b.sections if s["key"] == "todos")
    assert [i["id"] for i in todos["items"]] == [7, 8] and todos["lines"][-1] == "+2 more open"
    appt = next(s for s in b.sections if s["key"] == "appointments")
    assert appt["lines"][0].startswith("09:00 Dentist") and "Leave by 08:20 (train)" in appt["lines"]


async def test_switches_off_and_chat_default_off(tmp_path):
    cfg = BriefingConfig(style="brief2", template_only=True, sections={"money": False})
    b = await brief(tmp_path, cfg=cfg)
    assert "money" not in keys(b) and b.switches["chat"] is False and b.switches["todos"] is True
    p = prefs(tmp_path)
    p.put_switches({"parcels": False, "money": True})  # prefs beat the config
    b2 = await build_brief(FULL, TUE, p, cfg, None, None)
    assert "parcels" not in keys(b2) and "money" in keys(b2)


async def test_chat_text_is_a_pointer_unless_chat_switch_on(tmp_path):
    b = await brief(tmp_path)
    assert b.text.endswith("Open the app for the card.") and b.text.count("\n") == 1
    assert b.text.startswith("Tuesday")
    assert "Pay invoice" not in b.text  # the todos card is not duplicated
    cfg = BriefingConfig(style="brief2", template_only=True, sections={"chat": True})
    full = await brief(tmp_path, cfg=cfg)
    assert "**Todos**" in full.text and "Open the app" not in full.text


async def test_weekend_is_shorter_and_drops_work(tmp_path):
    facts = {**FULL, "events": [*FACTS["events"][1:], FACTS["events"][0]]}  # a work event first
    b = await brief(tmp_path, facts=facts, now=SAT)
    ks = keys(b)
    assert "mail" not in ks and "money" not in ks
    appt = next(s for s in b.sections if s["key"] == "appointments")
    assert "Team sync" not in " ".join(appt["lines"]) and "Dentist" in appt["lines"][0]
    todos = next(s for s in b.sections if s["key"] == "todos")
    assert len(todos["items"]) == 2 and all(len(s["lines"]) <= 2 for s in b.sections)


async def test_weekend_omits_unchanged_quiet_sections(tmp_path):
    p = prefs(tmp_path)
    cfg = BriefingConfig(style="brief2", template_only=True)
    first = await build_brief(FULL, SAT, p, cfg, None, None)
    again = await build_brief(FULL, SAT + timedelta(days=7), p, cfg, None, None)
    assert "health" in keys(first)
    assert "health" not in keys(again) and "foryou" not in keys(again)  # no change, no action
    assert "todos" in keys(again) and "appointments" in keys(again)
    # a weekday keeps them
    p2 = prefs(tmp_path / "x")
    await build_brief(FULL, TUE, p2, cfg, None, None)
    assert "health" in keys(await build_brief(FULL, TUE + timedelta(days=1), p2, cfg, None, None))


async def test_empty_sections_omitted_no_filler(tmp_path):
    b = await brief(tmp_path, facts={"todos": {"focus": FOCUS, "more": 0}})
    assert keys(b) == ["todos"]
    assert "nothing" not in " ".join(" ".join(s["lines"]) for s in b.sections).lower()
    empty = await brief(tmp_path, facts={})
    assert empty.sections == []


async def test_travel_day_keeps_timetable_and_drops_the_rest(tmp_path):
    facts = {
        **FULL,
        "destination_weather": {"place": "Elsewhere", "sky": "sun", "min": 5, "max": 15, "rain_pct": 0},
    }
    b = await brief(tmp_path, facts=facts, travel={"title": "Trip", "destination": "Elsewhere"})
    assert set(keys(b)) <= bs.TRAVEL_ON and "todos" not in keys(b) and "weather" in keys(b)


async def test_spoken_text_is_plain_sentences(tmp_path):
    b = await brief(tmp_path)
    assert b.spoken.startswith("Good morning. Tuesday")
    assert "Your focus: Pay invoice" in b.spoken and "First up:" in b.spoken
    assert not any(c in b.spoken for c in "⚠✉•→·**–") and b.spoken.endswith(".")
    assert bs.plain("⚠️ 09:00–10:00 **Call** · now") == "09:00 to 10:00 Call, now"


async def test_old_fields_still_present(tmp_path):
    b = await brief(tmp_path)
    assert b.card.sections and b.card.subtitle and b.lead_meta and b.card_text.startswith("**Good morning")
    assert b.sections and all("heading" in s and "why" in s for s in b.sections)


async def test_service_hero_spoken_and_switch_command(tmp_path):
    svc, chan = service(tmp_path, "brief2")
    svc.base_ctx.todos.add("Write report", due="2026-03-10")
    await svc.run_now("briefing")
    hero = await svc.briefing_hero()
    assert hero["sections"] and hero["card_sections"] and hero["leads"] and hero["context"]
    assert next(s for s in hero["sections"] if s["key"] == "todos")["items"][0]["text"] == "Write report"
    assert hero["switches"]["chat"] is False
    assert svc.briefing_spoken()["text"].startswith("Good morning")
    assert "money: off" in svc.brief_command("off money")
    out = svc.set_brief_prefs(None, "default", {"chat": True})
    assert out["switches"]["money"] is False and out["switches"]["chat"] is True
    assert "chat" in out["switch_keys"]
