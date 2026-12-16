"""Turns collected facts into the message: one small persona-phrased model call, else a template."""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime
from typing import Any, Protocol

from ..core.interfaces import SAY_PREFIX, Card, CardAccent, CardButton, CardSection

log = logging.getLogger(__name__)

INSTRUCTIONS = {
    "briefing": (
        "Morning briefing for Discord: short and warm, at most 12 lines, lead with what needs attention; "
        "omit empty sections. Show warnings, transit, commute, kitchen, calendar, health and football "
        "lines verbatim (keep **TODAY** highlights). "
        "Put the for_you lines (the user's interests, already ranked) under **For you**, each as one short "
        "line in your words, same facts, same order. Do not mention mail, markets or the job hunt in this "
        "part. Use only the facts below.\n"
        "Then add these delimited paragraphs, each only if its fact exists, as flowing prose (no lists):\n"
        "[MAIL]\n1-3 sentences on the important emails only (who, what, why it matters; say if one "
        'needs a reply), then the rest in one sentence, e.g. "Besides that just 12 newsletters/ads — '
        'safe to delete." (junk_count).\n'
        '[MARKETS]\nOne or two natural sentences, rounded and relative, e.g. "Your S&P 500 ETF edged up '
        "today and you're about 4 % in the green overall.\" No prices, share counts or tables.\n"
        "[JOBS]\nExactly ONE natural sentence from the jobs fact (new leads since yesterday, deadlines "
        "within 7 days, upcoming interviews, replies received); name at most three companies.\n[END]"
    ),
    "evening": (
        "Evening wrap-up for Discord, at most 12 lines: what got done, what is next tomorrow "
        "(calendar = tomorrow's appointments), today's activity (health lines verbatim), plan usage. "
        "Omit empty sections. Use only the facts below."
    ),
    "weekly": (
        "Weekly review for Discord, at most 18 lines: what got done, what is still open or overdue, "
        "the long-term list, the week's usage and tasks, health, training (workouts), stocks and job-hunt "
        "(jobs) lines verbatim. "
        "Omit empty sections. Use only the facts below."
    ),
}
CHIEF = {
    "briefing": (
        "You are the user's chief of staff. Open with **What matters today**: at most 3 numbered, "
        "prioritised items, each with a concrete action and a time where one exists (calendar conflicts, "
        "leave-by lines from transit/driving, the `commute` lines (car/train times plus the "
        "recommendation, keep them as given), todo deadlines and overdue items, open follow-ups, a message "
        "from another instance that needs an answer, mail that needs a reply). Skip filler; fewer than 3 "
        "is fine when little matters. Then the usual sections condensed (at most 16 lines in total, "
        "the 3 items included). Facts: `open_followups` = still-open follow-ups, `messages` = unread "
        "messages from other instances.\n"
    ),
    "evening": (
        "Open with **Tomorrow: what to prepare**: at most 3 short prioritised items with a concrete "
        "action (first appointment and when to leave, deadlines, open follow-ups from `open_followups`). "
        "Then the usual wrap-up condensed.\n"
    ),
}
TITLES = {"briefing": "Good morning", "evening": "Evening wrap-up", "weekly": "Weekly review"}


_NUMBERED = re.compile(r"^\s*(?:\d+[.)]|[-•*])\s+(.+)$")


def top_items(text: str, limit: int = 3, width: int = 110) -> list[str]:
    """The numbered items under "What matters today" of a composed briefing (markdown stripped), else []."""
    lines = text.splitlines()
    start = next((i for i, ln in enumerate(lines) if "what matters" in ln.lower()), None)
    if start is None:
        return []
    out: list[str] = []
    for ln in lines[start + 1 :]:
        m = _NUMBERED.match(ln)
        if m is None:
            if out and not ln.strip():
                break
            if out or ln.strip().startswith(("**", "#")):
                break
            continue
        item = re.sub(r"[*_`]+", "", m.group(1)).strip()
        out.append(item if len(item) <= width else item[: width - 1] + "…")
        if len(out) >= limit:
            break
    return out


class OneShot(Protocol):
    async def oneshot(
        self, prompt: str, *, source: str, ref: str, model: str | None = None, minimal: bool = False
    ) -> str | None: ...


