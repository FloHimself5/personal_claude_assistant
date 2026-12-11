# ruff: noqa: E501
"""`/money`: balance + last 10, `settle`, `list`, `add <sentence>`, `undo [id]`, `paid <name> [amount]`,
`export`, `import`. Direct (no model turn)."""

from __future__ import annotations

from typing import Any

from .service import ExpenseService, parse_cents
from .split import SplitError

USAGE = (
    "/money - balance and last 10 · /money settle · /money list [n] · /money add <I paid 12 for pizza, 50/50> · "
    "/money undo [id] · /money paid <name> [amount] · /money export · /money import"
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
