"""The brief2 briefing: local facts (redaction, validator), card shape, budget, rules, prefs, buttons."""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta

import pytest

from personal_claude_assistant.board.store import KvStore
from personal_claude_assistant.calendar_g.client import Event
from personal_claude_assistant.config import BriefingConfig, RoutinesConfig, WebConfig
from personal_claude_assistant.core.interfaces import CardSection
from personal_claude_assistant.delegation.store import JobStore
from personal_claude_assistant.routines import brief_rules as rules
from personal_claude_assistant.routines.brief import build_brief, build_sections
from personal_claude_assistant.routines.brief_prefs import BriefPrefs
from personal_claude_assistant.routines.collectors import CollectCtx
from personal_claude_assistant.routines.facts import FactSheet, phrase
from personal_claude_assistant.routines.service import RoutineService
from personal_claude_assistant.routines.store import RoutineStore
from personal_claude_assistant.todos.store import TodoStore

TUE = datetime(2026, 3, 10, 8, 0)  # a Tuesday
SAT = datetime(2026, 3, 14, 9, 0)


def ev(title, start, end, kind="other", location="", all_day=False):
    return {
        "id": title, "cal_id": "c", "title": title, "start": start, "end": end,
        "all_day": all_day, "location": location, "kind": kind,
    }  # fmt: skip


class Model:
    """oneshot returns `text` (a callable gets the prompt); records every prompt."""

    def __init__(self, text="ok"):
        self.text, self.prompts = text, []

    async def oneshot(self, prompt, *, source, ref, model=None):
        self.prompts.append(prompt)
        return self.text(prompt) if callable(self.text) else self.text


def prefs(tmp_path) -> BriefPrefs:
    return BriefPrefs(KvStore(tmp_path / "state.db"))


# --- B60: facts local ----------------------------------------------------------------------------


def test_sheet_redacts_reinserts_and_validates():
    sheet = FactSheet()
    t = sheet.add("time", "09:00")
    e = sheet.add("event", "Dr. Example — blood test", "appointment(medical)")
    assert (t, e) == ("{T1}", "{E1}") and sheet.add("time", "09:00") == "{T1}"
    view = sheet.prompt_view()
    assert "{T1}=09:00" in view and "{E1}=appointment(medical)" in view and "Dr. Example" not in view
    assert sheet.reinsert("Go to {E1} at {T1}.") == "Go to Dr. Example — blood test at 09:00."
    assert sheet.reinsert("{E9}") is None
    assert sheet.validate("Go to Dr. Example — blood test at 09:00.")
    assert not sheet.validate("Go at 09:30.") and not sheet.validate("left {E1}")


async def test_phrase_reinserts_model_text_and_never_leaks_titles():
    sheet = FactSheet()
    event = sheet.add("event", "Secret Project Review", "appointment(work)")
    draft = f"Prep for {event} at {sheet.add('time', '14:00')}."
    model = Model("A calm one: {E1} is at {T1}, take your time.")
    out = await phrase(draft, sheet, model, "m", "t")
    assert out == "A calm one: Secret Project Review is at 14:00, take your time."
    assert "Secret Project" not in model.prompts[0] and "{T1}=14:00" in model.prompts[0]


@pytest.mark.parametrize(
    "bad", ["Review at {T1} or 15:30.", "Review {E7}.", "", "Review {E1} at {T1} {T1} 3 times"]
)
async def test_phrase_falls_back_when_validator_rejects(bad):
    sheet = FactSheet()
    draft = f"Review {sheet.add('event', 'Board', 'appointment(work)')} at {sheet.add('time', '14:00')}."
    assert await phrase(draft, sheet, Model(bad), None, "t") == "Review Board at 14:00."


async def test_phrase_template_only_and_failing_model():
    sheet = FactSheet()
    draft = f"At {sheet.add('time', '08:15')}: {sheet.add('headline', 'Pay rent')}."
    model = Model("x")
    assert await phrase(draft, sheet, None, None, "t") == "At 08:15: Pay rent."
    assert model.prompts == []

    class Boom:
        async def oneshot(self, *a, **k):
            raise RuntimeError("down")

    assert await phrase(draft, sheet, Boom(), None, "t") == "At 08:15: Pay rent."


