"""Job-search extras computed from a jobhunt agent's stored REPORT and its read-only exports: instant ping
for a great fit, the briefing line and the weekly digest. No model calls, nothing written."""

from __future__ import annotations

import logging
from collections import Counter
from collections.abc import Awaitable, Callable
from datetime import date, datetime, timedelta
from typing import Any
from urllib.parse import urlparse

from ..board.store import KvStore
from ..config import JobWatchConfig
from ..core.quiet import QuietHours
from ..delegation.report import Report
from ..delegation.reports import report_of
from ..delegation.store import Job, JobStore
from . import pipeline
from .pipeline import Pipeline, bucket, parse_date

log = logging.getLogger(__name__)
FRESH_HOURS = 30


def fit_of(item: dict[str, str]) -> float | None:
    try:
        return float(str(item.get("fit") or item.get("fit_score") or "").strip().replace(",", "."))
    except ValueError:
        return None


def best_fit(items: list[dict[str, str]]) -> float | None:
    fits = [f for i in items if (f := fit_of(i)) is not None]
    return max(fits) if fits else None


def great_item(report: Report, cfg: JobWatchConfig) -> dict[str, str] | None:
    """Best item with fit >= ping_fit in an allowed tier (items without a tier key do not qualify)."""
    tiers = {t.upper() for t in cfg.ping_tiers}
    ok = [
        i
        for i in report.items
        if (f := fit_of(i)) is not None and f >= cfg.ping_fit and i.get("tier", "").strip().upper() in tiers
    ]
    return max(ok, key=lambda i: fit_of(i) or 0, default=None)


def _num(x: float) -> str:
    return f"{x:g}"


class JobPing:
    """Finish hook: one push per day "⚡ Great fit: …" for a fresh result; never in quiet hours (the
    result is then held and released as the card, see ChatBridge.release_held)."""

    def __init__(
        self,
        cfg: JobWatchConfig,
        kv: KvStore,
        push: Callable[[str, str, str, str], Awaitable[None]],
        quiet: QuietHours | None,
        now_fn: Callable[[], datetime] = datetime.now,
        released: set[str] | None = None,
    ) -> None:
        self.cfg, self.kv, self.push, self.quiet, self.now = cfg, kv, push, quiet, now_fn
        self.released = released if released is not None else set()

    async def __call__(self, job: Job) -> None:
        if not self.cfg.ping or job.agent != self.cfg.agent or job.status != "done":
            return
        now = self.now()
        if job.id in self.released or (self.quiet is not None and self.quiet.active(now)):
            return
        item = great_item(report_of(job), self.cfg)
        key = f"jobping:{now.date().isoformat()}"
        if item is None or self.kv.get(key):
            return
        self.kv.set(key, job.id)
        name = " — ".join(x for x in (item.get("company", ""), item.get("role", "")) if x) or "new lead"
        fit = fit_of(item)
        await self.push("job_ping", f"⚡ Great fit: {name}", f"fit {_num(fit or 0)}", item.get("url", ""))


def latest_report(store: JobStore, agent: str, now: datetime, tz: Any = None) -> Report | None:
    """Report of the agent's latest finished job if it is fresh (naive local `now`)."""
    for job in store.list(limit=60):
        if job.agent != agent or job.status != "done":
            continue
        when = datetime.fromisoformat(job.updated_at)
        if when.tzinfo is not None:
            when = when.astimezone(tz).replace(tzinfo=None)
        if now - when > timedelta(hours=FRESH_HOURS):
            return None
        return report_of(job)
    return None


def _when(d: date, today: date) -> str:
    return "today" if d == today else "tomorrow" if d == today + timedelta(days=1) else f"{d:%a}"


def briefing_line(report: Report | None, p: Pipeline | None, today: date, days: int = 7) -> str | None:
    """``💼 3 new leads (best 8.2) · deadline Fri for <role>`` (None = no fresh report and no deadline)."""
    parts: list[str] = []
    if report is not None:
        n = len(report.items)
        if n:
            best = best_fit(report.items)
            parts.append(f"{n} new lead{'s' if n != 1 else ''}" + (f" (best {_num(best)})" if best else ""))
        else:
            parts.append("no new leads")
    if p is not None:
        f = pipeline.briefing_facts(p, today)
        soon = [r for r in f["deadlines"] if r["_days"] <= days]
        if soon:
            r = soon[0]
            parts.append(
                f"deadline {_when(r['_date'], today)} for {r.get('role') or r.get('company') or '?'}"
            )
        if f["interviews"]:
            parts.append("interviews: " + ", ".join(r.get("company") or "?" for r in f["interviews"][:3]))
        if f["replies"]:
            parts.append("replies: " + ", ".join(pipeline._reply(r) for r in f["replies"][:3]))
    if not parts:
        return None
    return "💼 " + " · ".join(parts)


def _source(url: str) -> str:
    host = urlparse(url).netloc.lower()
    return host.removeprefix("www.")


def _status(r: dict[str, str]) -> str:
    return r.get("status", "").strip().lower()


def digest_lines(p: Pipeline, today: date) -> list[str]:
    """Weekly digest lines from leads/tracker rows: new fitting leads (7 days), interested, deadlines next
    week, best source, open "later" leads. Column names as in leads.csv (``checked_date``, ``viable``,
    ``fit_score``, ``url``, ``status``, ``deadline``)."""
    week = today - timedelta(days=7)
    new = [
        r
        for r in p.leads
        if (d := parse_date(r.get("checked_date") or r.get("date"))) is not None
        and d > week
        and (r.get("viable", "yes").strip().lower() == "yes")
    ]
    out: list[str] = []
    if new:
        best = best_fit([{"fit": r.get("fit_score", "")} for r in new])
        out.append(f"New fitting leads: {len(new)}" + (f" (best {_num(best)})" if best else ""))
    interested = [r for r in p.leads if "interest" in _status(r)]
    if interested:
        out.append(f"Interested: {len(interested)}")
    ahead = today + timedelta(days=7)
    due = sorted(
        (d, r)
        for r in p.leads + p.apps
        if bucket(r.get("status", "")) in ("new", "drafting")
        and "not" not in _status(r)
        and (d := parse_date(r.get("deadline"))) is not None
        and today <= d <= ahead
    )
    if due:
        names = ", ".join(f"{r.get('company') or r.get('role') or '?'} ({d:%a})" for d, r in due[:4])
        out.append(f"Deadlines next week: {names}")
    sources = Counter(s for r in new if (s := _source(r.get("url", ""))))
    if sources:
        src, n = sources.most_common(1)[0]
        out.append(f"Best source: {src} ({n})")
    later = [r for r in p.leads if _status(r) == "later"]
    if later:
        names = ", ".join(r.get("company") or r.get("role") or "?" for r in later[:4])
        out.append(f"Open 'Later': {len(later)} ({names})")
    return out
