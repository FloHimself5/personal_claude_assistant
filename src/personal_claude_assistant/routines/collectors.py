"""Fact collectors for routine messages. No model calls; failures yield None (section omitted).

Add a collector with ``@collector("name")`` (e.g. a calendar) and list its name in KINDS."""

from __future__ import annotations

import asyncio
import difflib
import json
import logging
import re
import time
from collections import Counter
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta, tzinfo
from pathlib import Path
from typing import Any

import httpx

from ..board.store import KvStore
from ..config import RoutinesConfig, WebConfig
from ..delegation.store import JobStore
from ..todos.format import group_todos
from ..todos.store import TodoStore
from ..usage.events import UsageStore
from ..usage.plan import RateLimitStore, combine, read_plan_file

log = logging.getLogger(__name__)

GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
COORD_DECIMALS = 2
"""Position sent for the forecast, rounded to ~1 km (the grid is coarser); the exact spot stays local."""

DAILY = ("temperature_2m_max", "temperature_2m_min", "precipitation_probability_max", "weather_code")
WEATHER_CODES = {
    0: "clear",
    1: "mostly clear",
    2: "partly cloudy",
    3: "overcast",
    45: "fog",
    48: "fog",
    51: "drizzle",
    53: "drizzle",
    55: "drizzle",
    56: "freezing drizzle",
    57: "freezing drizzle",
    61: "light rain",
    63: "rain",
    65: "heavy rain",
    66: "freezing rain",
    67: "freezing rain",
    71: "light snow",
    73: "snow",
    75: "heavy snow",
    77: "snow grains",
    80: "showers",
    81: "showers",
    82: "heavy showers",
    85: "snow showers",
    86: "snow showers",
    95: "thunderstorm",
    96: "thunderstorm with hail",
    99: "thunderstorm with hail",
}

# Which collectors feed which routine kind (order = order in the facts).
KINDS: dict[str, list[str]] = {
    "briefing": [
        "calendar",
        "weather",
        "warnings",
        "transit",
        "commute",
        "kitchen",
        "health",
        "todos",
        "plan",
        "tasks",
        "stocks",
        "football",
        "news",
        "mail",
        "jobs",
        "context",
        "selfcheck",
        "open_followups",
        "messages",
    ],
    "evening": ["calendar", "health", "todos", "tasks", "plan", "open_followups"],
    "weekly": ["todos", "tasks", "health", "usage", "stocks", "jobs"],
}


@dataclass
class CollectCtx:
    now: datetime
    """Naive local wall-clock time."""
    todos: TodoStore
    jobs: JobStore | None
    usage: UsageStore | None
    rate_limits: RateLimitStore | None
    plan_file: Path | None
    web: WebConfig
    cfg: RoutinesConfig
    kv: KvStore
    tz: tzinfo | None = None
    transport: httpx.AsyncBaseTransport | None = None
    mail: Callable[[], Awaitable[dict[str, Any] | None]] | None = None
    portfolio: Any | None = None
    """portfolio.service.PortfolioService; None = watch-only quotes for cfg.stocks."""
    calendar: Any | None = None
    """calendar_g.client.GoogleCalendarClient; None = no calendar section."""
    health: Any | None = None
    """health.store.HealthService; None = no health section."""
    context: Any | None = None
    """context.service.ContextService; None = no day-context remark."""
    registry: dict[str, Any] | None = None
    """Agent registry (name -> AgentSpec) for export-based facts; None = no job-hunt section."""
    workspace: Path | None = None
    """Agent workspace (memory/open.md for the chief-of-staff briefing); None = no follow-ups."""
    extra: dict[str, Any] = field(default_factory=dict)

    def local(self, iso: str | None) -> datetime | None:
        """UTC ISO timestamp -> naive local time."""
        if not iso:
            return None
        return datetime.fromisoformat(iso).astimezone(self.tz).replace(tzinfo=None)

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(timeout=8, transport=self.transport)


Collector = Callable[[CollectCtx, str], Awaitable[Any]]
REGISTRY: dict[str, Collector] = {}


def collector(name: str) -> Callable[[Collector], Collector]:
    def deco(fn: Collector) -> Collector:
        REGISTRY[name] = fn
        return fn

    return deco