def build_prompt(kind: str, facts: dict[str, Any], now: datetime, style: str = "classic") -> str:
    data = json.dumps(facts, ensure_ascii=False, separators=(",", ":"))
    lead = CHIEF.get(kind, "") if style == "chief" else ""
    return f"{lead}{INSTRUCTIONS[kind]}\nNow: {now:%A %d.%m.%Y %H:%M}\nFacts: {data}"


async def compose(
    kind: str,
    facts: dict[str, Any],
    now: datetime,
    agent: OneShot | None,
    model: str | None,
    style: str = "classic",
) -> str:
    if agent is not None and facts:
        try:
            text = await agent.oneshot(
                build_prompt(kind, facts, now, style), source="routine", ref=kind, model=model
            )
            if text:
                return text
        except Exception:
            log.exception("routine phrasing failed; using the template")
    return render_template(kind, facts, now)


# --- deterministic fallback ------------------------------------------------------------------


def _bullets(items: list[Any], limit: int = 8) -> list[str]:
    out = [f"• {i}" for i in items[:limit]]
    if len(items) > limit:
        out.append(f"• … +{len(items) - limit} more")
    return out


def _task_line(t: dict[str, Any]) -> str:
    return f"{t['agent']} ({t['id']}): {t['task']}"


def _headline(h: Any) -> str:
    if not isinstance(h, dict):
        return str(h)
    meta = ", ".join(x for x in (h.get("source"), h.get("age")) if x)
    return f"{h['title']} ({meta})" if meta else str(h["title"])


def render_template(kind: str, facts: dict[str, Any], now: datetime) -> str:
    lines = [f"**{TITLES[kind]}** — {now:%a %d.%m.}"]

    def section(title: str, items: list[Any]) -> None:
        if items:
            lines.append(f"**{title}**")
            lines.extend(_bullets(items))

    w = facts.get("weather")
    if w:
        city = f"{w['city']}: " if w.get("city") else ""
        lines.append(f"{city}{w['sky']}, {w['min']}–{w['max']}°C, rain {w['rain_pct']}%")
    lines.extend(x for x in (facts.get("warnings"), facts.get("transit")) if x)
    lines.extend(str(x) for x in facts.get("commute") or [])
    lines.extend(x for x in (facts.get("kitchen"),) if x)
    section("Calendar", facts.get("calendar") or [])
    section("Health", facts.get("health") or [])
    section("Training", facts.get("workouts") or [])
    t = facts.get("todos") or {}
    section("Overdue", t.get("overdue", []))
    section("Today", t.get("today", []))
    section("Done today", t.get("done_today", []))
    section("Tomorrow", t.get("tomorrow", []))
    section("Done this week", t.get("done_this_week", []))
    if "open" in t:
        lines.append(f"Open todos: {t['open']}")
    section("Long-term", t.get("long_term", []))
    k = facts.get("tasks") or {}
    section("Waiting for you", [_task_line(x) for x in k.get("waiting_for_you", [])])
    section("Tasks finished today", [f"{_task_line(x)} [{x['status']}]" for x in k.get("finished_today", [])])
    if "runs" in k:
        by = ", ".join(f"{a} {n}" for a, n in k.get("by_agent", {}).items())
        lines.append(f"Tasks this week: {k['runs']} ({k['failed']} failed){': ' + by if by else ''}")
    p = facts.get("plan")
    if p:
        parts = [
            f"{x['window']} {x['percent']}%"
            + (f" (resets in {x['resets_in_min']} min)" if "resets_in_min" in x else "")
            for x in p.get("windows", [])
        ]
        lines.append("Plan usage: " + ", ".join(parts) if parts else "Plan usage: no data")
        lines.extend(f"⚠️ {x}" for x in p.get("warnings", []))
    u = facts.get("usage")
    if u:
        lines.append(
            "Usage this week: " + ", ".join(f"{r['source']} {r['runs']}× ${r['cost_usd']:.2f}" for r in u)
        )
    st = facts.get("stocks")
    if isinstance(st, dict):
        if prose := markets_prose(st):
            lines.append(f"**Markets**\n{prose}")
    else:
        section("Markets", st or [])
    section("Football", facts.get("football") or [])
    section("Training", facts.get("training_next") or [])
    section("For you", facts.get("for_you") or [])
    section("Headlines", [_headline(h) for h in facts.get("news") or []])
    m = facts.get("mail")
    if m:
        note = f"Mail: {m.get('note', 'not ready')}"
        lines.append(f"**Mail**\n{mail_prose(m)}" if m.get("summary") else note)
    if j := _job_lines(facts.get("jobs")):
        lines.append("**Job hunt**")
        lines.extend(j)
    return "\n".join(lines)