# --- rules: B20 B21 B22 B30 B35 -------------------------------------------------------------------


def test_day_shape_and_leave():
    busy = [ev("a", "09:00", "11:30", "work"), ev("b", "11:30", "12:00")]
    assert rules.day_shape(busy) == "busy morning · free from 12:00"
    assert rules.day_shape([]) == "open day"
    assert rules.day_shape([ev("x", "15:00", "15:30")]) == "1 appointment · free from 15:30"
    line = rules.shape_line(busy, {"time": "08:20", "via": "train"})
    assert line == "busy morning · free from 12:00 · leave by 08:20 (train)"


def test_best_slot_and_pick_never_three_days():
    events = [ev("a", "09:00", "10:00"), ev("b", "10:30", "12:00")]
    assert rules.best_slot(events, "09:00", "18:00", 0, 60) == (12 * 60, 13 * 60)
    assert rules.best_slot(events, "09:00", "18:00", 17 * 60 + 30, 60) is None
    cands = [{"key": "a"}, {"key": "b"}]
    today = date(2026, 3, 10)
    hist = [{"date": "2026-03-09", "key": "a"}, {"date": "2026-03-08", "key": "a"}]
    assert rules.pick_one(cands, hist, today) == {"key": "b"}
    assert rules.pick_one(cands, hist[:1], today) == {"key": "a"}
    assert rules.pick_one([{"key": "a"}], hist, today) is None


def test_clothing_uses_out_and_back_times():
    hourly = [
        {"h": h, "temp": 4 + (h - 6) * 1.5, "rain": 70 if h == 16 else 10, "wind": 10} for h in range(24)
    ]
    events = [ev("a", "09:00", "10:00")]
    text = rules.clothing(hourly, events, {"time": "08:30"})
    assert text.startswith("Out 08:30–10:30:") and "coat" in text and "umbrella" not in text
    late = rules.clothing(hourly, [ev("b", "15:00", "17:00")], None)
    assert "umbrella" in late and late.startswith("Out 15:00–17:30")
    assert rules.clothing([], events, None) == ""


def test_closing_rotates_and_caps_the_joke():
    opts = {"countdown": "Trip in 12 days", "on_this_day": "On this day: x", "joke": "the usual joke"}
    seen = {rules.closing(opts, date(2026, 3, 10) + timedelta(days=n), None)[0] for n in range(3)}
    assert seen == {"countdown", "on_this_day", "joke"}
    today = date(2026, 3, 10)
    recent = today - timedelta(days=2)
    for n in range(6):
        got = rules.closing(opts, today + timedelta(days=n % 3), recent)
        assert got is not None and got[0] != "joke"
    assert rules.closing({}, today, None) is None
    assert len(rules.closing({"joke": "x" * 400}, today, None)[1]) <= rules.MAX_CLOSING


def test_budget_by_day_type_and_folds():
    assert rules.line_budget(TUE, 0, 0) == 10 and rules.line_budget(SAT, 0, 0) == 6
    assert rules.line_budget(TUE, 3, 2) == 16 and rules.line_budget(TUE, 9, 2) == 17
    secs = [
        rules.Sec("today", "Today", ["a", "b", "c"]),
        rules.Sec("markets", "Markets", ["up"]),
        rules.Sec("usage", "Usage", ["5h 90%"], notable=True),
        rules.Sec("football", "Football", ["FC 1-0"]),
        rules.Sec("mail", "Mail", []),
    ]
    shown, folds = rules.apply_budget(secs, 10, {"today"})
    assert [s.key for s in shown] == ["today", "usage"]  # empty vanishes, quiet ones fold
    assert folds == ["Markets: up", "Football: FC 1-0"]
    shown, _ = rules.apply_budget([rules.Sec("todos", "Todos", list("abcdef"))], 10, {"todos"})
    assert shown[0].lines == ["a", "b", "c", "… +3 more"]
    tight, over = rules.apply_budget(
        [rules.Sec("today", "Today", list("abcd")), rules.Sec("health", "Health", ["h1", "h2", "h3"])],
        5,
        set(),
    )
    assert [s.key for s in tight] == ["today"] and over == ["Health: h1"]


