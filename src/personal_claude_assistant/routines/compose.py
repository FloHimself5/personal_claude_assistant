"""Turns collected facts into the message: one small persona-phrased model call, else a template."""

from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Any, Protocol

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
