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
        "Morning briefing for Discord, at most 15 lines, lead with what needs attention; "
        "omit empty sections. Show calendar, health, stocks and football lines verbatim "
        "(keep **TODAY** highlights). "
        "Show news as a short headline list (title, source, age). "
        "Use only the facts below."
    ),
    "evening": (
        "Evening wrap-up for Discord, at most 12 lines: what got done, what is next tomorrow "
        "(calendar = tomorrow's appointments), today's activity (health lines verbatim), plan usage. "
        "Omit empty sections. Use only the facts below."
    ),
    "weekly": (
        "Weekly review for Discord, at most 18 lines: what got done, what is still open or overdue, "
        "the long-term list, the week's usage and tasks, health and stocks lines verbatim. "
        "Omit empty sections. Use only the facts below."
    ),
}
TITLES = {"briefing": "Good morning", "evening": "Evening wrap-up", "weekly": "Weekly review"}


class OneShot(Protocol):
    async def oneshot(
        self, prompt: str, *, source: str, ref: str, model: str | None = None
    ) -> str | None: ...


def build_prompt(kind: str, facts: dict[str, Any], now: datetime) -> str:
    data = json.dumps(facts, ensure_ascii=False, separators=(",", ":"))
    return f"{INSTRUCTIONS[kind]}\nNow: {now:%A %d.%m.%Y %H:%M}\nFacts: {data}"


async def compose(
    kind: str, facts: dict[str, Any], now: datetime, agent: OneShot | None, model: str | None
) -> str:
    if agent is not None and facts:
        try:
            text = await agent.oneshot(
                build_prompt(kind, facts, now), source="routine", ref=kind, model=model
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
    section("Calendar", facts.get("calendar") or [])
    section("Health", facts.get("health") or [])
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
    section("Markets", facts.get("stocks") or [])
    section("Football", facts.get("football") or [])
    section("Headlines", [_headline(h) for h in facts.get("news") or []])
    m = facts.get("mail")
    if m:
        lines.append(
            f"**Mail**\n{m['summary']}" if m.get("summary") else f"Mail: {m.get('note', 'not ready')}"
        )
    return "\n".join(lines)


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


def _mail_lines(m: dict[str, Any] | None) -> list[str]:
    if not m:
        return []
    if m.get("summary"):
        return [x for x in str(m["summary"]).splitlines() if x.strip()]
    return [str(m.get("note", "not ready"))]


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
) -> Card:
    """Card for a routine message from the same facts as the text. Empty sections are omitted; the
    accent turns to "attention" for a failed self-check or mail that needs a reply.
    Optional facts: ``lead`` (first sentence of the model-written text) is the subtitle; else
    ``context`` (raw one-line remark), ``selfcheck`` (see `_selfcheck`)."""
    remark = lead or str(facts.get("context") or "")
    subtitle = [remark] if remark else []
    w = facts.get("weather")
    if w:
        subtitle.append(f"{w['sky']}, {w['min']}–{w['max']}°C · rain {w['rain_pct']}%")
    t = facts.get("todos") or {}
    k = facts.get("tasks") or {}
    raw = [
        ("Today" if kind == "briefing" else "Calendar", list(facts.get("calendar") or [])),
        ("Todos", _todo_lines(t)),
        ("Tasks", _task_lines(k)),
        ("Mail", _mail_lines(facts.get("mail"))),
        ("Markets & Football", list(facts.get("stocks") or []) + list(facts.get("football") or [])),
        ("Health", _pairs(list(facts.get("health") or []))),
        ("Usage", _usage_lines(facts)),
        ("Headlines", [_headline(h) for h in facts.get("news") or []]),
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
