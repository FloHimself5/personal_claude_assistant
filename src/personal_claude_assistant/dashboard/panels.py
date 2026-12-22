"""View models for the dashboard panels, plus cheap change fingerprints for SSE."""

from __future__ import annotations

import hashlib
import logging
from datetime import datetime, time, timedelta
from typing import Any

from ..core.models import resolve_model
from ..reminders.service import _morning
from ..todos.format import group_todos
from ..todos.store import Todo, parse_due
from ..usage import claude_code
from ..usage import plan as plan_usage
from ..usage.credits import money
from .charts import line_chart, stacked_bars
from .context import DashboardContext

PANELS = (
    "plan",
    "credits",
    "glance",
    "calendar",
    "portfolio",
    "jobs",
    "usage",
    "claudecode",
    "tasks",
    "todos",
    "health",
    "errors",
)
CREDIT_SOURCES = (("claude_code", "Claude Code (you)"), ("jarvis", "Jarvis"), ("agents", "Agents"))
CREDIT_NOTE = "Estimate at list prices; calibrate with /credits set."
SOURCE_LABELS = {"jarvis": "Jarvis", "agent": "Agents", "summary": "Summaries"}
DAYS = 14


def now_local() -> datetime:
    return datetime.now().astimezone()


def local_midnight(days_back: int = 0) -> datetime:
    return (now_local() - timedelta(days=days_back)).replace(hour=0, minute=0, second=0, microsecond=0)


def _input_all(r: dict[str, Any]) -> int:
    return int(r["input_tokens"] + r["cache_creation_tokens"] + r["cache_read_tokens"])


def _day_list(n: int = DAYS) -> list[str]:
    return [local_midnight(i).date().isoformat() for i in range(n - 1, -1, -1)]


def _fmt_usd(v: float) -> str:
    return f"${v:.2f}" if v >= 0.01 or v == 0 else f"${v:.3f}"


def _fmt_tok(v: float) -> str:
    v = float(v)
    for unit, div in (("B", 1e9), ("M", 1e6), ("k", 1e3)):
        if abs(v) >= div:
            return f"{v / div:.1f}{unit}"
    return f"{v:.0f}"


def _todo_view(t: Todo) -> dict[str, Any]:
    return {"id": t.id, "text": t.text, "due": t.due, "long": t.horizon == "long"}


def _level(pct: float | None) -> str:
    return "ok" if pct is None or pct < 70 else "warn" if pct <= 90 else "bad"


def _ago(ts: int | None, now: float) -> str:
    if ts is None:
        return ""
    secs = max(0, int(now - ts))
    if secs < 90:
        return "just now"
    if secs < 5400:
        return f"{round(secs / 60)} min ago"
    if secs < 172800:
        return f"{round(secs / 3600)} h ago"
    return f"{round(secs / 86400)} d ago"


def plan(ctx: DashboardContext) -> dict[str, Any]:
    now = now_local().timestamp()
    pf = plan_usage.read_plan_file(ctx.settings.dashboard.plan_usage_file)
    limits = ctx.rate_limits.all() if ctx.rate_limits is not None else []
    view = plan_usage.combine(pf, limits, now)
    windows = []
    for w in view.windows:
        resets = (
            datetime.fromtimestamp(w.resets_at).astimezone().strftime("%a %H:%M") if w.resets_at else None
        )
        src = "Claude Code status line" if w.source == "status line" else "bot"
        windows.append(
            {
                "label": w.label,
                "percent": w.percent,
                "width": min(100.0, max(0.0, w.percent or 0.0)),
                "level": _level(w.percent),
                "resets": resets,
                "stale": w.stale_window,
                "as_of_ts": int(w.as_of) if w.as_of and w.source else None,
                "as_of_ago": _ago(w.as_of, now) if w.as_of and w.source else "",
                "src": src,
            }
        )
    return {"windows": windows, "warnings": view.warnings, "has_data": view.has_data}


def _plan_key(w: dict[str, Any]) -> tuple:
    return (w["label"], w["percent"], w["resets"], w["stale"], w["src"])


