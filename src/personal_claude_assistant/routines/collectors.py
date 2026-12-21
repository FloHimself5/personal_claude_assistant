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
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta, tzinfo
from pathlib import Path
from typing import Any

import httpx

from ..board.store import KvStore
from ..config import RoutinesConfig, WebConfig
from ..delegation.store import JobStore
from ..todos.format import focus_todos, group_todos, is_slipped
from ..todos.store import TodoStore, parse_due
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
        "eat_soon",
        "health",
        "todos",
        "plan",
        "tasks",
        "stocks",
        "football",
        "news",
        "mail",
        "parcels",
        "money",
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
    shared: dict[str, asyncio.Future[Any]] | None = None
    """Calls that several collectors of one `collect()` run need (see `once`); None outside a run."""

    def once(self, key: str, call: Callable[[], Awaitable[Any]]) -> Awaitable[Any]:
        """`call()`, made once per `collect()` run and shared by every collector that asks for `key`.
        Outside a run (a collector called on its own) it is a plain call."""
        if self.shared is None:
            return call()
        task = self.shared.get(key)
        if task is None:
            task = self.shared[key] = asyncio.ensure_future(call())
        return asyncio.shield(task)  # one collector giving up must not cancel it for the other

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


BRIEF2_EXTRA = ("events", "hourly", "leave", "slept", "closing")
"""Extra collectors of the brief2 style (typed facts); it also skips the text-only `calendar`."""
BRIEF2_SKIP = ("calendar",)


BRIEF2_FRESH = (
    "weather", "warnings", "transit", "commute", "hourly", "leave", "events", "slept", "mail", "messages",
    "tasks", "todos",
)  # fmt: skip
"""What the brief2 delivery re-collects after the 05:30 preparation (time-critical or overnight facts)."""


async def collect(
    kind: str,
    ctx: CollectCtx,
    extra: tuple[str, ...] = (),
    skip: tuple[str, ...] = (),
    only: tuple[str, ...] | None = None,
) -> dict[str, Any]:
    names = [n for n in KINDS[kind] if n not in skip] + [n for n in extra if n not in KINDS[kind]]
    if only is not None:
        names = [n for n in names if n in only]
    ctx = replace(ctx, shared={})  # a fresh set of shared calls for this run only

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
    note = getattr(client, "as_of_note", lambda: None)()  # phone data older than 1 h
    if kind == "evening":
        return [f"tomorrow {x}" for x in lines] + ([note] if note else []) or None
    return (lines or ["no appointments today"]) + ([note] if note else [])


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


FORECAST_DAYS = 7
FORECAST_TIMEOUT = 5.0


async def week_forecast(ctx: CollectCtx) -> list[dict[str, Any]] | None:
    """Up to 7 days from Open-Meteo (same endpoint and coarse position as `weather`, index 0 = today):
    `[{date, min, max, rain_pct, sky, hourly: [{time, temp, rain_pct}]}]`, hourly every 3 hours.
    Not a briefing collector; the kiosk glance caches it. None on any failure."""
    try:
        loc = await _locate(ctx)
        if loc is None:
            return None
        lat, lon, _ = loc
        async with httpx.AsyncClient(timeout=FORECAST_TIMEOUT, transport=ctx.transport) as c:
            r = await c.get(
                FORECAST_URL,
                params={
                    "latitude": round(lat, COORD_DECIMALS),
                    "longitude": round(lon, COORD_DECIMALS),
                    "daily": ",".join(DAILY),
                    "hourly": "temperature_2m,precipitation_probability",
                    "timezone": "auto",
                    "forecast_days": FORECAST_DAYS,
                },
            )
            r.raise_for_status()
        body = r.json()
        d, h = body["daily"], body.get("hourly") or {}
        by_day: dict[str, list[dict[str, Any]]] = {}
        probs = h.get("precipitation_probability") or []
        for i, (stamp, t) in enumerate(zip(h.get("time") or [], h.get("temperature_2m") or [], strict=False)):
            day, _, clock = str(stamp).partition("T")
            if t is None or clock[:2].isdigit() is False or int(clock[:2]) % 3:
                continue
            p = probs[i] if i < len(probs) else None
            by_day.setdefault(day, []).append(
                {"time": f"{clock[:2]}:00", "temp": round(t), "rain_pct": round(p) if p is not None else None}
            )
        out = []
        for i, day in enumerate(d["time"][:FORECAST_DAYS]):
            lo, hi = d["temperature_2m_min"][i], d["temperature_2m_max"][i]
            if lo is None or hi is None:
                continue
            code = d["weather_code"][i]
            rain = d["precipitation_probability_max"][i]
            out.append(
                {
                    "date": day,
                    "min": round(lo),
                    "max": round(hi),
                    "rain_pct": round(rain) if rain is not None else None,
                    "sky": WEATHER_CODES.get(int(code), "mixed") if code is not None else "mixed",
                    "hourly": by_day.get(day, [])[:8],
                }
            )
        return out or None
    except Exception as e:  # network, bad payload: no multi-day forecast
        log.warning("week forecast unavailable: %s", type(e).__name__)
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
    return await ctx.once("transit", svc.briefing) if svc is not None else None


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
        top, more = focus_todos(open_, now)
        overdue_ids = {t.id for t in groups["Overdue"]}
        slipped = [t for t in groups["Overdue"] if is_slipped(t, now)]
        slipped_ids = {t.id for t in slipped}
        return {
            "overdue": [_todo(t) for t in groups["Overdue"] if t.id not in slipped_ids],
            "slipped": [
                {"id": t.id, "text": t.text, "days": (now.date() - parse_due(t.due).date()).days}
                for t in slipped
            ],
            "inbox": [
                {"id": t.id, "text": t.text, "due": t.due, "source": t.source}
                for t in ctx.todos.list(inbox=True)
            ],
            "today": [_todo(t) for t in groups["Today"]],
            "focus": [
                {
                    "id": t.id, "text": t.text, "due": t.due, "priority": t.priority,
                    "project": t.project, "overdue": t.id in overdue_ids,
                }
                for t in top
            ],
            "more": more,
        }  # fmt: skip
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
    interests = ctx.extra.get("interests")
    if interests is not None and getattr(interests, "folds_football", None) and interests.folds_football():
        return None  # the clubs are team interests: their lines come through "For you"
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


