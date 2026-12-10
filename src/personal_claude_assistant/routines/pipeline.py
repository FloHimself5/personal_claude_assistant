"""Pipeline facts from agent exports (e.g. job applications + leads): status buckets, briefing line,
weekly stats and the dashboard view. Pure functions over export rows; no model calls.

Rows come from ``routines.exports_facts`` refs (``agent.export``). An export whose name contains
``lead`` holds leads, every other one holds tracked entries (applications). Recognised columns (all
optional): ``company``, ``role``, ``status``, ``date`` / ``checked_date`` (created), ``deadline``,
``sent`` (date sent), ``updated`` (date of the last status change). Missing dates fall back to the
first ``YYYY-MM-DD`` in the status text (e.g. ``sent 2026-12-08``)."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from ..delegation.exports import ExportError, read_export
from ..delegation.registry import AgentSpec

log = logging.getLogger(__name__)

BUCKETS = ("new", "drafting", "sent", "interview", "offer", "rejected")
"""Shown in this order; ``closed`` (withdrawn, dropped, discarded) is counted but not shown."""
_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("closed", ("withdraw", "dropped", "discard", "by_user", "by user", "not interested", "skipped")),
    ("offer", ("offer", "angebot", "zusage")),
    ("rejected", ("reject", "absage", "declin")),
    ("interview", ("interview", "gespräch", "gespraech", "invite", "einladung")),
    ("sent", ("sent", "applied", "confirmation", "beworben", "no reply", "versendet")),
    ("drafting", ("draft", "created", "started", "progress", "shortlist", "entwurf")),
    ("new", ("new", "lead", "neu")),
)
REPLIED = ("interview", "offer", "rejected")
_DATE = re.compile(r"(\d{4})-(\d{2})-(\d{2})")
FOLLOW_UP_DAYS = 14
DEADLINE_DAYS = 7
MAX_NAMES = 4


def bucket(status: str) -> str:
    """Bucket of a free-text status; empty = ``new``, unknown text = ``drafting``."""
    s = " ".join(status.lower().split())
    if not s:
        return "new"
    for name, keys in _RULES:
        if any(k in s for k in keys):
            return name
    return "drafting"


def parse_date(text: str | None) -> date | None:
    """First ``YYYY-MM-DD`` in the text (``2027-01-02 (valid through)`` works), else None."""
    m = _DATE.search(text or "")
    if not m:
        return None
    try:
        return date(int(m[1]), int(m[2]), int(m[3]))
    except ValueError:
        return None


def _name(r: dict[str, str]) -> str:
    return " — ".join(x for x in (r.get("company", ""), r.get("role", "")) if x) or "?"


def _company(r: dict[str, str]) -> str:
    return r.get("company") or r.get("role") or "?"


def sent_on(r: dict[str, str]) -> date | None:
    if d := parse_date(r.get("sent")):
        return d
    return parse_date(r.get("status")) if bucket(r.get("status", "")) == "sent" else None


def updated_on(r: dict[str, str]) -> date | None:
    for key in ("updated", "status", "sent", "date", "checked_date"):
        if d := parse_date(r.get(key)):
            return d
    return None


@dataclass
class Pipeline:
    apps: list[dict[str, str]] = field(default_factory=list)
    leads: list[dict[str, str]] = field(default_factory=list)

    @property
    def empty(self) -> bool:
        return not self.apps and not self.leads


def load(registry: dict[str, AgentSpec], refs: list[str]) -> Pipeline | None:
    """Rows of the configured exports; None when none is configured or readable."""
    out = Pipeline()
    found = False
    for ref in refs:
        agent, _, name = ref.strip().partition(".")
        spec = registry.get(agent)
        if spec is None:
            log.warning("pipeline export %s: unknown agent", ref)
            continue
        try:
            rows = read_export(spec, name)
        except (ExportError, OSError) as e:
            log.warning("pipeline export %s unreadable: %s", ref, e)
            continue
        found = True
        (out.leads if "lead" in name.lower() else out.apps).extend(rows)
    return out if found else None


def _names(rows: list[dict[str, str]], fmt: Any = _name) -> str:
    names = [fmt(r) for r in rows[:MAX_NAMES]]
    more = len(rows) - len(names)
    return ", ".join(names) + (f" +{more} more" if more > 0 else "")


def briefing_facts(p: Pipeline, today: date) -> dict[str, list[dict[str, Any]]]:
    """New leads since yesterday, deadlines within 7 days (not yet sent), interviews, recent replies."""
    yesterday = today - timedelta(days=1)
    new_leads = [
        r
        for r in p.leads
        if bucket(r.get("status", "")) == "new"
        and (d := parse_date(r.get("checked_date") or r.get("date")))
        and d >= yesterday
    ]
    deadlines: list[dict[str, Any]] = []
    for r in p.apps + p.leads:
        if bucket(r.get("status", "")) not in ("new", "drafting"):
            continue
        d = parse_date(r.get("deadline"))
        if d is not None and today <= d <= today + timedelta(days=DEADLINE_DAYS):
            deadlines.append({**r, "_days": (d - today).days, "_date": d})
    deadlines.sort(key=lambda r: r["_date"])
    interviews = [r for r in p.apps if bucket(r.get("status", "")) == "interview"]
    replies = [
        r
        for r in p.apps
        if bucket(r.get("status", "")) in REPLIED and (d := updated_on(r)) is not None and d >= yesterday
    ]
    return {"new_leads": new_leads, "deadlines": deadlines, "interviews": interviews, "replies": replies}


def _due(r: dict[str, Any]) -> str:
    days = r["_days"]
    when = "today" if days == 0 else "tomorrow" if days == 1 else f"in {days} days"
    return f"{_name(r)} {when}"


def _reply(r: dict[str, str]) -> str:
    return f"{_company(r)} ({bucket(r.get('status', ''))})"


def briefing_line(p: Pipeline, today: date) -> str | None:
    """One compact line for the briefing prompt, e.g. ``job hunt: 2 new leads (…); deadlines ≤7 days: …``.
    None when nothing is worth a sentence."""
    f = briefing_facts(p, today)
    parts: list[str] = []
    if f["new_leads"]:
        parts.append(f"{len(f['new_leads'])} new lead(s) since yesterday ({_names(f['new_leads'])})")
    if f["deadlines"]:
        parts.append(f"deadlines ≤{DEADLINE_DAYS} days: {_names(f['deadlines'], _due)}")
    if f["interviews"]:
        parts.append(f"interviews upcoming: {_names(f['interviews'], _company)}")
    if f["replies"]:
        parts.append(f"replies received: {_names(f['replies'], _reply)}")
    return "job hunt: " + "; ".join(parts) if parts else None


def weekly_stats(p: Pipeline, today: date) -> dict[str, Any]:
    """Sent this week, replies this week, interviews, average response days, open follow-ups."""
    week_ago = today - timedelta(days=7)
    sent_week = [r for r in p.apps if (d := sent_on(r)) is not None and d > week_ago]
    replied = [r for r in p.apps if bucket(r.get("status", "")) in REPLIED]
    replies_week = [r for r in replied if (d := updated_on(r)) is not None and d > week_ago]
    gaps = [
        (u - s).days
        for r in replied
        if (s := parse_date(r.get("sent"))) is not None and (u := updated_on(r)) is not None and u >= s
    ]
    follow = []
    for r in p.apps:
        s = sent_on(r)
        if bucket(r.get("status", "")) == "sent" and s is not None and (today - s).days > FOLLOW_UP_DAYS:
            follow.append({"name": _name(r), "days": (today - s).days})
    return {
        "sent_this_week": [_name(r) for r in sent_week],
        "replies": [_reply(r) for r in replies_week],
        "interviews": [_company(r) for r in p.apps if bucket(r.get("status", "")) == "interview"],
        "avg_response_days": round(sum(gaps) / len(gaps), 1) if gaps else None,
        "follow_ups": sorted(follow, key=lambda x: -x["days"]),
    }


def weekly_lines(s: dict[str, Any]) -> list[str]:
    """Final text lines for the weekly review (empty when the week had nothing)."""
    out: list[str] = []
    if s["sent_this_week"]:
        names = ", ".join(s["sent_this_week"][:MAX_NAMES])
        out.append(f"Sent this week: {len(s['sent_this_week'])} ({names})")
    if s["replies"]:
        out.append(f"Replies: {', '.join(s['replies'])}")
    if s["interviews"]:
        out.append(f"Interviews: {', '.join(s['interviews'])}")
    if s["avg_response_days"] is not None:
        out.append(f"Avg response time: {s['avg_response_days']:g} days")
    if s["follow_ups"]:
        names = ", ".join(f"{x['name']} ({x['days']} d)" for x in s["follow_ups"][:MAX_NAMES])
        out.append(f"Follow up (>{FOLLOW_UP_DAYS} days, no reply): {names}")
    return out


def counts(p: Pipeline) -> dict[str, int]:
    out = dict.fromkeys(BUCKETS, 0)
    for r in p.apps + p.leads:
        b = bucket(r.get("status", ""))
        if b in out:
            out[b] += 1
    return out


def recent_changes(p: Pipeline, n: int = 5) -> list[dict[str, str]]:
    """The n most recently updated applications (newest first)."""
    dated = [(d, r) for r in p.apps if (d := updated_on(r)) is not None]
    dated.sort(key=lambda x: x[0], reverse=True)
    return [
        {"date": f"{d:%d.%m.}", "name": _name(r), "status": st, "bucket": bucket(st)}
        for d, r in dated[:n]
        if (st := r.get("status", "")) is not None
    ]