def glance(ctx: DashboardContext) -> dict[str, Any]:
    now = now_local()
    today = ctx.usage_store.daily(1)
    own = [r for r in today if r["source"] in SOURCE_LABELS]
    cost = sum(r["cost_usd"] for r in own)
    total_in = sum(_input_all(r) for r in own)
    cache_read = sum(r["cache_read_tokens"] for r in own)
    budget = ctx.settings.delegation.daily_budget_usd
    active = ctx.job_store.list(active_only=True, limit=100)
    todos = ctx.todo_store.list("open")
    naive = now.replace(tzinfo=None)
    upcoming = [t for t in todos if t.due and parse_due(t.due) >= _due_floor(t, naive)]
    upcoming.sort(key=lambda t: parse_due(t.due or ""))
    overdue = len(group_todos(todos, now)["Overdue"])
    sessions = []
    for s in ctx.session_store.list_sessions():
        sessions.append(
            {
                "key": s.session_key,
                "model": resolve_model(
                    ctx.session_store.get_model(s.session_key) or ctx.settings.agent.model,
                    ctx.settings.agent.models,
                )
                or "default",
                "turns": s.turns,
                "tokens": s.input_tokens + s.output_tokens,
                "started": s.created_at,
                "updated": s.updated_at,
            }
        )
    plan_five = next((w for w in plan(ctx)["windows"] if w["label"] == "5-hour"), None)
    return {
        "plan_five": plan_five,
        "cost": cost,
        "budget": budget,
        "pct": min(100.0, 100.0 * cost / budget) if budget else 0.0,
        "level": "bad" if budget and cost >= budget else "warn" if budget and cost >= 0.8 * budget else "ok",
        "cache_share": 100.0 * cache_read / total_in if total_in else None,
        "running": sum(1 for j in active if j.status in ("queued", "running")),
        "waiting": sum(1 for j in active if j.status == "waiting"),
        "next_deadline": _todo_view(upcoming[0]) if upcoming else None,
        "overdue": overdue,
        "discord": ctx.discord_connected(),
        "sessions": sessions,
        "can_reset": ctx.agent is not None,
    }


def _due_floor(t: Todo, now: datetime) -> datetime:
    """Date-only todos stay upcoming until the end of their day."""
    return now.replace(hour=0, minute=0, second=0, microsecond=0) if " " not in (t.due or "") else now


def usage(ctx: DashboardContext, metric: str = "cost") -> dict[str, Any]:
    metric = "tokens" if metric == "tokens" else "cost"
    days = _day_list()
    rows = ctx.usage_store.daily(DAYS)
    series = list(SOURCE_LABELS.values())
    values: dict[tuple[str, str], float] = {}
    share_in: dict[str, list[int]] = {}
    for r in rows:
        label = SOURCE_LABELS.get(r["source"], r["source"])
        if label not in series:
            series.append(label)
        v = (
            r["cost_usd"]
            if metric == "cost"
            else r["input_tokens"] + r["cache_creation_tokens"] + r["cache_read_tokens"] + r["output_tokens"]
        )
        values[(r["date"], label)] = values.get((r["date"], label), 0.0) + v
        acc = share_in.setdefault(r["date"], [0, 0])
        acc[0] += r["cache_read_tokens"]
        acc[1] += _input_all(r)
    fmt = _fmt_usd if metric == "cost" else _fmt_tok
    shares = {d: 100.0 * a / b for d, (a, b) in share_in.items() if b}
    chart = stacked_bars(
        days, series, values, fmt, f"{'Cost' if metric == 'cost' else 'Tokens'} per day by source"
    )
    models = ctx.usage_store.by_model(now_local() - timedelta(days=30))
    inst = ctx.settings.instance
    return {
        "metric": metric,
        "chart": chart,
        "series": series,
        "share_chart": line_chart(days, shares, "Cache-read share per day"),
        "shares": [(d, shares[d]) for d in days if d in shares][-7:],
        "models": models,
        "instance": inst.name if inst.managed else "",
        "today_usd": float(ctx.usage_store.totals_since(local_midnight(0))["cost_usd"] or 0.0),
        "daily_budget": ctx.settings.agent.daily_budget_usd,
    }