# --- prose for mail and markets (model paragraphs, else these sentences) -------------------------

PROSE_KEYS = {"MAIL": "mail", "MARKETS": "markets", "JOBS": "jobs"}
PROSE_HEADINGS = {"mail": "Mail", "markets": "Markets", "jobs": "Job hunt"}
_MARKER = re.compile(r"^[ \t*_#]*\[(MAIL|MARKETS|JOBS|END)\][ \t*_]*$", re.M | re.I)


def split_prose(text: str) -> tuple[str, dict[str, str]]:
    """Model text -> (text without the ``[MAIL]``/``[MARKETS]`` paragraphs, {"mail"|"markets": prose}).
    Tolerant: no markers = whole text, empty paragraphs are dropped, list markers are flattened."""
    marks = list(_MARKER.finditer(text))
    if not marks:
        return text.strip(), {}
    body = [text[: marks[0].start()]]
    prose: dict[str, str] = {}
    for i, m in enumerate(marks):
        end = marks[i + 1].start() if i + 1 < len(marks) else len(text)
        chunk = text[m.end() : end]
        key = PROSE_KEYS.get(m.group(1).upper())
        if key is None:  # [END]: anything after it belongs to the body
            body.append(chunk)
            continue
        flat = " ".join(ln.strip().lstrip("-*•").strip() for ln in chunk.splitlines() if ln.strip())
        if flat:
            prose[key] = flat
    return "\n".join(b.strip() for b in body if b.strip()), prose


def join_prose(body: str, prose: dict[str, str]) -> str:
    """Plain-text message: body + the prose paragraphs under bold headings."""
    parts = [body] + [f"**{PROSE_HEADINGS[k]}**\n{v}" for k, v in prose.items()]
    return "\n".join(p for p in parts if p)


def _mail_sentence(i: dict[str, Any]) -> str:
    who = i.get("from") or "Someone"
    about = f" about “{i['subject']}”" if i.get("subject") else ""
    why = str(i.get("why") or "").strip().rstrip(".")
    return f"{who} wrote{about}{f' — {why}' if why else ''}."


def junk_sentence(n: int, alone: bool = False) -> str:
    if alone:
        return f"Nothing important overnight — just {n} newsletters/ads, safe to delete."
    return f"Besides that just {n} newsletters/ads — safe to delete."


def mail_prose(m: dict[str, Any]) -> str:
    """Important mails as sentences + one junk sentence; old summaries (no structure) as one paragraph."""
    if not any(k in m for k in ("important", "needs_reply", "junk_count")):
        flat = [ln.strip().lstrip("-*•").strip() for ln in str(m.get("summary", "")).splitlines()]
        return " ".join(x for x in flat if x) or str(m.get("note", "not ready"))
    items = list(m.get("important") or [])
    seen = {(i.get("from"), i.get("subject")) for i in items}
    items += [i for i in m.get("needs_reply") or [] if (i.get("from"), i.get("subject")) not in seen]
    sentences = [_mail_sentence(i) for i in items[:4]]
    junk = int(m.get("junk_count") or 0)
    if junk:
        sentences.append(junk_sentence(junk, alone=not sentences))
    return " ".join(sentences) or "Nothing important came in overnight."


def _about(p: float) -> str:
    return f"about {max(1, round(abs(p)))} %"


def _move(p: float | None) -> str:
    if p is None:
        return "had no fresh quote"
    a = abs(p)
    if a < 0.2:
        return "barely moved"
    if a < 1:
        return "edged up" if p > 0 else "slipped a little"
    if a < 2.5:
        return f"{'gained' if p > 0 else 'lost'} {_about(p)}"
    return f"{'jumped' if p > 0 else 'dropped'} {_about(p)}"


def _overall(p: float) -> str:
    if abs(p) < 0.5:
        return "about break-even overall"
    return f"{_about(p)} in the {'green' if p > 0 else 'red'} overall"


def _and(parts: list[str]) -> str:
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]


