# ruff: noqa: E501
"""Cost-analysis MCP tools (read-only except `expense_set_category`/`expense_recategorize`): fixed queries, only the
requested rows or aggregates reach the model, capped at 50 rows with a "more" hint."""

from __future__ import annotations

from typing import Any

from claude_agent_sdk import tool

from . import analysis, insights
from .insights import MODEL_ROWS
from .service import ExpenseService, money
from .split import SplitError

ANALYSIS_NAMES = [
    f"mcp__expenses__{n}" for n in ("expenses_query expense_set_category expense_recategorize").split()
]


def _text(s: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": s}]}


def _filters(svc: ExpenseService, a: dict[str, Any], **extra: Any):
    return insights.make_filters(
        svc, group=a.get("group"), period=a.get("period"), since=a.get("since"), until=a.get("until"),
        category=a.get("category"), payer=a.get("payer"), member=a.get("member") or (True if a.get("mine") else None),
        text=a.get("text"), min_amount=a.get("min"), max_amount=a.get("max"), type=a.get("type"), **extra,
    )  # fmt: skip


def _summary(svc: ExpenseService, a: dict[str, Any]) -> str:
    rows = svc.query(
        a.get("by") or "category", bucket=a.get("bucket") or "month", since=a.get("since"), until=a.get("until"),
        category=a.get("category"), payer=a.get("payer"), group=a.get("group"),
    )  # fmt: skip
    if not rows:
        return "No matching expenses."
    lines = [f"{r['key'] or '-'}: {money(r['total_cents'], r['currency'])} ({r['count']}x)" for r in rows]
    if a.get("mine"):
        gid = svc.group(a["group"])["id"] if a.get("group") else None
        lines.append(
            f"Your share: {money(svc.store.my_share(svc.me, gid, a.get('since') or '', a.get('until') or ''))}"
        )
    return "\n".join(lines)


def analysis_tools(svc: ExpenseService) -> list[Any]:
    S = {"type": "string"}
    N = {"type": "number"}
    FILTER = {
        "group": S, "period": S, "since": S, "until": S, "category": S, "payer": S, "member": S,
        "mine": {"type": "boolean"}, "text": S, "min": N, "max": N, "type": S,
    }  # fmt: skip

    def guard(fn):
        async def wrapper(a: dict[str, Any]) -> dict[str, Any]:
            try:
                return await fn(a)
            except (ValueError, LookupError, SplitError, KeyError) as e:
                return _text(f"Error: {e}")

        wrapper.__name__ = fn.__name__
        return wrapper

    @tool(
        "expenses_query",
        "Cost analysis, the one read tool. view picks the mode: rows (default; filtered, sorted rows, max 50) | "
        "top (biggest expenses, limit default 10) | recent (last entries with ids, limit default 10, max 30; "
        "group) | breakdown (totals by=category|month|payer|weekday|description, metric=sum|count|avg, "
        "extra=month_over_month|paid_vs_consumed) | summary ('how much on X': sum+count by=category|period|"
        "payer|group, bucket=day|week|month|year for by=period; mine=true adds the user's share) | recurring "
        "(repeating descriptions >= min_count, default 3, with cadence and totals). Filters for rows/top/"
        "breakdown/recurring: period as text ('2025', 'last month', 'jan-mar') or since/until YYYY-MM-DD, "
        "category, payer, text (in description), min/max, type expense|income|transfer|any, group (default all "
        "incl. archived), member or mine=true (amounts = that share). rows only: sort_by amount|date|category|"
        "description|payer, desc, limit, offset. Never ask for the raw ledger.",
        {"type": "object", "properties": {
            **FILTER, "view": S, "sort_by": S, "desc": {"type": "boolean"}, "limit": {"type": "integer"},
            "offset": {"type": "integer"}, "by": S, "metric": S, "extra": S, "bucket": S, "min_count": {"type": "integer"},
        }},
    )  # fmt: skip
    @guard
    async def expenses_query(a: dict[str, Any]) -> dict[str, Any]:
        view = (a.get("view") or "rows").casefold()
        if view == "recent":
            return _text(svc.recent_text(a.get("group"), max(1, min(int(a.get("limit") or 10), 30))))
        if view == "summary":
            return _text(_summary(svc, a))
        f = _filters(svc, a)
        if view == "rows":
            page = analysis.query_entries(
                svc.store, f, a.get("sort_by") or "date", a.get("desc", True) is not False,
                max(1, min(int(a.get("limit") or 20), MODEL_ROWS)), int(a.get("offset") or 0),
            )  # fmt: skip
            return _text(insights.entries_table(svc, page))
        if view == "top":
            n = max(1, min(int(a.get("limit") or 10), MODEL_ROWS))
            return _text(insights.entries_table(svc, analysis.query_entries(svc.store, f, "amount", True, n)))
        if view == "recurring":
            rows = analysis.recurring_like(svc.store, f, int(a.get("min_count") or 3), MODEL_ROWS)
            return _text(insights.recurring_table(rows))
        if view != "breakdown":
            raise ValueError(f"unknown view '{view}'")
        extra = (a.get("extra") or "").casefold()
        if extra == "month_over_month":
            return _text(insights.mom_table(analysis.month_over_month(svc.store, f)))
        if extra == "paid_vs_consumed":
            return _text(insights.persons_table(svc, analysis.paid_vs_consumed(svc.store, f)))
        metric = a.get("metric") or "sum"
        rows = analysis.aggregate(svc.store, f, a.get("by") or "category", metric)
        return _text(insights.aggregate_table(rows, metric))

    @tool(
        "expense_set_category",
        "Set the category of one entry (id) or of all entries whose description contains `pattern` (optional "
        "from_category). A pattern previews unless confirm=true.",
        {"type": "object", "properties": {"id": S, "pattern": S, "category": S, "from_category": S, "group": S, "confirm": {"type": "boolean"}}, "required": ["category"]},
    )  # fmt: skip
    @guard
    async def expense_set_category(a: dict[str, Any]) -> dict[str, Any]:
        cat = str(a["category"])
        if a.get("id"):
            n = insights.set_category(svc, [str(a["id"])], cat)
            return _text(f"Category set on {n} entry.")
        if not a.get("pattern"):
            return _text("Error: give an id or a pattern")
        rows = insights.find_entries(svc, str(a["pattern"]), a.get("group"), a.get("from_category") or "")
        if not a.get("confirm"):
            return _text(
                f"{len(rows)} entr{'y' if len(rows) == 1 else 'ies'} would become '{cat}'. Call again with confirm=true to apply."
            )
        n = insights.set_category(svc, [r["id"] for r in rows], cat)
        return _text(f"Category '{cat}' set on {n} entr{'y' if n == 1 else 'ies'}.")

    @tool(
        "expense_recategorize",
        "Re-categorise entries stuck in 'other' by local keyword rules: preview, apply=true writes.",
        {"type": "object", "properties": {"group": S, "apply": {"type": "boolean"}}},
    )
    @guard
    async def expense_recategorize(a: dict[str, Any]) -> dict[str, Any]:
        plan = insights.recategorize_plan(svc, a.get("group"))
        if a.get("apply"):
            insights.apply_recategorize(svc, plan)
        return _text(insights.recat_summary(plan, bool(a.get("apply"))))

    return [
        expenses_query,
        expense_set_category,
        expense_recategorize,
    ]