async def claudecode(ctx: DashboardContext) -> dict[str, Any]:
    if ctx.claude_scanner is None:
        return {"available": False}
    now = now_local()
    since = local_midnight(DAYS - 1)
    entries = await ctx.claude_scanner.get(since)
    days = _day_list()
    daily = claude_code.daily(entries, now.tzinfo)  # type: ignore[arg-type]
    labels: list[str] = []
    values: dict[tuple[str, str], float] = {}
    for day, per in daily.items():
        for label, tot in per.items():
            if label not in labels:
                labels.append(label)
            values[(day.isoformat(), label)] = float(sum(tot.values()))  # type: ignore[attr-defined]
    labels.sort(key=lambda s: (s.startswith("Claude Code"), s))
    blocks = claude_code.five_hour_blocks(entries, now)
    block = blocks[-1] if blocks else None
    cur = None
    if block:
        cur = {
            "start": block.start.astimezone(now.tzinfo),
            "end": block.end.astimezone(now.tzinfo),
            "tokens": sum(block.totals.values()),
            "output": block.totals["output"],
            "active": block.is_active,
        }
    return {
        "available": True,
        "chart": stacked_bars(days, labels, values, _fmt_tok, "Claude tokens per day by origin"),
        "labels": labels,
        "block": cur,
        "models": claude_code.by_model(entries),
    }


async def credits(ctx: DashboardContext) -> dict[str, Any]:
    if ctx.credits is None:
        return {"available": False}
    est = await ctx.credits.aestimate()
    cur = est["currency"]
    spent = float(est["spent_estimate"])
    src = est["by_source"]
    sources = [
        {
            "label": label,
            "amount": money(src.get(key, 0.0), cur),
            "width": 100.0 * src.get(key, 0.0) / spent if spent > 0 else 0.0,
        }
        for key, label in CREDIT_SOURCES
    ]
    cal = est.get("calibration")
    has_data = bool(cal or est.get("topups") or est.get("topups_total") or spent > 0)
    now = now_local().timestamp()
    cal_ts = int(cal["ts"]) if cal else None
    return {
        "available": True,
        "has_data": has_data,
        "remaining": money(est["remaining_estimate"], cur),
        "negative": est["remaining_estimate"] < 0,
        "spent": money(spent, cur),
        "spend_since": est["spend_since"].astimezone(),
        "sources": sources,
        "using_now": bool(est["using_now"]),
        "calibration": {
            "amount": money(cal["amount"], cur),
            "ts": cal_ts,
            "ago": _ago(cal_ts, now),
            "date": datetime.fromtimestamp(cal["ts"]).astimezone().strftime("%d.%m. %H:%M"),
        }
        if cal
        else None,
        "rate": est["rate"],
        "rate_fallback": bool(est["rate_fallback"]),
        "currency": cur,
        "note": CREDIT_NOTE,
    }


def tasks(ctx: DashboardContext) -> dict[str, Any]:
    active = ctx.job_store.list(active_only=True, limit=100)
    ids = {j.id for j in active}
    recent = [j for j in ctx.job_store.list(limit=40) if j.id not in ids][:15]
    return {
        "jobs": [*active, *recent],
        "active_ids": ids,
        "can_cancel": ctx.job_manager is not None,
        "approvals": ctx.job_store.list_approvals(10),
    }


def todos(ctx: DashboardContext) -> dict[str, Any]:
    now = now_local()
    open_todos = ctx.todo_store.list("open")
    groups = {k: [_todo_view(t) for t in v] for k, v in group_todos(open_todos, now).items() if v}
    naive = now.replace(tzinfo=None)
    morning_t: time = _morning(ctx.settings.reminders)
    morning = datetime.combine(naive.date(), morning_t)
    if naive >= morning:
        morning += timedelta(days=1)
    bundle = sum(
        1 for t in open_todos if t.due and " " not in t.due and parse_due(t.due).date() <= morning.date()
    )
    soon = [
        _todo_view(t)
        for t in open_todos
        if t.due and " " in t.due and naive <= parse_due(t.due) <= naive + timedelta(hours=24)
    ]
    soon.sort(key=lambda v: v["due"])
    return {
        "groups": groups,
        "morning": morning,
        "morning_enabled": ctx.settings.reminders.enabled,
        "bundle": bundle,
        "soon": soon,
        "total": len(open_todos),
    }


def health(ctx: DashboardContext) -> dict[str, Any]:
    up = now_local() - ctx.started_at
    secs = int(up.total_seconds())
    d, rem = divmod(secs, 86400)
    h, rem = divmod(rem, 3600)
    uptime = (f"{d}d " if d else "") + f"{h}h {rem // 60}m"
    return {
        "uptime": uptime,
        "started": ctx.started_at,
        "discord": ctx.discord_connected(),
        "warnings": ctx.health.recent(5, logging.WARNING),
        "lines": ctx.health.recent(30, logging.INFO),
        "checks": ctx.doctor.last() if ctx.doctor is not None else None,
    }


