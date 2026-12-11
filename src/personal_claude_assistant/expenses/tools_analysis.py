# ruff: noqa: E501
"""Cost-analysis MCP tools (read-only except `expense_set_category`/`expense_recategorize`): fixed queries, only the
requested rows or aggregates reach the model, capped at 50 rows with a "more" hint."""

from __future__ import annotations

from typing import Any

from claude_agent_sdk import tool

from . import analysis, insights
from .insights import MODEL_ROWS
from .service import ExpenseService
from .split import SplitError

ANALYSIS_NAMES = [
    f"mcp__expenses__{n}"
    for n in (
        "expenses_query expenses_breakdown expenses_top expenses_recurring expense_set_category "
        "expense_recategorize"
    ).split()
]
ANALYSIS_PROMPT = (
    " For cost analysis use expenses_query (filtered, sortable rows), expenses_breakdown (totals by "
    "category|month|payer|weekday|description, month-over-month, paid vs consumed), expenses_top (biggest "
    "expenses) and expenses_recurring (subscriptions/habits). Periods are text: '2025', 'last month', 'this "
    "year', 'jan-mar'. Default scope is every group incl. archived. Never ask for the raw ledger. Fix weak "
    "categories with expense_recategorize (preview first, then apply) or expense_set_category."
)


def _text(s: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": s}]}


def _filters(svc: ExpenseService, a: dict[str, Any], **extra: Any):
    return insights.make_filters(
        svc, group=a.get("group"), period=a.get("period"), since=a.get("since"), until=a.get("until"),
        category=a.get("category"), payer=a.get("payer"), member=a.get("member") or (True if a.get("mine") else None),
        text=a.get("text"), min_amount=a.get("min"), max_amount=a.get("max"), type=a.get("type"), **extra,
    )  # fmt: skip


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
        "Filtered, sorted expense rows (max 50 per call). Filters: period ('2025', 'last month', 'jan-mar') or "
        "since/until (YYYY-MM-DD), category, payer, text (words contained in the description), min/max amount, "
        "type (expense|income|transfer|any), group (default all incl. archived), member (amounts = that person's "
        "share; mine=true for the user). sort_by amount|date|category|description|payer, desc (default true), "
        "limit (<=50), offset.",
        {"type": "object", "properties": {**FILTER, "sort_by": S, "desc": {"type": "boolean"}, "limit": {"type": "integer"}, "offset": {"type": "integer"}}},
    )  # fmt: skip
    @guard
    async def expenses_query(a: dict[str, Any]) -> dict[str, Any]:
        page = analysis.query_entries(
            svc.store, _filters(svc, a), a.get("sort_by") or "date", a.get("desc", True) is not False,
            max(1, min(int(a.get("limit") or 20), MODEL_ROWS)), int(a.get("offset") or 0),
        )  # fmt: skip
        return _text(insights.entries_table(svc, page))

    @tool(
        "expenses_breakdown",
        "Totals grouped by: category|month|payer|weekday|description (normalised). metric sum|count|avg. Same "
        "filters as expenses_query. extra=month_over_month adds per-month change; extra=paid_vs_consumed shows "
        "per person what they paid vs their shares.",
        {"type": "object", "properties": {**FILTER, "by": S, "metric": S, "extra": S}},
    )  # fmt: skip
    @guard
    async def expenses_breakdown(a: dict[str, Any]) -> dict[str, Any]:
        f = _filters(svc, a)
        extra = (a.get("extra") or "").casefold()
        if extra == "month_over_month":
            return _text(insights.mom_table(analysis.month_over_month(svc.store, f)))
        if extra == "paid_vs_consumed":
            return _text(insights.persons_table(svc, analysis.paid_vs_consumed(svc.store, f)))
        metric = a.get("metric") or "sum"
        rows = analysis.aggregate(svc.store, f, a.get("by") or "category", metric)
        return _text(insights.aggregate_table(rows, metric))

    @tool(
        "expenses_top",
        "The n biggest expenses (default 10, max 50) in a period/filter.",
        {"type": "object", "properties": {**FILTER, "n": {"type": "integer"}}},
    )
    @guard
    async def expenses_top(a: dict[str, Any]) -> dict[str, Any]:
        n = max(1, min(int(a.get("n") or 10), MODEL_ROWS))
        page = analysis.query_entries(svc.store, _filters(svc, a), "amount", True, n)
        return _text(insights.entries_table(svc, page))

    @tool(
        "expenses_recurring",
        "Subscriptions/habits: descriptions that repeat (default >= 3 times) with cadence, average and total.",
        {"type": "object", "properties": {**FILTER, "min_count": {"type": "integer"}}},
    )
    @guard
    async def expenses_recurring(a: dict[str, Any]) -> dict[str, Any]:
        rows = analysis.recurring_like(svc.store, _filters(svc, a), int(a.get("min_count") or 3), MODEL_ROWS)
        return _text(insights.recurring_table(rows))

    @tool(
        "expense_set_category",
        "Set the category of one entry (id or prefix) or of every entry whose description contains `pattern` "
        "(optionally limited to entries now in `from_category`). A pattern only previews unless confirm=true. "
        "Kept in the history (expense_undo reverts one entry).",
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
        "Local keyword re-categorisation of entries stuck in 'other' (EN+DE rules, no model): preview counts by "
        "default; apply=true writes them (quietly, with history).",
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
        expenses_breakdown,
        expenses_top,
        expenses_recurring,
        expense_set_category,
        expense_recategorize,
    ]