def test_unchanged_sections_rank_below_new_ones():
    a, b = rules.Sec("todos", "Todos", ["x"]), rules.Sec("mail", "Mail", ["y"])
    assert rules.score(a, True) > rules.score(a, False)
    shown, _ = rules.apply_budget([a, b], 10, {"todos"})
    assert [s.key for s in shown] == ["todos", "mail"]


# --- prefs (B41) ----------------------------------------------------------------------------------


def test_prefs_roundtrip_validation_and_tomorrow(tmp_path):
    p = prefs(tmp_path)
    assert p.get() == {}
    assert p.put({"markets": "off", "mail": "less", "todos": "normal"}) == {"markets": "off", "mail": "less"}
    assert p.get() == {"markets": "off", "mail": "less"} and p.get("sam") == {}
    for bad in ({"nope": "off"}, {"mail": "silent"}):
        with pytest.raises(ValueError):
            p.put(bad)
    day = p.set_tomorrow("  call   the bank ", TUE)
    assert day == "2026-03-11" and p.tomorrow(date(2026, 3, 11)) == "call the bank"
    assert p.tomorrow(date(2026, 3, 10)) is None and p.tomorrow(date(2026, 3, 12)) is None


def test_monthly_drop_question(tmp_path):
    p = prefs(tmp_path)
    assert p.suggest_drop(datetime(2026, 2, 1)) is None  # first run only starts the period
    for _ in range(12):
        p.shown(["markets", "todos"])
    p.opened("todos")
    assert p.suggest_drop(datetime(2026, 2, 20)) is None  # same month
    assert p.suggest_drop(datetime(2026, 3, 2)) == "markets"
    assert p.suggest_drop(datetime(2026, 3, 3)) is None  # asked once a month
    q = prefs(tmp_path / "x")
    for _ in range(12):
        q.shown(["markets"])
    q.suggest_drop(datetime(2026, 2, 1))
    assert q.suggest_drop(datetime(2026, 3, 1)) is None  # opens are not tracked at all: no nagging
    with pytest.raises(ValueError):
        p.opened("bogus")


# --- build: card shape, sections, buttons --------------------------------------------------------

FACTS = {
    "events": [
        ev("Dentist Dr. Example", "09:00", "10:00", "medical", "Main St 1"),
        ev("Team sync", "10:30", "11:00", "work"),
    ],
    "leave": {"time": "08:20", "via": "train"},
    "weather": {"city": "Testville", "min": 4, "max": 12, "rain_pct": 60, "sky": "rain"},
    "hourly": [{"h": h, "temp": 5 + (h - 6) * 0.5, "rain": 60, "wind": 12} for h in range(24)],
    "todos": {"overdue": ["Pay invoice 4711"], "today": ["Write report"]},
    "tasks": {
        "waiting_for_you": [{"id": "j1", "agent": "research", "task": "pick a venue", "status": "waiting"}]
    },
    "mail": {
        "summary": "s",
        "junk_count": 12,
        "needs_reply": [{"from": "Ann", "subject": "Plans", "why": "asks"}],
    },
    "stocks": {"positions": [{"name": "ETF", "day_pct": 0.3, "held": True}], "total": {"day_pct": 0.3}},
    "football": ["FC Test 2–1 (Sat)"],
    "plan": {"windows": [{"window": "5h", "percent": 30}]},
    "slept": {
        "nightshift": {"commits": 3, "tests_ok": True},
        "delegation": [{"job": "j9", "agent": "research", "text": "3 venues compared"}],
        "jobs": ["Acme — Engineer", "Beta — Dev"],
    },
    "closing": {"countdown": "Holiday in 12 days"},
}


