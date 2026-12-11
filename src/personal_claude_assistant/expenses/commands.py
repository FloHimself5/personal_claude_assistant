# ruff: noqa: E501
"""`/money`: balance + last 10, `settle`, `list`, `add <sentence>`, `undo [id]`, `paid <name> [amount]`,
`export`, `import`, and analysis: `top [n] [period]`, `by category|month|person [period]`, `find <text>`,
`recurring`, `recategorize [apply]`. Direct (no model turn)."""

from __future__ import annotations

from typing import Any

from . import analysis, insights
from .service import ExpenseService, parse_cents
from .split import SplitError

USAGE = (
    "/money - balance and last 10 · /money settle · /money list [n] · /money add <I paid 12 for pizza, 50/50> · "
    "/money undo [id] · /money paid <name> [amount] · /money export · /money import\n"
    "Analysis: /money top [n] [period] · /money by category|month|person [period] · /money find <text> · "
    "/money recurring · /money recategorize [apply]  (period: 2025, last month, this year, jan-mar)"
)


def run_money(svc: ExpenseService, arg: str) -> str:
    sub, _, rest = arg.strip().partition(" ")
    sub, rest = sub.casefold(), rest.strip()
    try:
        if sub in ("", "balance"):
            return f"{svc.balance_text()}\n\nLast 10:\n{svc.recent_text()}"
        if sub == "settle":
            return svc.balance_text()
        if sub == "list":
            return svc.recent_text(None, max(1, min(int(rest or 10), 30)))
        if sub == "add":
            e = svc.add_from_text(rest)
            return (
                f"Saved: {svc.describe(e)}"
                if e
                else "I could not read that. Try: /money add I paid 12 for pizza, 50/50"
            )
        if sub == "undo":
            ref = rest or (svc.last_entry() or {}).get("id")
            return f"Undone: {svc.describe(svc.undo(ref))}" if ref else "Nothing to undo."
        if sub == "paid":
            who, _, amt = rest.partition(" ")
            if not who:
                return "Usage: /money paid <name> [amount]"
            e = svc.mark_paid(None, who, parse_cents(amt) if amt.strip() else None)
            return f"Recorded: {svc.describe(e)}\n{svc.balance_text(e['group_id'])}"
        if sub == "export":
            paths = svc.export_csv(rest or None)
            return "Exported:\n" + "\n".join(str(p) for p in paths)
        if sub == "top":
            n_txt, _, period = rest.partition(" ")
            n, period = (int(n_txt), period) if n_txt.isdigit() else (10, rest)
            f = insights.make_filters(svc, period=period.strip() or None)
            page = analysis.query_entries(svc.store, f, "amount", True, max(1, min(n, 30)))
            return insights.entries_table(svc, page)
        if sub == "by":
            what, _, period = rest.partition(" ")
            what = what.casefold()
            f = insights.make_filters(svc, period=period.strip() or None)
            if what in ("person", "people", "payer"):
                return insights.persons_table(svc, analysis.paid_vs_consumed(svc.store, f))
            if what in ("month", "months"):
                return insights.mom_table(analysis.month_over_month(svc.store, f))
            if what in ("category", "categories", "weekday", "description"):
                by = "category" if what.startswith("categor") else what
                return insights.aggregate_table(analysis.aggregate(svc.store, f, by))
            return "Usage: /money by category|month|person [period]"
        if sub in ("find", "search"):
            if not rest:
                return "Usage: /money find <text>"
            f = insights.make_filters(svc, text=rest)
            return insights.entries_table(svc, analysis.query_entries(svc.store, f, "date", True, 20))
        if sub in ("recurring", "subscriptions"):
            f = insights.make_filters(svc, period=rest or None)
            return insights.recurring_table(analysis.recurring_like(svc.store, f))
        if sub in ("recategorize", "recategorise"):
            plan = insights.recategorize_plan(svc)
            apply = rest.casefold() == "apply"
            if apply:
                insights.apply_recategorize(svc, plan)
            return insights.recat_summary(plan, apply)
        if sub == "import":
            from .importers import HELP_TEXT

            return HELP_TEXT
    except (ValueError, LookupError, SplitError) as e:
        return f"Error: {e}"
    return USAGE


def money_command(svc: ExpenseService) -> Any:
    async def handler(_msg: Any, arg: str) -> str:
        return run_money(svc, arg)

    return handler