# --- brief2: typed facts (events, hourly forecast, leave-by, overnight results, closing line) ------


@collector("events")
async def events(ctx: CollectCtx, kind: str) -> Any:
    """Today's appointments as typed dicts (see routines/brief_rules.py); titles stay local."""
    from ..calendar_g.format import on_day
    from .brief_rules import classify

    client = ctx.calendar
    if client is None or not getattr(client.tokens, "available", lambda: True)():
        return None
    day = ctx.now.date()
    try:
        found = [e for e in await client.day(day) if on_day(e, day)]
    except Exception as e:
        log.warning("calendar unavailable: %s", e)
        return None
    out = []
    for e in found:
        if e.all_day:
            start = end = None
        else:
            start = e.start.strftime("%H:%M") if e.start.date() == day else "00:00"
            end = e.end.strftime("%H:%M") if e.end.date() == day else "23:59"
        out.append(
            {
                "id": e.id, "cal_id": e.calendar_id, "title": e.title, "start": start, "end": end,
                "all_day": e.all_day, "location": e.location, "kind": classify(e.title),
            }
        )  # fmt: skip
    return sorted(out, key=lambda x: (not x["all_day"], x["start"] or ""))


@collector("hourly")
async def hourly(ctx: CollectCtx, kind: str) -> Any:
    """Hourly forecast today: [{h, temp, rain, wind}] (Open-Meteo)."""
    try:
        loc = await _locate(ctx)
        if loc is None:
            return None
        lat, lon, _ = loc
        async with ctx.client() as c:
            r = await c.get(
                FORECAST_URL,
                params={
                    "latitude": round(lat, COORD_DECIMALS), "longitude": round(lon, COORD_DECIMALS),
                    "timezone": "auto", "forecast_days": 1,
                    "hourly": "temperature_2m,precipitation_probability,wind_speed_10m",
                },
            )  # fmt: skip
            r.raise_for_status()
        h = r.json()["hourly"]
        return [
            {"h": i, "temp": t, "rain": p or 0, "wind": w or 0}
            for i, (t, p, w) in enumerate(
                zip(h["temperature_2m"], h["precipitation_probability"], h["wind_speed_10m"], strict=False)
            )
            if t is not None
        ] or None
    except Exception as e:
        log.warning("hourly forecast unavailable: %s", type(e).__name__)
        return None


@collector("leave")
async def leave(ctx: CollectCtx, kind: str) -> Any:
    """First leave-by of the day, merged from the transit line (appointment) and the commute: {time, via}."""
    from .brief_rules import first_time

    svc = ctx.extra.get("transit")
    if svc is not None:
        line = await ctx.once("transit", svc.briefing)  # the same lookup as the `transit` collector
        if line and (t := first_time(str(line).split("leave by", 1)[-1])):
            return {"time": t, "via": "train"}
    com = ctx.extra.get("commute")
    if com is not None and hasattr(com, "snapshot"):
        try:
            snap = await com.snapshot()
        except Exception as e:
            log.warning("commute unavailable: %s", type(e).__name__)
            return None
        if (car := snap.get("car")) and car.get("leave_by"):
            return {"time": str(car["leave_by"])[-5:], "via": "car"}
        if snap.get("trains"):
            return {"time": snap["trains"][0]["dep"], "via": "train"}
    return None


def _night_info(svc: Any, now: datetime) -> dict[str, Any] | None:
    """{commits, tests_ok}: the night shift's latest branch (``morning_info()`` when the service has one)."""
    if svc is None:
        return None
    if (fn := getattr(svc, "morning_info", None)) is not None:
        return fn()
    from ..nightshift import gitops

    branch = svc.latest()
    if branch != gitops.branch_for(svc.night_key(now)):  # only last night's branch
        return None
    commits = gitops.commits(svc.repo, svc.cfg.base_branch, branch) if branch else []
    return {"commits": len(commits), "tests_ok": None} if commits else None


