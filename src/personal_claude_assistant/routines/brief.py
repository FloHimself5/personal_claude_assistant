"""The brief2 morning briefing: 3 lead lines (fit a notification) + collapsed sections.

Facts come from the collectors and stay local: the model only phrases the "one thing" line around
placeholders (routines/facts.py); everything else is deterministic (routines/brief_rules.py)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from ..config import BriefingConfig
from ..core.interfaces import SAY_PREFIX, Card, CardAccent, CardButton, CardSection
from . import brief_editions as editions
from . import brief_rules as rules
from . import brief_sections as bs
from .brief_prefs import BriefPrefs
from .brief_rules import Sec
from .compose import (
    OneShot,
    _job_lines,
    _mail_sentence,
    _market_lines,
    _pairs,
    _selfcheck,
    _todo_lines,
    _usage_lines,
)
from .facts import FactSheet, phrase

WHY = {
    "alerts": "Weather warnings (DWD) and messages from your other instances.",
    "today": "Your calendar for today, the commute and the kitchen's best-before list.",
    "slept": "Night shift, tasks finished overnight, the job search's best leads and the mail agent.",
    "tasks": "Delegated tasks that wait for your answer.",
    "todos": "Your todo list (overdue and due today) and open follow-ups from memory.",
    "mail": "The nightly mail sort: important mail and mail that needs a reply.",
    "jobs": "Job-hunt pipeline exports (deadlines, interviews, replies).",
    "health": "Last night's sleep and yesterday's activity from your watch.",
    "markets": "Daily change of your watchlist and portfolio.",
    "football": "Your clubs' last result and next match.",
    "for_you": "Your interests: what scored highest today (strength x importance x freshness), at most 3.",
    "usage": "Plan usage windows and the week's model runs.",
    "selfcheck": "The latest self-check run.",
    "travel": "Travel day: today's timetable (calendar, transit, driving) and the destination's weather.",
    "week": "The week's shape from your calendar (Monday edition) and your goals for the week.",
    "more": "Quiet sections folded away: nothing notable or nothing new today.",
    "confirm": "To-dos that mail, trips or birthdays created: keep or drop each one.",
}
HEADINGS = {
    "alerts": "Alerts",
    "travel": "Travel",
    "week": "Week",
    "today": "Today",
    "slept": "While you slept",
    "tasks": "Waiting for you",
    "todos": "Todos",
    "mail": "Mail",
    "jobs": "Job hunt",
    "health": "Health",
    "markets": "Markets",
    "football": "Football",
    "for_you": "For you",
    "usage": "Usage",
    "selfcheck": "Self-check",
}


@dataclass
class Action:
    """A button whose click runs code in the service (``block``, ``add_todo``, ``drop``)."""

    label: str
    kind: str
    data: dict[str, Any] = field(default_factory=dict)


@dataclass
class Brief:
    text: str
    card: Card
    actions: list[Action] = field(default_factory=list)
    one: dict[str, Any] | None = None
    slot: tuple[int, int] | None = None
    shown: list[str] = field(default_factory=list)
    needs_reply: int = 0
    lead_meta: list[dict[str, Any]] = field(default_factory=list)
    """One per lead line: {text, kind, until: "HH:MM"|None}; the Today hero swaps a line out at `until`."""
    leave: dict[str, Any] | None = None
    closing: str = ""
    sections: list[dict[str, Any]] = field(default_factory=list)
    """The sectioned brief (routines/brief_sections.py): [{key, title, icon, lines, priority, items?}]."""
    context: str = ""
    """One line at the top: the day and what matters most."""
    spoken: str = ""
    """The same content as short spoken sentences (``GET /briefing/spoken``)."""
    card_text: str = ""
    """The previous long text (lead lines + every card section)."""
    switches: dict[str, bool] = field(default_factory=dict)


# --- sections ------------------------------------------------------------------------------------


def confirm_lines(inbox: list[dict[str, Any]], limit: int = 4) -> list[str]:
    lines = [f"{x['text']}" + (f" (due {x['due'][:10]})" if x.get("due") else "") for x in inbox[:limit]]
    if len(inbox) > limit:
        lines.append(f"+{len(inbox) - limit} more in your To-do inbox")
    return lines


def todo_actions(t: dict[str, Any]) -> list[Action]:
    """Buttons for the oldest slipped to-do (tomorrow / next week / someday / drop) and the first inbox item
    (keep / drop); one of each per brief, the rest follow on the next day."""
    out: list[Action] = []
    if slipped := t.get("slipped"):
        x = max(slipped, key=lambda s: s.get("days", 0))
        tag = x["text"][:22]
        for when, label in (("tomorrow", "Tomorrow"), ("next week", "Next week"), ("someday", "Someday")):
            out.append(Action(f"{label}: {tag}", "todo_move", {"id": x["id"], "when": when}))
        out.append(Action(f"Drop: {tag}", "todo_drop", {"id": x["id"]}))
    if inbox := t.get("inbox"):
        x = inbox[0]
        tag = x["text"][:22]
        out.append(Action(f"Keep: {tag}", "todo_accept", {"id": x["id"]}))
        out.append(Action(f"Skip: {tag}", "todo_drop", {"id": x["id"]}))
    return out


def _event_line(e: dict[str, Any]) -> str:
    when = "all day" if e.get("all_day") else f"{e['start']}–{e['end']}"
    return f"{when} {e['title']}"


def _link(text: str, job: str, report_url: Callable[[str], str | None] | None) -> str:
    url = report_url(job) if report_url else None
    return f"{text} · [report](<{url}>)" if url else f"{text} · task {job}"


def _slept_lines(
    facts: dict[str, Any], absorbed: list[dict[str, str]], report_url: Callable[[str], str | None] | None
) -> tuple[list[str], bool]:
    """(lines, notable). `absorbed` = held night results the service took over (agent/text/job)."""
    s = facts.get("slept") or {}
    out: list[str] = []
    notable = False
    if n := s.get("nightshift"):
        tests = {True: "tests green", False: "tests FAILING"}.get(n.get("tests_ok"), "tests not run")
        notable = n.get("tests_ok") is False
        q = f", {len(n['questions'])} open question(s)" if n.get("questions") else ""
        hint = " (/night merge)" if n.get("branch") else ""
        out.append(f"Night shift: {n.get('commits', 0)} commit(s), {tests}{q}{hint}")
    if line := s.get("security"):
        out.append(str(line))
    if line := s.get("backup"):
        out.append(str(line))
    for held in (s.get("held") or [])[:5]:  # notifications held during quiet hours
        out.append(str(held))
    if len(s.get("held") or []) > 5:
        out.append(f"… +{len(s['held']) - 5}")
    seen = set()
    for d in [*(s.get("delegation") or []), *absorbed]:
        if d["job"] in seen:
            continue
        seen.add(d["job"])
        out.append(_link(f"{d['agent']}: {d['text']}", d["job"], report_url))
    if jobs := s.get("jobs"):
        out.append("Job search, top leads: " + " · ".join(jobs[:3]))
    m = facts.get("mail") or {}
    bits = []
    if m.get("junk_count"):
        bits.append(f"{m['junk_count']} sorted away")
    if m.get("needs_reply"):
        bits.append(f"{len(m['needs_reply'])} need a reply")
    if bits:
        out.append("Mail agent: " + ", ".join(bits))
    return out, notable


def _mail_section(m: dict[str, Any] | None) -> tuple[list[str], bool]:
    if not m:
        return [], False
    if "note" in m and not m.get("summary"):
        return [str(m["note"])], False
    items = list(m.get("important") or [])
    seen = {(i.get("from"), i.get("subject")) for i in items}
    items += [i for i in m.get("needs_reply") or [] if (i.get("from"), i.get("subject")) not in seen]
    lines = [_mail_sentence(i) for i in items[:4]]
    return lines, bool(m.get("needs_reply"))


def _market_notable(st: Any) -> bool:
    if not isinstance(st, dict):
        return False
    t = (st.get("total") or {}).get("day_pct")
    moves = [abs(p.get("day_pct") or 0) for p in st.get("positions", [])]
    return (t is not None and abs(t) >= 2) or any(m >= 3 for m in moves)


def _usage_notable(facts: dict[str, Any]) -> bool:
    p = facts.get("plan") or {}
    return bool(p.get("warnings")) or any(w.get("percent", 0) >= 80 for w in p.get("windows", []))


def build_sections(
    facts: dict[str, Any],
    absorbed: list[dict[str, str]] | None = None,
    report_url: Callable[[str], str | None] | None = None,
    week: list[str] | None = None,
    travel: list[str] | None = None,
) -> list[Sec]:
    events = facts.get("events") or []
    t = facts.get("todos") or {}
    todo = _todo_lines(t) + [f"↩ {x}" for x in (facts.get("open_followups") or [])[:3]]
    slept, slept_notable = _slept_lines(facts, absorbed or [], report_url)
    mail, mail_notable = _mail_section(facts.get("mail"))
    check, failed = _selfcheck(facts)
    alerts = [str(x) for x in (facts.get("warnings"),) if x] + [f"✉ {x}" for x in facts.get("messages") or []]
    today = (
        [_event_line(e) for e in events]
        + [str(x) for x in facts.get("commute") or []]
        + [str(x) for x in (facts.get("kitchen"),) if x]
    )
    football = list(facts.get("football") or [])
    raw: dict[str, tuple[list[str], dict[str, bool]]] = {
        "alerts": (alerts, {"urgent": True}),
        "travel": (travel or [], {"urgent": True}),
        "week": (week or [], {"notable": True}),
        "today": (today, {}),
        "for_you": ([str(x) for x in facts.get("for_you") or []], {"notable": bool(facts.get("for_you"))}),
        "slept": (slept, {"notable": slept_notable}),
        "tasks": (
            [
                f"⏳ {k['agent']} ({k['id']}): {k['task']}"
                for k in (facts.get("tasks") or {}).get("waiting_for_you", [])
            ],
            {"urgent": True},
        ),
        "todos": (todo, {"notable": bool(t.get("overdue"))}),
        "mail": (mail, {"notable": mail_notable}),
        "jobs": (_job_lines(facts.get("jobs")), {}),
        "health": (_pairs(list(facts.get("health") or [])), {}),
        "markets": (_market_lines(facts.get("stocks")), {"notable": _market_notable(facts.get("stocks"))}),
        "football": (football, {"notable": any("today" in x.lower() for x in football)}),
        "usage": (_usage_lines(facts), {"notable": _usage_notable(facts)}),
        "selfcheck": ([check] if check else [], {"urgent": failed}),
    }
    return [Sec(k, HEADINGS[k], lines, WHY[k], **flags) for k, (lines, flags) in raw.items()]


# --- the one thing -------------------------------------------------------------------------------


def candidates(
    facts: dict[str, Any], note: str | None, goals: list[str] | None = None
) -> list[dict[str, Any]]:
    """Ordered candidates: your note for today, a waiting task, overdue, today's timed todo, other
    todos, the first non-routine appointment. Keys are stable across days (text hash)."""
    out: list[dict[str, Any]] = []

    def add(kind: str, text: str, ph_kind: str) -> None:
        out.append({"key": f"{kind}:{text.lower()[:60]}", "kind": kind, "text": text, "ph": ph_kind})

    if note:
        add("tomorrow", note, "other")
    for g in goals or []:
        add("goal", g, "other")
    for k in (facts.get("tasks") or {}).get("waiting_for_you", []):
        add("task", f"{k['agent']}: {k['task']}", "other")
    t = facts.get("todos") or {}
    for x in t.get("overdue", []):
        add("todo", x, "headline")
    for x in t.get("today", []):
        add("todo", x, "headline")
    for e in rules.timed(facts.get("events") or []):
        if e.get("kind") != "other" or e.get("location"):
            add("event", f"{e['title']} {e['start']}", "event")
            out[-1]["time"] = e["start"]
            out[-1]["title"] = e["title"]
            break
    return out


def one_line_draft(
    one: dict[str, Any], slot: tuple[int, int] | None, sheet: FactSheet, events: list[dict[str, Any]]
) -> str:
    """The "one thing" sentence with placeholders (the template; the model may rephrase it)."""
    if one["kind"] == "event":
        label = next((e["kind"] for e in events if e["title"] == one.get("title")), "other")
        ph = sheet.add("event", str(one["title"]), f"appointment({label})")
        t = sheet.add("time", str(one["time"]))
        return f"The one that matters: {ph} at {t}."
    label = {
        "task": "task waiting for you",
        "tomorrow": "your note for today",
        "goal": "goal of the week",
    }.get(one["kind"], "todo")
    ph = sheet.add(one["ph"], one["text"], label)
    line = f"The one that matters: {ph}."
    if slot:
        line = (
            line[:-1]
            + f" — best window {sheet.add('time', rules.hm(slot[0]))}–{sheet.add('time', rules.hm(slot[1]))}."
        )
    return line


# --- build ---------------------------------------------------------------------------------------

SECTION_WHY = {
    "alerts": WHY["alerts"], "weather": "Today's forecast and what to wear.",
    "appointments": "Your first appointment today and the leave-by.",
    "todos": WHY["todos"], "parcels": "Parcels on their way (from the mail sort).",
    "eatsoon": "Fridge food to eat in the next days (best-before).",
    "mail": WHY["mail"], "health": WHY["health"], "money": "Money alerts and big market moves.",
    "foryou": WHY["for_you"], "app": "The one thing, the week's shape and what happened overnight.",
}  # fmt: skip


def bs_why(key: str) -> str:
    return SECTION_WHY.get(key, "")


def _text(title: str, leads: list[str], secs: list[CardSection], closing: str) -> str:
    parts = [f"**{title}**", *leads]
    for s in secs:
        parts.append(f"**{s.heading}**")
        parts.extend(s.lines)
    if closing:
        parts.append(closing)
    return "\n".join(parts)


async def build_brief(
    facts: dict[str, Any],
    now: datetime,
    prefs: BriefPrefs,
    cfg: BriefingConfig,
    agent: OneShot | None,
    model: str | None,
    *,
    person: str = "default",
    absorbed: list[dict[str, str]] | None = None,
    report_url: Callable[[str], str | None] | None = None,
    can_block: bool = False,
    mail_needs_reply: int = 0,
    week: list[str] | None = None,
    goals: list[str] | None = None,
    ask_goals: list[str] | None = None,
    travel: dict[str, str] | None = None,
    calm: bool = False,
) -> Brief:
    today = now.date()
    now_min = now.hour * 60 + now.minute
    events: list[dict[str, Any]] = facts.get("events") or []
    leave = facts.get("leave")
    sheet = FactSheet()
    llm = None if cfg.template_only else agent

    # B21: the one thing + the best free slot
    travel_lines: list[str] = []
    if travel:  # B52: timetable first; kitchen / todos / markets stay out
        facts = {k: v for k, v in facts.items() if k not in ("kitchen", *editions.HIDDEN_IN_TRAVEL)}
        travel_lines = editions.travel_lines(events, leave, [str(x) for x in facts.get("commute") or []])
    one = rules.pick_one(candidates(facts, prefs.tomorrow(today), goals), prefs.picks(), today)
    slot = rules.best_slot(events, cfg.work_start, cfg.work_end, now_min, cfg.block_minutes)
    leads: list[str] = []
    meta: list[dict[str, Any]] = []
    shape = rules.shape_line(events, leave)
    if travel:
        shape = f"Travel day: {travel['title']}" + (f" · leave by {leave['time']}" if leave else "")
    leads.append(shape or "open day")
    meta.append({"text": leads[0], "kind": "shape", "until": (leave or {}).get("time")})
    if one:
        leads.append(await phrase(one_line_draft(one, slot, sheet, events), sheet, llm, model, "brief:one"))
        meta.append({"text": leads[-1], "kind": "one", "until": None})
    if travel and (dw := facts.get("destination_weather")):
        leads.append(f"{dw['place']}: {dw['sky']}, {dw['min']}–{dw['max']}°C, rain {dw['rain_pct']}%")
    elif cloth := rules.clothing(
        facts.get("hourly") or [], events, leave, now_min if now_min > 6 * 60 else 0
    ):
        leads.append(cloth)
    elif w := facts.get("weather"):
        leads.append(f"{w['sky']}, {w['min']}–{w['max']}°C, rain {w['rain_pct']}%")
    if len(leads) > len(meta):
        meta.append({"text": leads[-1], "kind": "weather", "until": None})
    weather_line = leads[-1] if meta[-1]["kind"] == "weather" else ""

    # sections: scoring, budget, prefs, folds
    secs = build_sections(facts, absorbed, report_url, week, travel_lines)
    contents = {s.key: s.lines for s in secs if s.lines}
    overnight = len(next((s.lines for s in secs if s.key == "slept"), []))
    budget = rules.line_budget(now, len(rules.timed(events)), overnight)
    if calm:  # A27: after a short night, fewer lines
        budget = max(4, round(budget * 0.6))
    sc_text, sc_failed = _selfcheck(facts)
    switches = bs.resolve_switches(cfg.sections, prefs.switches(person))
    sec_lines = {s.key: s.lines for s in secs}
    sect_args: dict[str, Any] = {
        "one_line": leads[1] if one else "",
        "weather_line": weather_line,
        "week": week,
        "slept": [*sec_lines.get("slept", []), *sec_lines.get("tasks", []), *sec_lines.get("jobs", [])],
        "alerts": [*sec_lines.get("alerts", []), *([sc_text] if sc_failed and sc_text else [])],
        "switches": switches,
        "travel": bool(travel),
        "travel_lines": travel_lines,
    }  # fmt: skip
    first = bs.build(facts, now, **sect_args)
    contents_all = {**contents, **{f"s:{x.key}": x.lines for x in first}}
    changed = prefs.changed(contents_all, today)
    sections = bs.build(facts, now, changed={k[2:] for k in changed if k.startswith("s:")}, **sect_args)
    shown, folds = rules.apply_budget(secs, budget, changed, prefs.get(person))
    cards = [
        CardSection(s.heading, s.lines, collapsed=s.key != "alerts", key=s.key, why=s.why) for s in shown
    ]
    inbox = (facts.get("todos") or {}).get("inbox") or []
    if inbox:  # D5: automation to-dos wait here until you keep or drop them
        cards.append(CardSection("To confirm", confirm_lines(inbox), key="confirm", why=WHY["confirm"]))
    if folds:
        cards.append(CardSection("More", folds[:6], collapsed=True, key="more", why=WHY["more"]))

    # B30: closing line
    close = rules.closing(facts.get("closing") or {}, today, prefs.last_joke())
    closing_text = close[1] if close else ""
    if close and close[0] == "joke":
        prefs.record_joke(today)

    # B41: the monthly "drop what you never open?" question
    actions: list[Action] = []
    footer = closing_text
    if (drop := prefs.suggest_drop(now, prefs.get(person))) and drop in HEADINGS:
        actions.append(Action(f"Drop {HEADINGS[drop]}", "drop", {"section": drop, "person": person}))
        footer = (footer + "\n" if footer else "") + f"{HEADINGS[drop]} was never opened this month: drop it?"

    # B40: buttons derived from the content
    buttons: list[CardButton] = []
    if events or (facts.get("todos") or {}).get("today") or (facts.get("todos") or {}).get("overdue"):
        buttons.append(CardButton("Plan my day", SAY_PREFIX + "Plan my day"))
    if one and slot:
        a, b = rules.hm(slot[0]), rules.hm(slot[1])
        if one["kind"] != "event" and can_block:
            actions.append(Action("Block it", "block", {"title": one["text"], "from": a, "to": b}))
        if one["kind"] == "todo":
            buttons.append(CardButton("Move", SAY_PREFIX + f'Move my todo "{one["text"]}" to {a} today'))
        buttons.append(CardButton(f"Remind me at {a}", SAY_PREFIX + f"Remind me at {a} today: {one['text']}"))
    actions += todo_actions(facts.get("todos") or {})
    for g in ask_goals or []:  # B51: pick the week's goals (asked once)
        actions.append(Action(f"Goal: {g[:40]}", "goal", {"text": g}))
    if one and one["kind"] in ("task", "tomorrow"):
        actions.append(Action("Add to list", "add_todo", {"text": one["text"]}))

    if one:
        prefs.record_pick(one["key"], today)
    prefs.remember(contents_all, today)
    prefs.shown([s.key for s in shown])

    _, failed = _selfcheck(facts)
    accent: CardAccent = "attention" if failed or mail_needs_reply > 0 else "default"
    title = f"Good morning — {now:%A}, {now.day} {now:%b}"
    card = Card(
        title=title,
        subtitle="\n".join(leads),
        accent=accent,
        sections=cards,
        buttons=buttons,
        footer=footer,
    )
    context = bs.context_line(now, shape, leads[1] if one else "", bool(travel))
    return Brief(
        bs.chat_text(context, sections, switches),
        card,
        actions,
        one,
        slot,
        [s.key for s in shown],
        mail_needs_reply,
        meta,
        leave,
        closing_text,
        [x.as_dict(bs_why(x.key)) for x in sections],
        context,
        bs.spoken(context, sections),
        _text(title, leads, [c for c in cards if c.key != "more"], closing_text),
        switches,
    )
