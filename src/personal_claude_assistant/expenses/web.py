# ruff: noqa: E501
"""Dashboard page `/expenses`: sortable/filterable table, category bars, month chart (inline SVG), CSV export of
the current filter. Registered by the feature through `dashboard_routes`; behind the dashboard login."""

from __future__ import annotations

import csv
import io
from datetime import date, timedelta
from typing import Any
from urllib.parse import urlencode

from fastapi import Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, Response
from markupsafe import Markup, escape

from . import analysis, insights
from .service import ExpenseService, dec, money

PAGE = 50
EXPORT_CAP = 20000
SORTABLE = ("date", "description", "category", "payer", "amount")
PARAMS = ("q", "period", "category", "payer", "min", "max", "sort", "order", "group", "type")
CSV_HEAD = ["date", "description", "category", "type", "payer", "amount", "currency", "group", "id"]


def _safe_cell(v: str) -> str:
    """Neutralise spreadsheet formulas (a description starting with = + - @ would run in Excel)."""
    return "'" + v if v[:1] in ("=", "+", "-", "@", "\t", "\r") else v


def month_chart(series: list[tuple[str, int]], label: str = "Monthly totals") -> Markup:
    """Inline SVG bars (no JS, theme colours via CSS classes)."""
    if not series:
        return Markup("")
    series = series[-36:]
    w, h, left, bottom, top = 700, 200, 8, 28, 10
    peak = max((v for _, v in series), default=0) or 1
    step = (w - left * 2) / len(series)
    bw = max(2.0, step * 0.7)
    parts = [
        f'<svg class="chart" viewBox="0 0 {w} {h}" role="img" aria-label="{escape(label)}" preserveAspectRatio="xMidYMid meet">'
    ]
    every = max(1, len(series) // 12)
    for i, (m, v) in enumerate(series):
        bh = max(0.0, (h - top - bottom) * max(v, 0) / peak)
        x = left + i * step + (step - bw) / 2
        parts.append(
            f'<rect class="seg c0" x="{x:.1f}" y="{h - bottom - bh:.1f}" width="{bw:.1f}" height="{bh:.1f}" rx="2">'
            f"<title>{escape(m)}: {escape(money(v))}</title></rect>"
        )
        if i % every == 0:
            parts.append(
                f'<text class="axis" x="{x + bw / 2:.1f}" y="{h - 10}" text-anchor="middle">{escape(m[2:])}</text>'
            )
    parts.append("</svg>")
    return Markup("".join(parts))


def build_view(svc: ExpenseService, q: dict[str, str]) -> dict[str, Any]:
    f = insights.make_filters(
        svc, group=q.get("group"), period=q.get("period"), category=q.get("category"), payer=q.get("payer"),
        text=q.get("q"), min_amount=q.get("min"), max_amount=q.get("max"), type=q.get("type"),
    )  # fmt: skip
    sort = q.get("sort") if q.get("sort") in SORTABLE else "date"
    desc = q.get("order", "desc") != "asc"
    try:
        pg = max(1, int(q.get("page") or 1))
    except ValueError:
        pg = 1
    page = analysis.query_entries(svc.store, f, sort, desc, PAGE, (pg - 1) * PAGE)
    cats = analysis.aggregate(svc.store, f, "category")
    cur = page["totals"][0]["currency"] if page["totals"] else svc.currency
    cats = [c for c in cats if c["currency"] == cur]
    top = max((c["sum_cents"] for c in cats), default=0) or 1
    keep = {k: q[k] for k in PARAMS if q.get(k)}

    def link(**over: Any) -> str:
        d = {**keep, **{k: v for k, v in over.items() if v not in (None, "")}}
        return "/expenses?" + urlencode(d)

    heads = []
    for col in SORTABLE:
        nxt = "asc" if sort == col and desc else "desc"
        mark = (" ▼" if desc else " ▲") if sort == col else ""
        heads.append({"col": col, "href": link(sort=col, order=nxt), "mark": mark, "right": col == "amount"})
    pages = max(1, -(-page["total"] // PAGE))
    people = sorted({k for g in svc.store.groups(True) for k, _ in svc.store.members(g["id"])})
    return {
        "rows": [
            {**r, "payer_name": insights.name_of(svc, r["payer"]), "amount": money(r["value"], r["currency"]), "short": r["id"][:8]}
            for r in page["rows"]
        ],
        "total": page["total"],
        "totals": [{"text": money(t["cents"], t["currency"]), "count": t["count"]} for t in page["totals"]],
        "cats": [{"key": c["key"], "text": money(c["sum_cents"], c["currency"]), "pct": max(1, round(100 * max(c["sum_cents"], 0) / top)), "n": c["count"]} for c in cats[:12]],
        "chart": month_chart(analysis.monthly_matrix(svc.store, f)),
        "heads": heads, "q": q, "page": pg, "pages": pages,
        "prev": link(page=pg - 1) if pg > 1 else "", "next": link(page=pg + 1) if pg < pages else "",
        "export": "/expenses/export.csv?" + urlencode(keep),
        "categories": sorted({c["key"] for c in analysis.aggregate(svc.store, analysis.Filters(), "category")}),
        "people": [(k, insights.name_of(svc, k)) for k in people],
        "sort": sort, "order": "desc" if desc else "asc",
    }  # fmt: skip


def stats_view(svc: ExpenseService, today: date | None = None) -> dict[str, Any]:
    """The stats page: the last 12 months (totals, categories, paid vs consumed, largest entries)."""
    today = today or svc.today()
    first = date(today.year - 1, today.month + 1, 1) if today.month < 12 else date(today.year, 1, 1)
    f = analysis.Filters(since=first.isoformat(), until=today.isoformat(), currency=svc.currency)
    cats = analysis.aggregate(svc.store, f, "category")
    total = sum(c["sum_cents"] for c in cats)
    count = sum(c["count"] for c in cats)
    series = analysis.monthly_matrix(svc.store, f)
    top = max((c["sum_cents"] for c in cats), default=0) or 1
    this_m = today.strftime("%Y-%m")
    prev_m = (date(today.year, today.month, 1) - timedelta(days=1)).strftime("%Y-%m")
    by_m = dict(series)
    mf = analysis.Filters(since=this_m + "-01", until=today.isoformat(), currency=svc.currency)
    mcats = analysis.aggregate(svc.store, mf, "category")
    delta = by_m.get(this_m, 0) - by_m.get(prev_m, 0)
    paid = analysis.paid_vs_consumed(svc.store, f)
    return {
        "year_total": money(total, svc.currency), "year_count": count,
        "month_avg": money(round(total / max(1, len(series))), svc.currency), "chart": month_chart(series),
        "cats": [{"key": c["key"], "text": money(c["sum_cents"], c["currency"]), "pct": round(c.get("share_pct", 0)), "bar": max(1, round(100 * max(c["sum_cents"], 0) / top))} for c in cats[:12]],
        "label": today.strftime("%B %Y"), "month_total": money(by_m.get(this_m, 0), svc.currency),
        "month_delta": ("+" if delta >= 0 else "-") + money(abs(delta), svc.currency),
        "month_cats": [{"key": c["key"], "text": money(c["sum_cents"], c["currency"])} for c in mcats[:6]],
        "paid": [{"name": insights.name_of(svc, r["member"]), "paid": money(r["paid_cents"], r["currency"]), "consumed": money(r["consumed_cents"], r["currency"]), "net": money(r["net_cents"], r["currency"])} for r in paid],
        "top": [{"date": r["date"], "description": r["description"], "category": r["category"], "amount": money(r["value"], r["currency"])} for r in analysis.top_expenses(svc.store, f, 10)],
    }  # fmt: skip


def export_csv(svc: ExpenseService, q: dict[str, str]) -> str:
    f = insights.make_filters(
        svc, group=q.get("group"), period=q.get("period"), category=q.get("category"), payer=q.get("payer"),
        text=q.get("q"), min_amount=q.get("min"), max_amount=q.get("max"), type=q.get("type"),
    )  # fmt: skip
    sort = q.get("sort") if q.get("sort") in SORTABLE else "date"
    desc = q.get("order", "desc") != "asc"
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(CSV_HEAD)
    offset = 0
    while offset < EXPORT_CAP:
        page = analysis.query_entries(svc.store, f, sort, desc, analysis.MAX_ROWS, offset)
        for r in page["rows"]:
            w.writerow([
                r["date"], _safe_cell(r["description"]), _safe_cell(r["category"]), r["type"],
                _safe_cell(insights.name_of(svc, r["payer"])), dec(r["value"]), r["currency"], r["group_id"], r["id"],
            ])  # fmt: skip
        offset += len(page["rows"])
        if not page["more"]:
            break
    return out.getvalue()


def register(app: Any, svc: ExpenseService) -> None:
    auth = Depends(app.state.require_auth)
    app.state.dashboard_ctx.expenses = svc

    def params(request: Request) -> dict[str, str]:
        return {k: v for k, v in request.query_params.items() if k in (*PARAMS, "page")}

    @app.get("/expenses", response_class=HTMLResponse, dependencies=[auth])
    async def expenses_page(request: Request) -> HTMLResponse:
        try:
            view = build_view(svc, params(request))
            error = ""
        except (ValueError, LookupError) as e:
            view = build_view(svc, {})
            error = str(e)
        view["error"] = error
        view["today"] = date.today().year
        return app.state.render(request, "expenses.html", d=view)

    @app.get("/expenses/stats", response_class=HTMLResponse, dependencies=[auth])
    async def expenses_stats(request: Request) -> HTMLResponse:
        return app.state.render(request, "expenses_stats.html", d=stats_view(svc))

    @app.get("/expenses/export.csv", dependencies=[auth])
    async def expenses_csv(request: Request) -> Response:
        try:
            body = export_csv(svc, params(request))
        except (ValueError, LookupError) as e:
            raise HTTPException(400, str(e)) from e
        return Response(
            body, media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="expenses.csv"', "Cache-Control": "no-store"},
        )  # fmt: skip