async def test_build_brief_card_shape(tmp_path):
    p = prefs(tmp_path)
    cfg = BriefingConfig(style="brief2")
    model = Model(lambda prompt: "Heads up: {X1} needs you, window {T1}–{T2}.")
    brief = await build_brief(
        FACTS, TUE, p, cfg, model, "m", can_block=True, mail_needs_reply=1,
        report_url=lambda jid: f"https://d.example/tasks/{jid}",
    )  # fmt: skip
    card = brief.card
    leads = card.subtitle.splitlines()
    assert len(leads) == 3 and leads[0].startswith("busy morning") or "appointment" in leads[0]
    assert "leave by 08:20 (train)" in leads[0]
    assert (
        leads[1] == "Heads up: research: pick a venue needs you, window 11:00–12:00."
    )  # re-inserted verbatim
    assert "venue" not in model.prompts[0] and "Dr. Example" not in model.prompts[0]
    assert leads[2].startswith("Out 08:20–") and "umbrella" in leads[2]
    keys = [s.key for s in card.sections]
    assert keys[0] == "tasks" or "slept" in keys and keys.index("slept") < keys.index("mail")
    assert all(s.collapsed for s in card.sections) and all(s.why for s in card.sections)
    by = {s.key: s for s in card.sections}
    slept = by["slept"].lines
    assert slept[0] == "Night shift: 3 commit(s), tests green"
    assert any("[report](<https://d.example/tasks/j9>)" in x for x in slept)
    assert "Job search, top leads: Acme — Engineer · Beta — Dev" in slept
    assert "Mail agent: 12 sorted away, 1 need a reply" in slept
    assert "markets" not in by and "football" not in by and "usage" not in by
    assert "ETF" in " ".join(by["more"].lines) or "Markets" in " ".join(by["more"].lines)
    assert card.footer == "Holiday in 12 days" and card.accent == "attention"
    labels = {b.label for b in card.buttons}
    assert {"Plan my day"} <= labels and any(x.startswith("Remind me at ") for x in labels)
    assert [a.label for a in brief.actions] == ["Block it", "Add to list"]
    assert brief.actions[0].data["title"] == "research: pick a venue"
    assert "Pay invoice 4711" in brief.text and "While you slept" in brief.text


async def test_build_empty_sections_vanish_and_template_only(tmp_path):
    model = Model("never used")
    brief = await build_brief(
        {"todos": {"today": ["Write report"]}},
        TUE,
        prefs(tmp_path),
        BriefingConfig(template_only=True),
        model,
        None,
    )
    assert model.prompts == []
    assert [s.key for s in brief.card.sections] == ["todos"]
    assert brief.card.subtitle.splitlines() == [
        "open day",
        "The one that matters: Write report — best window 09:00–10:00.",
    ]


async def test_one_thing_never_three_days_running(tmp_path):
    p = prefs(tmp_path)
    facts = {"todos": {"overdue": ["Pay invoice"], "today": ["Write report"]}}
    seen = []
    for n in range(4):
        b = await build_brief(
            facts, TUE + timedelta(days=n), p, BriefingConfig(template_only=True), None, None
        )
        seen.append(b.one["text"])
    assert seen == ["Pay invoice", "Pay invoice", "Write report", "Pay invoice"]


async def test_tomorrow_note_leads_and_prefs_shape_sections(tmp_path):
    p = prefs(tmp_path)
    p.set_tomorrow("Call the landlord", TUE - timedelta(days=1))
    p.put({"mail": "off", "todos": "less", "health": "notable"})
    facts = {
        "todos": {"today": list("abcd")},
        "mail": {"summary": "s", "important": [{"from": "Ann", "subject": "x", "why": "y"}]},
        "health": ["sleep 7h", "rhr 55"],
    }
    b = await build_brief(facts, TUE, p, BriefingConfig(template_only=True), None, None)
    assert b.one["kind"] == "tomorrow" and "Call the landlord" in b.card.subtitle
    assert [s.key for s in b.card.sections] == ["todos"] and len(b.card.sections[0].lines) == 2
    assert {a.label for a in b.actions} == {"Add to list"}


def test_sections_alert_urgent_and_notable_markets():
    secs = {
        s.key: s for s in build_sections({"warnings": "Storm warning", "selfcheck": {"ok": 1, "total": 2}})
    }
    assert secs["alerts"].urgent and secs["selfcheck"].urgent
    big = {"stocks": {"positions": [], "total": {"day_pct": -3.1}}}
    assert {s.key: s for s in build_sections(big)}["markets"].notable