async def portfolio(ctx: DashboardContext) -> dict[str, Any]:
    from ..portfolio.format import money, spct

    if ctx.portfolio is None:
        return {"available": False}
    snap = await ctx.portfolio.snapshot()

    def cls(v: float | None) -> str:
        return "" if v is None else ("pos" if v >= 0 else "neg")

    rows = [
        {
            "name": v.name,
            "symbol": v.symbol,
            "qty": v.quantity,
            "avg": money(v.avg_cost, v.currency),
            "price": None if v.price is None else money(v.price, v.currency),
            "value": None if v.value is None else money(v.value, v.currency),
            "pl": None if v.pl is None else money(v.pl, v.currency, True),
            "pl_pct": spct(v.pl_pct, 1),
            "pl_cls": cls(v.pl),
            "day": spct(v.day_pct, 1),
            "day_cls": cls(v.day_pct),
        }
        for v in snap.held
    ]
    totals = [
        {
            "currency": t.currency,
            "value": money(t.value, t.currency),
            "pl": money(t.pl, t.currency, True),
            "pl_pct": spct(t.pl_pct, 1),
            "pl_cls": cls(t.pl),
            "day": money(t.day_abs, t.currency, True),
            "day_pct": spct(t.day_pct, 1),
            "day_cls": cls(t.day_abs),
            "realized": money(t.realized, t.currency, True) if t.realized else None,
            "realized_cls": cls(t.realized),
        }
        for t in snap.totals
        if t.priced or t.realized
    ]
    watch = [
        {
            "name": v.name,
            "price": None if v.price is None else money(v.price, v.currency),
            "day": spct(v.day_pct, 1),
            "day_cls": cls(v.day_pct),
        }
        for v in snap.watch
    ]
    return {"available": True, "rows": rows, "totals": totals, "watch": watch}


def jobs(ctx: DashboardContext) -> dict[str, Any]:
    """Job-hunt pipeline from the exports in ``routines.exports_facts``: bucket counts + last 5 changes."""
    from ..routines import pipeline

    refs = ctx.settings.routines.exports_facts
    p = pipeline.load(ctx.registry, refs) if refs else None
    if p is None:
        return {"available": False}
    c = pipeline.counts(p)
    return {
        "available": True,
        "counts": [{"label": b, "n": c[b]} for b in pipeline.BUCKETS],
        "changes": pipeline.recent_changes(p),
    }


def errors(ctx: DashboardContext) -> dict[str, Any]:
    """Error groups seen in the last 24 h (most frequent first)."""
    if ctx.errors is None:
        return {"available": False}
    groups = ctx.errors.since(now_local() - timedelta(hours=24), limit=15)
    return {"available": True, "groups": groups, "total": sum(g.count for g in groups)}


# ---- fingerprints (cheap; for the SSE loop) ---------------------------------------------------


def _h(*parts: object) -> str:
    return hashlib.sha1(repr(parts).encode()).hexdigest()[:12]


def _usage_rev(ctx: DashboardContext) -> tuple:
    recent = ctx.usage_store.recent(1)
    return (recent[0]["id"] if recent else 0, local_midnight().date().isoformat())


def fingerprint(ctx: DashboardContext, panel: str) -> str:
    if panel == "plan":
        rev = ctx.rate_limits.revision() if ctx.rate_limits is not None else ""
        # Data only: relative times ("3 min ago") are refreshed client-side (<time data-ago>), so
        # neither the clock nor the as-of timestamp may influence the fingerprint.
        return _h(rev, [_plan_key(w) for w in plan(ctx)["windows"]], plan(ctx)["warnings"])
    if panel == "glance":
        sessions = [(s.session_key, s.updated_at) for s in ctx.session_store.list_sessions()]
        t = ctx.todo_store.list("open")
        return _h(
            _usage_rev(ctx),
            ctx.job_store.revision(),
            [(x.id, x.due) for x in t],
            sessions,
            ctx.discord_connected(),
            plan(ctx)["windows"][0]["percent"],
        )
    if panel == "usage":
        return _h(_usage_rev(ctx))
    if panel == "tasks":
        return _h(ctx.job_store.revision())
    if panel == "todos":
        return _h([(x.id, x.text, x.due, x.horizon) for x in ctx.todo_store.list("open")], now_local().hour)
    if panel == "jobs":
        # Data only: counts and the changes list (no clock, no file mtimes).
        d = jobs(ctx)
        return _h(d.get("counts"), d.get("changes")) if d["available"] else ""
    if panel == "health":
        doctor = ctx.doctor.revision() if ctx.doctor is not None else ""
        return _h(ctx.health.seq, ctx.discord_connected(), doctor)
    if panel == "errors":
        # Data only: ids, counts and last-seen stamps of the listed groups.
        d = errors(ctx)
        return _h([(g.id, g.count, g.last_seen) for g in d["groups"]]) if d["available"] else ""
    raise KeyError(panel)