def markets_prose(s: dict[str, Any]) -> str:
    """One or two sentences from the rounded market facts (no prices or quantities)."""
    held = [p for p in s.get("positions", []) if p.get("held")]
    watch = [p for p in s.get("positions", []) if not p.get("held")][:3]
    out: list[str] = []
    total = s.get("total")
    if held and total:
        who = f"Your {held[0]['name']}" if len(held) == 1 else "Your portfolio"
        overall = total.get("pl_pct")
        tail = f" and you're {_overall(overall)}" if overall is not None else ""
        out.append(f"{who} {_move(total.get('day_pct'))} today{tail}.")
    elif held:
        out.append("Your " + _and([f"{p['name']} {_move(p.get('day_pct'))}" for p in held[:3]]) + " today.")
    if watch:
        lead = "On your watchlist, " if out else ""
        text = _and([f"{p['name']} {_move(p.get('day_pct'))}" for p in watch])
        out.append(f"{lead}{text}{'' if out else ' today'}.")
    return " ".join(out)


# --- card (rich layout for channels that render it; the text above stays the fallback) -------------

SECTION_LIMIT = 8
PLAN_MY_DAY = "Plan my day"


def _cap(items: list[str], limit: int = SECTION_LIMIT) -> list[str]:
    return items[:limit] + ([f"… +{len(items) - limit} more"] if len(items) > limit else [])


def _pairs(lines: list[str]) -> list[str]:
    """Compact two-column text: two lines per row."""
    return [" · ".join(lines[i : i + 2]) for i in range(0, len(lines), 2)]


def _todo_lines(t: dict[str, Any]) -> list[str]:
    out = [f"⚠️ {x}" for x in t.get("overdue", [])]
    out += [f"• {x}" for x in t.get("today", [])]
    if slipped := t.get("slipped"):
        names = ", ".join(x["text"] for x in slipped[:2]) + (" …" if len(slipped) > 2 else "")
        out.append(f"⏸ {len(slipped)} slipped (3+ days late): {names}. Move them?")
    out += [f"✓ {x}" for x in t.get("done_today", [])]
    out += [f"→ tomorrow: {x}" for x in t.get("tomorrow", [])]
    out += [f"✓ {x}" for x in t.get("done_this_week", [])]
    if "open" in t:
        out.append(f"{t['open']} open")
    out += [f"◦ long-term: {x}" for x in t.get("long_term", [])]
    return out


def _task_lines(k: dict[str, Any]) -> list[str]:
    out = [f"⏳ waiting for you: {_task_line(x)}" for x in k.get("waiting_for_you", [])]
    out += [f"{_task_line(x)} [{x['status']}]" for x in k.get("finished_today", [])]
    if "runs" in k:
        by = ", ".join(f"{a} {n}" for a, n in k.get("by_agent", {}).items())
        out.append(f"{k['runs']} runs ({k['failed']} failed){': ' + by if by else ''}")
    return out


def _usage_lines(facts: dict[str, Any]) -> list[str]:
    out: list[str] = []
    if p := facts.get("plan"):
        parts = [f"{x['window']} {x['percent']}%" for x in p.get("windows", [])]
        if parts:
            out.append("Plan: " + ", ".join(parts))
        out += [f"⚠️ {x}" for x in p.get("warnings", [])]
    if u := facts.get("usage"):
        out.append(", ".join(f"{r['source']} {r['runs']}× ${r['cost_usd']:.2f}" for r in u))
    return out


def _mail_lines(m: dict[str, Any] | None, prose: str = "") -> list[str]:
    if not m:
        return []
    if m.get("summary"):
        return [prose or mail_prose(m)]
    return [str(m.get("note", "not ready"))]


def _market_lines(st: Any, prose: str = "") -> list[str]:
    if isinstance(st, dict):
        text = prose or markets_prose(st)
        return [text] if text else []
    return list(st or [])


def jobs_sentence(line: str) -> str:
    """Fallback sentence from the ``job hunt: …`` fact line (the model normally writes it)."""
    text = line.split(":", 1)[1].strip() if line.lower().startswith("job hunt:") else line.strip()
    return (text[:1].upper() + text[1:]).rstrip(".") + "." if text else ""


def _job_lines(j: Any, prose: str = "") -> list[str]:
    """Briefing: the model's sentence or the fact line as a sentence; weekly: the lines as they are."""
    if isinstance(j, list):
        return [str(x) for x in j]
    if not j:
        return []
    if str(j).startswith("💼"):  # the finished line (stored report + deadlines), not a fact for the model
        return [str(j)]
    return [prose or jobs_sentence(str(j))]


