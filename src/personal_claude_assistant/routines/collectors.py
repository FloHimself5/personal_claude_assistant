"""Fact collectors for routine messages. No model calls; failures yield None (section omitted).

Add a collector with ``@collector("name")`` (e.g. a calendar) and list its name in KINDS."""

from __future__ import annotations

import asyncio
import difflib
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
    "briefing": ["calendar", "weather", "todos", "plan", "tasks", "stocks", "news", "mail"],
    "evening": ["todos", "tasks", "plan"],
    "weekly": ["todos", "tasks", "usage", "stocks"],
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


# --- calendar (hook; a real collector registers itself under this name) ---------------------


@collector("calendar")
async def calendar(ctx: CollectCtx, kind: str) -> Any:
    return None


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
                    "latitude": lat,
                    "longitude": lon,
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


CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
BROWSER_UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko)"


def _num(v: float) -> str:
    return f"{v:.2f}".replace("-", "\u2212")


def _quote_line(name: str, price: float, currency: str, base: float | None, label: str) -> str:
    if not base:
        return f"{name}: {price:.2f} {currency}".rstrip()
    pct = (price - base) / base * 100
    arrow = "▲" if pct >= 0 else "▼"
    sign = "+" if pct >= 0 else ""
    return f"{arrow} {name}: {price:.2f} {currency} ({sign}{_num(pct)} % {label})"


async def _quote(c: httpx.AsyncClient, s: Any, kind: str) -> str:
    name = s.name or s.symbol
    try:
        r = await c.get(CHART_URL.format(symbol=s.symbol), params={"range": "5d", "interval": "1d"})
        r.raise_for_status()
        res = r.json()["chart"]["result"][0]
        meta = res["meta"]
        name = s.name or meta.get("longName") or meta.get("shortName") or s.symbol
        quotes = (res.get("indicators") or {}).get("quote") or [{}]
        closes = [float(x) for x in quotes[0].get("close") or [] if x is not None]
        price = meta.get("regularMarketPrice") or (closes[-1] if closes else None)
        if price is None:
            raise ValueError("no price")
        currency = meta.get("currency") or ""
        if kind == "weekly":
            base = closes[0] if len(closes) >= 2 else None
            return _quote_line(name, float(price), currency, base, "over 5 days")
        # last two daily closes; meta.chartPreviousClose is the close before the 5d range
        base = closes[-2] if len(closes) >= 2 else meta.get("chartPreviousClose")
        return _quote_line(name, float(price), currency, base, "vs. prev. close")
    except Exception as e:
        log.warning("quote %s unavailable: %s", s.symbol, type(e).__name__)
        return f"{name}: unavailable"


@collector("stocks")
async def stocks(ctx: CollectCtx, kind: str) -> Any:
    if not ctx.cfg.stocks:
        return None
    async with ctx.client() as c:
        c.headers["User-Agent"] = BROWSER_UA
        lines = await asyncio.gather(*(_quote(c, s, kind) for s in ctx.cfg.stocks))
    return None if all(x.endswith(": unavailable") for x in lines) else list(lines)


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