async def collect(kind: str, ctx: CollectCtx) -> dict[str, Any]:
    names = KINDS[kind]

    async def one(name: str) -> Any:
        fn = REGISTRY.get(name)
        if fn is None:
            return None
        try:
            return await fn(ctx, kind)
        except Exception:
            log.exception("routine collector %s failed", name)
            return None

    results = await asyncio.gather(*(one(n) for n in names))
    return {n: r for n, r in zip(names, results, strict=True) if r}


# --- calendar ----------------------------------------------------------------------------------


@collector("calendar")
async def calendar(ctx: CollectCtx, kind: str) -> Any:
    """Agenda lines (final text): today's in the briefing, tomorrow's (prefixed) in the wrap-up."""
    from ..calendar_g.format import day_lines

    client = ctx.calendar
    if client is None or not getattr(client.tokens, "available", lambda: True)():
        return None
    day = ctx.now.date() + timedelta(days=1 if kind == "evening" else 0)
    try:
        lines = day_lines(await client.day(day), day)
    except Exception as e:  # auth, network: skip the section
        log.warning("calendar unavailable: %s", e)
        return None
    if kind == "evening":
        return [f"tomorrow {x}" for x in lines] or None
    return lines or ["no appointments today"]


# --- health (Zepp) ------------------------------------------------------------------------------


@collector("health")
async def health(ctx: CollectCtx, kind: str) -> Any:
    """Lines (final text): last night's sleep + RHR / today's activity / 7-day averages vs last week."""
    from ..health import format as hf

    svc = ctx.health
    if svc is None:
        return None
    today = ctx.now.date()
    try:
        days = await svc.days(14 if kind == "weekly" else 2)
    except Exception as e:  # auth, network, API change: skip the section
        log.warning("health unavailable: %s", type(e).__name__)
        return None
    if kind == "briefing":
        lines = hf.briefing_lines(days, today, ctx.tz)
    elif kind == "evening":
        lines = hf.evening_lines(days, today)
    else:
        lines = hf.weekly_lines(days, today)
    return lines or None


# --- weather -----------------------------------------------------------------------------------


async def _locate(ctx: CollectCtx) -> tuple[float, float, str] | None:
    w = ctx.cfg.weather
    if w.lat is not None and w.lon is not None:
        return w.lat, w.lon, w.city or ""
    if not w.city:
        return None
    key = f"geo:{w.city.lower()}"
    cached = ctx.kv.get(key)
    if cached:
        lat, lon = cached.split(",")
        return float(lat), float(lon), w.city
    async with ctx.client() as c:
        r = await c.get(GEOCODE_URL, params={"name": w.city, "count": 1, "language": "en"})
        r.raise_for_status()
    rows = r.json().get("results") or []
    if not rows:
        return None
    lat, lon = float(rows[0]["latitude"]), float(rows[0]["longitude"])
    ctx.kv.set(key, f"{lat},{lon}")
    return lat, lon, w.city


@collector("weather")
async def weather(ctx: CollectCtx, kind: str) -> Any:
    try:
        loc = await _locate(ctx)
        if loc is None:
            return None
        lat, lon, city = loc
        async with ctx.client() as c:
            r = await c.get(
                FORECAST_URL,
                params={
                    "latitude": round(lat, COORD_DECIMALS),
                    "longitude": round(lon, COORD_DECIMALS),
                    "daily": ",".join(DAILY),
                    "timezone": "auto",
                    "forecast_days": 1,
                },
            )
            r.raise_for_status()
        d = r.json()["daily"]
        code = d["weather_code"][0]
        return {
            "city": city,
            "min": round(d["temperature_2m_min"][0]),
            "max": round(d["temperature_2m_max"][0]),
            "rain_pct": d["precipitation_probability_max"][0],
            "sky": WEATHER_CODES.get(int(code), "mixed") if code is not None else "mixed",
        }
    except Exception as e:  # network, bad payload: skip the section
        log.warning("weather unavailable: %s", type(e).__name__)
        return None


# --- weather warnings + transit leave-by (services in ctx.extra, set up in main) ----------------


@collector("warnings")
async def warnings(ctx: CollectCtx, kind: str) -> Any:
    """One final-text line with active DWD warnings (warnings.service.WarningsService)."""
    svc = ctx.extra.get("warnings")
    return await svc.briefing() if svc is not None else None


@collector("transit")
async def transit(ctx: CollectCtx, kind: str) -> Any:
    """One final-text leave-by line for today's first located appointment (transit.service)."""
    svc = ctx.extra.get("transit")
    return await svc.briefing() if svc is not None else None