def _selfcheck(facts: dict[str, Any]) -> tuple[str, bool]:
    """Footer text + whether it failed. Optional fact: ``selfcheck = {"ok": n, "total": m}``."""
    sc = facts.get("selfcheck")
    if not isinstance(sc, dict) or "total" not in sc:
        return "", False
    ok, total = int(sc.get("ok", 0)), int(sc["total"])
    return f"Self-check {ok}/{total} {'OK' if ok >= total else 'FAILED'}", ok < total


def lead_sentence(text: str, kind: str) -> str:
    """First sentence of the model-written text (title/heading lines skipped), for the card subtitle."""
    for raw in text.splitlines():
        line = raw.strip().lstrip("#").strip()
        plain = line.strip("*_ ")
        if not plain or plain.startswith(TITLES[kind]) or (line.startswith("**") and line.endswith("**")):
            continue
        m = re.match(r"(.+?[.!?])(\s|$)", line)
        return (m.group(1) if m else line)[:200]
    return ""


def build_card(
    kind: str,
    facts: dict[str, Any],
    now: datetime,
    needs_reply: int = 0,
    buttons: list[CardButton] | None = None,
    lead: str = "",
    prose: dict[str, str] | None = None,
) -> Card:
    """Card for a routine message from the same facts as the text. Empty sections are omitted; the
    accent turns to "attention" for a failed self-check or mail that needs a reply.
    Optional facts: ``lead`` (first sentence of the model-written text) is the subtitle; else
    ``context`` (raw one-line remark), ``selfcheck`` (see `_selfcheck`). ``prose`` = the model's
    mail/markets paragraphs (`split_prose`); missing ones fall back to `mail_prose`/`markets_prose`."""
    prose = prose or {}
    remark = lead or str(facts.get("context") or "")
    subtitle = [remark] if remark else []
    w = facts.get("weather")
    if w:
        subtitle.append(f"{w['sky']}, {w['min']}–{w['max']}°C · rain {w['rain_pct']}%")
    t = facts.get("todos") or {}
    k = facts.get("tasks") or {}
    raw = [
        (
            "Today" if kind == "briefing" else "Calendar",
            [str(x) for x in (facts.get("warnings"), facts.get("transit")) if x]
            + [str(x) for x in facts.get("commute") or []]
            + [str(x) for x in (facts.get("kitchen"),) if x]
            + list(facts.get("calendar") or []),
        ),
        ("Todos", _todo_lines(t)),
        ("Tasks", _task_lines(k)),
        ("Mail", _mail_lines(facts.get("mail"), prose.get("mail", ""))),
        ("Job hunt", _job_lines(facts.get("jobs"), prose.get("jobs", ""))),
        (
            "Markets & Football",
            _market_lines(facts.get("stocks"), prose.get("markets", "")) + list(facts.get("football") or []),
        ),
        ("Health", _pairs(list(facts.get("health") or []))),
        ("Usage", _usage_lines(facts)),
    ]
    sections = [CardSection(h, _cap(lines)) for h, lines in raw if lines]
    check, failed = _selfcheck(facts)
    footer = " · ".join(x for x in (check, f"weather {w['city']}" if w and w.get("city") else "") if x)
    accent: CardAccent = "attention" if failed or needs_reply > 0 else "default"
    return Card(
        title=f"{TITLES[kind]} — {now:%A}, {now.day} {now:%b}",
        subtitle="\n".join(subtitle),
        accent=accent,
        sections=sections,
        buttons=list(buttons or []) + nav_buttons(kind, facts),
        footer=footer,
    )


def nav_buttons(kind: str, facts: dict[str, Any]) -> list[CardButton]:
    """Briefing shortcuts; each feeds a message to the chat as if the user typed it."""
    if kind != "briefing":
        return []
    out = [CardButton(PLAN_MY_DAY, SAY_PREFIX + PLAN_MY_DAY)]
    if facts.get("calendar"):
        out.append(CardButton("Full calendar", SAY_PREFIX + "/calendar today"))
    if facts.get("stocks"):
        out.append(CardButton("Portfolio", SAY_PREFIX + "/portfolio"))
    return out