async def test_selfcheck_and_markets_unfold_when_notable(tmp_path):
    facts = {
        "selfcheck": {"ok": 1, "total": 2},
        "stocks": {"positions": [{"name": "ETF", "day_pct": -3.1, "held": True}], "total": {"day_pct": -3.1}},
    }
    b = await build_brief(facts, TUE, prefs(tmp_path), BriefingConfig(template_only=True), None, None)
    assert {s.key for s in b.card.sections} == {"selfcheck", "markets"} and b.card.accent == "attention"


async def test_closing_joke_weekly_and_drop_button(tmp_path):
    p = prefs(tmp_path)
    cfg = BriefingConfig(template_only=True)
    facts = {"closing": {"joke": "the joke"}, "todos": {"today": ["x"]}}
    assert (await build_brief(facts, TUE, p, cfg, None, None)).card.footer == "the joke"
    assert (await build_brief(facts, TUE + timedelta(days=3), p, cfg, None, None)).card.footer == ""
    assert (await build_brief(facts, TUE + timedelta(days=8), p, cfg, None, None)).card.footer == "the joke"
    q = prefs(tmp_path / "drop")
    q.suggest_drop(datetime(2026, 2, 1))
    for _ in range(12):
        q.shown(["football"])
    q.opened("todos")
    b = await build_brief({"todos": {"today": ["x"]}}, TUE, q, cfg, None, None)
    assert [a.label for a in b.actions] == ["Drop Football"] and "never opened" in b.card.footer


def test_collapsed_section_is_compact_on_discord():
    from personal_claude_assistant.channels.discord_cards import _section_text

    s = CardSection("Mail", ["one", "two", "three"], collapsed=True)
    assert _section_text(s) == "-# MAIL\none -# (+2)"
    assert _section_text(CardSection("Mail", ["one", "two"])) == "-# MAIL\none\ntwo"


# --- service: old style intact, brief2 end to end, buttons, command, API -------------------------------


class Chan:
    name = "fake"

    def __init__(self):
        self.sent, self.cards, self.actions = [], [], []

    async def send(self, msg):
        self.sent.append(msg.text)
        self.cards.append(msg.card)
        return ["m"]

    async def send_actions(self, chat_id, text, actions, on_action, **kw):
        self.sent.append(text)
        self.cards.append(kw.get("card"))
        self.actions = actions
        self.on_action = on_action
        return ["m"]

    @asynccontextmanager
    async def typing(self, chat_id):
        yield


class Cal:
    """Fake calendar client: one fixed event, records created blocks."""

    tz = None
    tokens = type("T", (), {"available": staticmethod(lambda: True)})()

    def __init__(self):
        self.created = []

    async def day(self, d):
        s = datetime(d.year, d.month, d.day, 9, 0).astimezone()
        return [Event("e1", "c1", "Main", "Standup", s, s + timedelta(minutes=30))]

    async def resolve(self, name):
        return type("C", (), {"id": "c1"})()

    async def create(self, cal_id, body):
        self.created.append((cal_id, body))


class Agent:
    async def oneshot(self, prompt, *, source, ref, model=None):
        return "phrased"

    async def run(self, key, prompt):
        raise AssertionError

    def reset(self, key):
        pass


def service(tmp_path, style, cal=None, cfg=None):
    cfg = cfg or RoutinesConfig(briefing={"style": style}, news={"enabled": False})
    db = tmp_path / "state.db"
    ctx = CollectCtx(
        now=TUE, todos=TodoStore(db), jobs=JobStore(db), usage=None, rate_limits=None, plan_file=None,
        web=WebConfig(enabled=False), cfg=cfg, kv=KvStore(db), calendar=cal,
    )  # fmt: skip
    chan = Chan()
    svc = RoutineService(cfg, RoutineStore(db), chan, "MAIN", ctx, Agent(), now_fn=lambda: TUE)
    return svc, chan