@collector("commute")
async def commute(ctx: CollectCtx, kind: str) -> Any:
    """Commute lines (final text, list) on the configured days (commute.service)."""
    svc = ctx.extra.get("commute")
    return await svc.briefing(ctx.now) if svc is not None else None


@collector("kitchen")
async def kitchen(ctx: CollectCtx, kind: str) -> Any:
    """One final-text line with stock expiring soon (kitchen.service.KitchenService.briefing)."""
    svc = ctx.extra.get("kitchen")
    return svc.briefing() if svc is not None else None


# --- todos -------------------------------------------------------------------------------------


def _todo(t: Any) -> str:
    return f"{t.text} ({t.due[11:]})" if t.due and " " in t.due else t.text


@collector("todos")
async def todos(ctx: CollectCtx, kind: str) -> Any:
    now = ctx.now
    open_ = ctx.todos.list("open")
    groups = group_todos(open_, now)
    if kind == "briefing":
        return {
            "overdue": [_todo(t) for t in groups["Overdue"]],
            "today": [_todo(t) for t in groups["Today"]],
        }
    done = ctx.todos.list("done")
    if kind == "evening":
        tomorrow = (now + timedelta(days=1)).date().isoformat()
        return {
            "done_today": [t.text for t in done if (d := ctx.local(t.done_at)) and d.date() == now.date()],
            "tomorrow": [_todo(t) for t in open_ if t.due and t.due[:10] == tomorrow],
            "overdue": [_todo(t) for t in groups["Overdue"]],
        }
    week_ago = now - timedelta(days=7)
    return {
        "done_this_week": [t.text for t in done if (d := ctx.local(t.done_at)) and d >= week_ago],
        "open": len(open_),
        "overdue": [_todo(t) for t in groups["Overdue"]],
        "long_term": [t.text for t in open_ if t.horizon == "long"],
    }


# --- plan usage --------------------------------------------------------------------------------


@collector("plan")
async def plan(ctx: CollectCtx, kind: str) -> Any:
    if ctx.rate_limits is None:
        return None
    view = combine(
        read_plan_file(ctx.plan_file) if ctx.plan_file else None, ctx.rate_limits.all(), time.time()
    )
    if not view.has_data:
        return None
    windows = []
    for w in view.windows:
        if w.percent is None:
            continue
        item: dict[str, Any] = {"window": w.label, "percent": round(w.percent)}
        if w.resets_at:
            item["resets_in_min"] = max(0, round((w.resets_at - time.time()) / 60))
        windows.append(item)
    out: dict[str, Any] = {"windows": windows}
    if view.warnings:
        out["warnings"] = view.warnings
    return out if windows or view.warnings else None


# --- delegated tasks -----------------------------------------------------------------------------


def _task(j: Any) -> dict[str, str]:
    return {"id": j.id, "agent": j.agent, "task": " ".join(j.task.split())[:80], "status": j.status}


@collector("tasks")
async def tasks(ctx: CollectCtx, kind: str) -> Any:
    if ctx.jobs is None:
        return None
    jobs = [j for j in ctx.jobs.list(limit=100) if not j.quiet]
    if kind == "briefing":
        waiting = [_task(j) for j in jobs if j.status == "waiting"]
        return {"waiting_for_you": waiting} if waiting else None
    midnight = ctx.now.replace(hour=0, minute=0, second=0, microsecond=0)
    since = ctx.now - timedelta(days=7) if kind == "weekly" else midnight
    ran = [
        j for j in jobs if (u := ctx.local(j.updated_at)) and u >= since and j.status in ("done", "failed")
    ]
    if not ran:
        return None
    if kind == "weekly":
        return {
            "runs": len(ran),
            "failed": sum(j.status == "failed" for j in ran),
            "by_agent": dict(Counter(j.agent for j in ran)),
        }
    return {"finished_today": [_task(j) for j in ran]}


# --- usage per source ----------------------------------------------------------------------------


@collector("usage")
async def usage(ctx: CollectCtx, kind: str) -> Any:
    if ctx.usage is None:
        return None
    agg: dict[str, dict[str, float]] = {}
    for r in ctx.usage.daily(7, ctx.tz):
        a = agg.setdefault(r["source"], {"runs": 0, "cost_usd": 0.0})
        a["runs"] += r["runs"]
        a["cost_usd"] += r["cost_usd"]
    rows = [
        {"source": s, "runs": int(a["runs"]), "cost_usd": round(a["cost_usd"], 2)}
        for s, a in sorted(agg.items())
    ]
    return rows or None