async def fingerprint_claudecode(ctx: DashboardContext) -> str:
    if ctx.claude_scanner is None:
        return ""
    entries = await ctx.claude_scanner.get(local_midnight(DAYS - 1))
    return _h(len(entries), entries[-1].ts if entries else None, sum(e.total for e in entries))


async def fingerprint_credits(ctx: DashboardContext) -> str:
    """Data only (no clock): the relative calibration time is refreshed client-side."""
    if ctx.credits is None:
        return ""
    est = await ctx.credits.aestimate()
    cal = est.get("calibration")
    return _h(
        round(est["remaining_estimate"], 2),
        round(est["spent_estimate"], 2),
        sorted((k, round(v, 2)) for k, v in est["by_source"].items()),
        bool(est["using_now"]),
        (cal["ts"], cal["amount"]) if cal else None,
        est["currency"],
        round(est["rate"], 4),
        bool(est["rate_fallback"]),
    )


async def fingerprint_portfolio(ctx: DashboardContext) -> str:
    """Data only (no clock): positions and quotes (quotes are cached ~60 s)."""
    if ctx.portfolio is None:
        return ""
    snap = await ctx.portfolio.snapshot()
    return _h(
        [(v.symbol, v.quantity, v.avg_cost, v.price, v.prev_close, v.watch_only) for v in snap.positions],
        [(t.currency, round(t.realized, 2)) for t in snap.totals],
    )


async def calendar(ctx: DashboardContext) -> dict[str, Any]:
    """Today's agenda (events are cached ~2 min by the client)."""
    from ..calendar_g.format import day_lines

    if ctx.calendar is None:
        return {"available": False}
    today = ctx.calendar.today()
    try:
        lines = day_lines(await ctx.calendar.day(today), today)
    except Exception as e:
        return {"available": True, "error": str(e), "lines": []}
    return {"available": True, "error": None, "lines": lines}


async def fingerprint_calendar(ctx: DashboardContext) -> str:
    """Data only: the agenda lines (they change with the events and with the date)."""
    if ctx.calendar is None:
        return ""
    d = await calendar(ctx)
    return _h(d["error"], d["lines"])


def health_data(ctx: DashboardContext, days: int = 90) -> dict[str, Any]:
    """Trend charts (sleep, resting HR, steps) from the long-term health archive."""
    from ..health.query import day_list, fmt, trend_series
    from .charts import trend_chart

    if ctx.health_archive is None:
        return {"available": False}
    days = max(7, min(days, 3660))
    end = now_local().date()
    start = end - timedelta(days=days - 1)
    series = trend_series(ctx.health_archive, start, end)
    axis = day_list(start, end)
    specs = (
        ("sleep", "Sleep", lambda v: fmt(v * 60, "min")),
        ("resting_hr", "Resting heart rate", lambda v: f"{v:.0f}"),
        ("steps", "Steps", lambda v: fmt(v, "steps")),
    )
    charts = []
    for key, title, f in specs:
        pts = series[key]
        avg = sum(pts.values()) / len(pts) if pts else None
        note = f"avg {f(avg)} over {len(pts)} days" if avg is not None else "no data in this range"
        charts.append({"key": key, "title": title, "svg": trend_chart(axis, pts, title, f), "note": note})
    return {
        "available": True,
        "days": days,
        "start": start.isoformat(),
        "end": end.isoformat(),
        "first": ctx.health_archive.first_date(),
        "charts": charts,
    }