async def test_old_chief_style_still_composes(tmp_path):
    svc, chan = service(tmp_path, "chief")
    svc.base_ctx.todos.add("Write report", due="2026-03-10")
    await svc.run_now("briefing")
    assert chan.cards[-1].title.startswith("Good morning") and chan.cards[-1].sections
    assert not any(s.collapsed for s in chan.cards[-1].sections)
    assert BriefingConfig().style == "chief"  # old configs keep their style


async def test_brief2_end_to_end_with_block_it_and_add_to_list(tmp_path):
    cal = Cal()
    svc, chan = service(tmp_path, "brief2", cal)
    svc.base_ctx.todos.add("Write report", due="2026-03-10")
    await svc.run_now("briefing")
    card = chan.cards[-1]
    assert card.subtitle.splitlines()[0].startswith("1 appointment")
    assert svc.briefing_today()["items"] == card.subtitle.splitlines()[:3]
    assert "Block it" in chan.actions
    await chan.on_action("Block it")
    ((cal_id, body),) = cal.created
    assert cal_id == "c1" and body["summary"] == "Write report"
    assert body["start"]["dateTime"].startswith("2026-03-10T09:30") or "T10:" in body["start"]["dateTime"]
    assert any(m.startswith("Blocked ") for m in chan.sent)
    assert svc.prefs._stats()["_tracking"] is True  # a card callback counted as an open


async def test_held_night_results_fold_into_the_block_and_failures_keep_their_card(tmp_path):
    from personal_claude_assistant.delegation.bridge import ChatBridge
    from personal_claude_assistant.delegation.hold import ResultHold

    svc, chan = service(tmp_path, "brief2")
    bridge = ChatBridge({"fake": chan})
    bridge.hold = ResultHold(tmp_path / "hold.json")
    svc.manager = type("M", (), {"events": bridge, "store": svc.base_ctx.jobs, "registry": {}})()
    posted = []

    async def on_finished(job, held=True):
        posted.append(job.id)

    bridge.on_finished = on_finished
    jobs = svc.base_ctx.jobs
    ok = jobs.create("research", "compare venues", "fake", "c")
    bad = jobs.create("research", "broken", "fake", "c")
    jobs.update(ok.id, status="done", summary="3 venues compared")
    jobs.update(bad.id, status="failed", summary="boom")
    bridge.hold.hold(ok.id)
    bridge.hold.hold(bad.id)
    await svc.run_now("briefing")
    assert posted == [bad.id]
    slept = next(s for s in chan.cards[-1].sections if s.key == "slept")
    assert any("3 venues compared" in x for x in slept.lines)
    assert bridge.hold.held == []


def test_brief_command_and_prefs_api(tmp_path):
    svc, _ = service(tmp_path, "brief2")
    assert "Noted for the briefing on 2026-03-11" in svc.brief_command("tomorrow call the bank")
    assert svc.prefs.tomorrow(date(2026, 3, 11)) == "call the bank"
    assert svc.brief_command("off markets") == "markets: off."
    assert svc.brief_command("less nope").startswith("Usage")
    assert "markets=off" in svc.brief_command("prefs")
    assert svc.brief_command("on markets") == "markets: normal." and svc.prefs.get() == {}


async def test_brief_renders_held_notices_in_while_you_slept(tmp_path):
    facts = {"slept": {"held": ["Reminder: call Sam", "Quiz: 1 word"]}}
    b = await build_brief(
        facts, TUE, prefs(tmp_path), BriefingConfig(style="brief2", template_only=True), None, None
    )
    by = {s.key: s for s in b.card.sections}
    assert by["slept"].lines == ["Reminder: call Sam", "Quiz: 1 word"]


async def test_slept_collector_reads_the_gate_hook():
    from types import SimpleNamespace

    from personal_claude_assistant.routines.collectors import slept

    class Gate:
        def morning_info(self):
            return ["Reminder: call Sam"]

    ctx = SimpleNamespace(extra={"notifications": Gate()}, jobs=None, now=TUE, cfg=None)
    assert (await slept(ctx, "briefing")) == {"held": ["Reminder: call Sam"]}