# --- stock / ETF quotes -------------------------------------------------------------------------


def _portfolio(ctx: CollectCtx) -> Any:
    """The shared PortfolioService, else a watch-only one over the configured stocks."""
    if ctx.portfolio is not None:
        return ctx.portfolio
    from ..portfolio.quotes import QuoteService
    from ..portfolio.service import PortfolioService

    return PortfolioService(None, QuoteService(transport=ctx.transport), ctx.cfg.stocks)


@collector("stocks")
async def stocks(ctx: CollectCtx, kind: str) -> Any:
    """Weekly: final text lines (price, change, P/L, total). Briefing: rounded relative figures only
    (see `_market_facts`), so the model writes a sentence instead of repeating prices."""
    from ..portfolio.format import briefing_lines

    svc = _portfolio(ctx)
    if not svc.watch and not (svc.store and svc.store.list()):
        return None
    snap = await svc.snapshot()
    if kind == "briefing":
        return _market_facts(snap)
    lines = briefing_lines(snap, weekly=kind == "weekly")
    return None if all(x.endswith(": unavailable") for x in lines) else lines


def _r(p: float | None) -> float | None:
    return None if p is None else round(p, 1)


def _market_facts(snap: Any) -> dict[str, Any] | None:
    """``{"positions": [{name, day_pct, held, pl_pct?}], "total": {day_pct, pl_pct}}``, rounded to 0.1 %;
    no prices, values or quantities. None when nothing is priced."""
    positions = []
    for v in snap.positions:
        if v.price is None:
            continue
        item: dict[str, Any] = {"name": v.name, "day_pct": _r(v.day_pct), "held": bool(v.held)}
        if v.held:
            item["pl_pct"] = _r(v.pl_pct)
        positions.append(item)
    if not positions:
        return None
    out: dict[str, Any] = {"positions": positions}
    priced = [t for t in snap.totals if t.priced]
    if len(priced) == 1:
        out["total"] = {"day_pct": _r(priced[0].day_pct), "pl_pct": _r(priced[0].pl_pct)}
    return out


# --- football (favourite clubs) -----------------------------------------------------------------


@collector("football")
async def football(ctx: CollectCtx, kind: str) -> Any:
    """Last result (past week) + next match per configured club. Lines are final text."""
    if not ctx.cfg.football:
        return None
    from ..football.service import FootballService

    svc = FootballService(ctx.cfg.football, ctx.kv, ctx.transport, ctx.tz)
    now = ctx.now.replace(tzinfo=ctx.tz) if ctx.tz else ctx.now.astimezone()
    return await svc.lines(now) or None


# --- news headlines ------------------------------------------------------------------------------


OLD_DEFAULT_QUERY = "Top news Germany today"


def _ddgs_class() -> Any:
    from ddgs import DDGS

    return DDGS