@collector("slept")
async def slept(ctx: CollectCtx, kind: str) -> Any:
    """Overnight results: {nightshift, delegation: [{job, agent, text}], jobs: [lead text, max 3]}."""
    from ..delegation.report import Report, parse_report
    from . import jobwatch

    out: dict[str, Any] = {}
    try:
        if info := _night_info(ctx.extra.get("nightshift"), ctx.now):
            out["nightshift"] = info
    except Exception:
        log.exception("night shift report failed")
    if (sec := getattr(ctx.extra.get("security"), "morning_info", None)) is not None:
        try:
            if line := sec():
                out["security"] = line
        except Exception:
            log.exception("security info failed")
    if (bak := getattr(ctx.extra.get("backup"), "morning_info", None)) is not None:
        try:
            if line := bak():
                out["backup"] = line
        except Exception:
            log.exception("backup info failed")
    if (held := getattr(ctx.extra.get("notifications"), "morning_info", None)) is not None:
        try:
            if lines := held():
                out["held"] = list(lines)
        except Exception:
            log.exception("held notifications failed")
    if ctx.jobs is None:
        return out or None
    since = ctx.now.replace(hour=18, minute=0, second=0, microsecond=0) - timedelta(days=1)
    skip = {a for a in (ctx.cfg.mail_summary.agent, ctx.cfg.jobs.agent) if a}
    rows = []
    for j in ctx.jobs.list(limit=100):
        when = ctx.local(j.updated_at)
        if j.status != "done" or when is None or when < since or j.agent in skip:
            continue
        rep = Report.from_json(j.report_json) or parse_report(j.report or j.summary or "")
        if rep.needs_user:  # a decision: it keeps its own card
            continue
        rows.append({"job": j.id, "agent": j.agent, "text": (rep.headline or j.summary or "done")[:90]})
    if rows:
        out["delegation"] = rows[:5]
    if ctx.cfg.jobs.agent:
        report = jobwatch.latest_report(ctx.jobs, ctx.cfg.jobs.agent, ctx.now, ctx.tz)
        items = sorted(report.items if report else [], key=lambda i: -(jobwatch.fit_of(i) or 0))[:3]
        if items:
            out["jobs"] = [
                " — ".join(x for x in (i.get("company"), i.get("role")) if x) or "new lead" for i in items
            ]
    return out or None


@collector("closing")
async def closing(ctx: CollectCtx, kind: str) -> Any:
    """Candidates for the closing line: the nearest `us` countdown, plus the optional providers
    ``on_this_day`` / ``jokes`` in ``ctx.extra`` (each () -> finished line or None)."""
    out: dict[str, str] = {}
    us = ctx.extra.get("us")
    if us is not None:
        try:
            if near := us.countdowns(ctx.now.date(), 60)[:1]:
                out["countdown"] = us.countdown_line(near[0])
        except Exception:
            log.exception("countdown for the closing line failed")
    for key, name in (("on_this_day", "on_this_day"), ("joke", "jokes")):
        fn = ctx.extra.get(name)
        if fn is not None and not callable(fn):  # the jokes feature's service: a throwback joke
            fn = getattr(fn, "closing_joke", None)
        try:
            if fn is not None and (text := fn()):
                out[key] = str(text)
        except Exception:
            log.exception("closing provider %s failed", name)
    return out or None


async def destination_weather(ctx: CollectCtx, place: str) -> dict[str, Any] | None:
    """Today's forecast at `place` (a free-text destination, geocoded; titles stay local): or None."""
    place = place.strip()
    if not place:
        return None
    try:
        async with ctx.client() as c:
            g = await c.get(GEOCODE_URL, params={"name": place, "count": 1, "language": "en"})
            g.raise_for_status()
            rows = g.json().get("results") or []
            if not rows:
                return None
            r = await c.get(
                FORECAST_URL,
                params={
                    "latitude": rows[0]["latitude"], "longitude": rows[0]["longitude"],
                    "daily": ",".join(DAILY), "timezone": "auto", "forecast_days": 1,
                },
            )  # fmt: skip
            r.raise_for_status()
        d = r.json()["daily"]
        code = d["weather_code"][0]
        return {
            "place": rows[0].get("name") or place,
            "min": round(d["temperature_2m_min"][0]),
            "max": round(d["temperature_2m_max"][0]),
            "rain_pct": d["precipitation_probability_max"][0],
            "sky": WEATHER_CODES.get(int(code), "mixed") if code is not None else "mixed",
        }
    except Exception as e:  # network, bad payload: no destination line
        log.warning("destination weather unavailable: %s", type(e).__name__)
        return None


from . import brief_collectors  # noqa: E402,F401  (registers `parcels` and `money`)