def _age(date: Any, now: datetime) -> str | None:
    try:
        d = datetime.fromisoformat(str(date).replace("Z", "+00:00"))
    except ValueError:
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=UTC)
    mins = max(0, int((now.astimezone(UTC) - d.astimezone(UTC)).total_seconds() // 60))
    return f"{mins}m" if mins < 60 else f"{mins // 60}h" if mins < 2880 else f"{mins // 1440}d"


def _title_key(title: str) -> str:
    return " ".join(re.sub(r"[\W_]+", " ", title.lower()).split())


def _same_story(a: str, b: str) -> bool:
    return a == b or difflib.SequenceMatcher(None, a, b).ratio() >= 0.8


def _news_rows(keywords: str, region: str, n: int) -> list[dict[str, Any]]:
    return list(_ddgs_class()().news(keywords, region=region, max_results=n, timelimit="d") or [])


def _headlines(rows: list[dict[str, Any]], count: int) -> list[dict[str, str]]:
    now = datetime.now(UTC)
    dated = []
    for r in rows:
        title = " ".join(str(r.get("title") or "").split())
        if not title:
            continue
        try:
            d = datetime.fromisoformat(str(r.get("date")).replace("Z", "+00:00"))
            d = d if d.tzinfo else d.replace(tzinfo=UTC)
        except ValueError:
            d = datetime.min.replace(tzinfo=UTC)
        if now - d <= timedelta(days=3):  # backends sometimes ignore timelimit
            dated.append((d, title, r))
    dated.sort(key=lambda x: x[0], reverse=True)
    out: list[dict[str, str]] = []
    keys: list[str] = []
    for _, title, r in dated:
        k = _title_key(title)
        if any(_same_story(k, o) for o in keys):
            continue
        keys.append(k)
        item = {"title": title, "source": str(r.get("source") or "")}
        if age := _age(r.get("date"), now):
            item["age"] = age
        out.append(item)
        if len(out) >= count:
            break
    return out


@collector("news")
async def news(ctx: CollectCtx, kind: str) -> Any:
    n = ctx.cfg.news
    if not n.enabled or not ctx.web.enabled:
        return None
    keywords = n.query if n.query and n.query != OLD_DEFAULT_QUERY else n.keywords  # query: deprecated alias
    for _ in range(2):  # ddgs is flaky: retry once on error or empty result
        try:
            rows = await asyncio.to_thread(_news_rows, keywords, n.region, n.count * 3)
        except Exception as e:
            log.warning("news unavailable: %s", type(e).__name__)
            continue
        if items := _headlines(rows, n.count):
            return items
    return None


# --- overnight mail (summary comes from a delegated agent, see service) ----------------------


@collector("mail")
async def mail(ctx: CollectCtx, kind: str) -> Any:
    return await ctx.mail() if ctx.mail else None


# --- pipeline facts from agent exports (job hunt) ----------------------------------------------


@collector("jobs")
async def jobs(ctx: CollectCtx, kind: str) -> Any:
    """Briefing: one ``job hunt: …`` line (the model turns it into one sentence). Weekly: final lines."""
    from . import jobwatch, pipeline

    jw = ctx.cfg.jobs
    p = None
    if ctx.registry and ctx.cfg.exports_facts:
        p = await asyncio.to_thread(pipeline.load, ctx.registry, ctx.cfg.exports_facts)
        p = None if p is not None and p.empty else p
    today = ctx.now.date()
    if kind == "briefing":
        if jw.agent and ctx.jobs is not None:
            report = jobwatch.latest_report(ctx.jobs, jw.agent, ctx.now, ctx.tz)
            if line := jobwatch.briefing_line(report, p, today, jw.deadline_days):
                return line
        return pipeline.briefing_line(p, today) if p is not None else None
    if p is None:
        return None
    return (pipeline.weekly_lines(pipeline.weekly_stats(p, today)) + jobwatch.digest_lines(p, today)) or None


# --- card extras: day-context remark + last self-check -----------------------------------------


@collector("context")
async def context(ctx: CollectCtx, kind: str) -> Any:
    """One-line day-context remark (deterministic facts, no model call)."""
    if ctx.context is None:
        return None
    now = ctx.now.replace(tzinfo=ctx.tz) if ctx.tz else ctx.now.astimezone()
    return await ctx.context.remark(now)


@collector("selfcheck")
async def selfcheck(ctx: CollectCtx, kind: str) -> Any:
    """{ok, total} of the latest stored doctor run (none yet = no footer)."""
    from ..doctor.service import LAST_KEY

    raw = ctx.kv.get(LAST_KEY)
    checks = (json.loads(raw) or {}).get("checks") if raw else None
    if not checks:
        return None
    return {"ok": sum(bool(c.get("ok")) for c in checks), "total": len(checks)}


# --- chief-of-staff extras: open follow-ups + messages from other instances -----------------------

CHIEF_ONLY = ("open_followups", "messages")
"""Facts only the "chief" style gets (classic keeps the old facts)."""


@collector("open_followups")
async def open_followups(ctx: CollectCtx, kind: str) -> Any:
    """Lines of memory/open.md (written by the nightly memory upkeep)."""
    if ctx.workspace is None:
        return None
    try:
        text = (ctx.workspace / "memory" / "open.md").read_text(encoding="utf-8")
    except OSError:
        return None
    lines = [ln.strip().lstrip("-*• ").strip() for ln in text.splitlines()]
    return [x for x in lines if x and not x.startswith("#")][:15] or None


@collector("messages")
async def messages(ctx: CollectCtx, kind: str) -> Any:
    """Unread messages from other Jarvis instances (``extra["messages"]``: () -> list[str])."""
    fn = ctx.extra.get("messages")
    return list(fn())[:8] if fn is not None else None
