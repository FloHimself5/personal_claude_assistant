# ruff: noqa: E501
"""In-process MCP server "expenses": add/list/balance/settle/mark_paid/edit/delete/undo/query/trip/recurring.

Built per turn so `expense_add` can post the confirm card (Edit / Undo) to the chat it came from."""

from __future__ import annotations

import logging
from datetime import date
from typing import Any

from claude_agent_sdk import McpSdkServerConfig, create_sdk_mcp_server, tool

from ..core.interfaces import Card, CardButton, CardSection, Channel, OutgoingMessage
from ..core.notice import make_notice
from .service import ExpenseService, dec, money, parse_cents
from .split import SplitError
from .tools_analysis import ANALYSIS_NAMES, ANALYSIS_PROMPT, analysis_tools

log = logging.getLogger(__name__)

NAMES = [
    f"mcp__expenses__expense_{n}"
    for n in (
        "add list balance settle mark_paid edit delete undo query trip_start trip_end recurring_add "
        "recurring_list"
    ).split()
] + ANALYSIS_NAMES
EXPENSES_PROMPT = (
    "Shared expenses (Tricount-style ledger, integer cents): when the user says they paid something "
    '("I paid 42.50 for groceries, 50/50", "ich hab 12 für Pizza bezahlt") call expense_add with text = their '
    "sentence unchanged (parsed locally); only pass structured fields (description, amount, split, ...) when "
    "the sentence is odd. If the result says the category is unsure, pick one and call expense_edit. Never "
    "ask for confirmation first: the entry is saved and a card with Edit/Undo is shown. For balances/settling "
    'use expense_balance/expense_settle/expense_mark_paid; for "how much did we spend on X" use '
    "expense_query (aggregates only). Never request the raw ledger. split: {mode: equal|shares|percent|"
    "amounts|mixed, ...} or text like '60/40', 'only me'."
) + ANALYSIS_PROMPT


def _text(s: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": s}]}


def entry_card(svc: ExpenseService, e: dict[str, Any], title: str = "") -> tuple[str, Card]:
    cur = e["currency"]
    g = svc.group(e["group_id"])
    lines = [f"{svc.display(e['group_id'], m)}: {money(c, cur)}" for m, c in e["allocations"].items()]
    who = "You paid" if e["payer"] == svc.me else f"{svc.display(e['group_id'], e['payer'])} paid"
    text = f"💶 {e['description']} {money(e['amount_cents'], cur)}"
    short = e["id"][:8]
    card = Card(
        title=title or text,
        subtitle=f"{g['name']} · {who} · {e['date']} · {e['category']}",
        accent="ok",
        sections=[CardSection("Split", lines)] if lines else [],
        buttons=[
            CardButton("Edit", f"say:Change expense {short}: "),
            CardButton("Undo", f"say:/money undo {short}"),
        ],
        footer="Saved",
    )
    return text + f" ({who.lower()}, saved)", card


async def post_entry_card(
    channel: Channel | None, chat_id: str, svc: ExpenseService, e: dict[str, Any]
) -> None:
    if channel is None or not chat_id:
        return
    text, card = entry_card(svc, e)
    try:
        await channel.send(
            OutgoingMessage(
                chat_id, text, card=card, importance="low", notice=make_notice("nudge", open="money")
            )
        )
    except Exception:  # noqa: BLE001 - a card is a bonus
        log.exception("could not post the expense card")


def _split_arg(svc: ExpenseService, raw: Any, group_hint: str | None) -> dict | None:
    """The tool's split: an engine dict, or a short text ("60/40", "only me")."""
    if not raw:
        return None
    if isinstance(raw, dict):
        return raw
    from .parser import Parsed, _parse_split

    p = Parsed(0, None, "", split=_parse_split(str(raw)))
    gid = svc.group(group_hint)["id"] if group_hint else svc.active_trip() and svc.active_trip()["id"]  # type: ignore[index]
    return svc.spec_from_parsed(p, gid or svc.group()["id"], svc.me)


def create_expenses_server(
    svc: ExpenseService, channel: Channel | None = None, chat_id: str = ""
) -> tuple[McpSdkServerConfig, list[str]]:
    S = {"type": "string"}
    N = {"type": "number"}
    SPLIT = {"description": "engine dict or text such as '60/40' or 'only me'"}

    def guard(fn):
        async def wrapper(a: dict[str, Any]) -> dict[str, Any]:
            try:
                return await fn(a)
            except (ValueError, LookupError, SplitError, KeyError) as e:
                return _text(f"Error: {e}")

        wrapper.__name__ = fn.__name__
        return wrapper

    @tool(
        "expense_add",
        "Save a shared expense. Preferred: text = the user's sentence (EN/DE, parsed locally). Otherwise "
        "description + amount (decimal, e.g. 42.5) with optional payer (default the user), split, category, "
        "date (YYYY-MM-DD), currency, group, type (expense|income; refunds are income), source "
        "(chat|receipt|kitchen|tile). Goes to the active trip when one runs. Saves at once and shows a card.",
        {
            "type": "object",
            "properties": {
                "text": S, "description": S, "amount": N, "payer": S, "split": SPLIT, "category": S,
                "date": S, "currency": S, "group": S, "type": S, "source": S, "uuid": S,
            },
        },
    )  # fmt: skip
    async def expense_add(a: dict[str, Any]) -> dict[str, Any]:
        try:
            src = a.get("source") if a.get("source") in ("chat", "receipt", "kitchen", "tile") else "chat"
            common = {"source": src, "uuid_": a.get("uuid")}
            e = None
            if a.get("text") and not a.get("amount"):
                e = svc.add_from_text(str(a["text"]), group=a.get("group"), **common)
                if e is None:
                    return _text(
                        "Could not parse that sentence locally; call again with description and amount."
                    )
            else:
                if not a.get("description") or a.get("amount") is None:
                    return _text("Error: need text, or description and amount")
                day = a.get("date")
                e = svc.add(
                    str(a["description"]), parse_cents(a["amount"]), group=a.get("group"), day=day,
                    category=a.get("category"), type=a.get("type") or "expense", payer=a.get("payer"),
                    currency=a.get("currency"), split_spec=_split_arg(svc, a.get("split"), a.get("group")), **common,
                )  # fmt: skip
        except (ValueError, LookupError, SplitError) as ex:
            return _text(f"Error: {ex}")
        if not e.get("duplicate"):
            await post_entry_card(channel, chat_id, svc, e)
        note = "" if e.get("category_sure", True) else " Category unsure: set one with expense_edit."
        return _text(f"{'Already saved' if e.get('duplicate') else 'Saved'}: {svc.describe(e)}.{note}")

    @tool(
        "expense_list",
        "The last expenses (default 10, max 30) of a group, with ids.",
        {"type": "object", "properties": {"group": S, "limit": {"type": "integer"}}},
    )
    @guard
    async def expense_list(a: dict[str, Any]) -> dict[str, Any]:
        return _text(svc.recent_text(a.get("group"), max(1, min(int(a.get("limit") or 10), 30))))

    @tool(
        "expense_balance",
        "Who owes whom (balances and the minimal transfers) in a group (default household).",
        {"type": "object", "properties": {"group": S}},
    )
    @guard
    async def expense_balance(a: dict[str, Any]) -> dict[str, Any]:
        return _text(svc.balance_text(a.get("group")))

    @tool(
        "expense_settle",
        "The fewest transfers that settle a group (exact for up to 10 members). Does not record anything.",
        {"type": "object", "properties": {"group": S}},
    )
    @guard
    async def expense_settle(a: dict[str, Any]) -> dict[str, Any]:
        return _text(svc.balance_text(a.get("group")))

    @tool(
        "expense_mark_paid",
        "Record that a transfer happened (settle-up): payer paid receiver; amount defaults to what the "
        "plan says. payer defaults to the user.",
        {
            "type": "object",
            "properties": {"payer": S, "receiver": S, "amount": N, "group": S},
            "required": ["receiver"],
        },
    )
    @guard
    async def expense_mark_paid(a: dict[str, Any]) -> dict[str, Any]:
        cents = parse_cents(a["amount"]) if a.get("amount") is not None else None
        e = svc.mark_paid(a.get("payer"), a["receiver"], cents, a.get("group"))
        return _text(f"Recorded: {svc.describe(e)}\n{svc.balance_text(e['group_id'])}")

    @tool(
        "expense_edit",
        "Change an expense by id (or id prefix): description, category, amount, date, payer, split, currency, type.",
        {
            "type": "object",
            "properties": {
                "id": S, "description": S, "category": S, "amount": N, "date": S, "payer": S, "split": SPLIT,
                "currency": S, "type": S,
            },
            "required": ["id"],
        },
    )  # fmt: skip
    @guard
    async def expense_edit(a: dict[str, Any]) -> dict[str, Any]:
        cur = svc.get(str(a["id"]))
        f: dict[str, Any] = {k: a.get(k) for k in ("description", "category", "payer", "currency", "type")}
        f["day"] = a.get("date")
        if a.get("amount") is not None:
            f["amount_cents"] = parse_cents(a["amount"])
        f["split_spec"] = _split_arg(svc, a.get("split"), cur["group_id"])
        e = svc.edit(str(a["id"]), **f)
        return _text(f"Updated: {svc.describe(e)}")

    @tool(
        "expense_delete",
        "Delete an expense by id for everyone (kept in the history; expense_undo brings it back).",
        {"type": "object", "properties": {"id": S}, "required": ["id"]},
    )
    @guard
    async def expense_delete(a: dict[str, Any]) -> dict[str, Any]:
        return _text(f"Deleted: {svc.describe(svc.delete(str(a['id'])))}")

    @tool(
        "expense_undo",
        "Undo the last step on an expense (an add, edit or delete); without id: the user's latest entry.",
        {"type": "object", "properties": {"id": S}},
    )
    @guard
    async def expense_undo(a: dict[str, Any]) -> dict[str, Any]:
        ref = a.get("id")
        if not ref:
            last = svc.last_entry()
            if last is None:
                return _text("Nothing to undo.")
            ref = last["id"]
        return _text(f"Undone: {svc.describe(svc.undo(str(ref)))}")

    @tool(
        "expense_query",
        "Answer 'how much did we spend ...': fixed aggregates only (sum + count). by = category|period|payer|"
        "group; period = day|week|month|year (with by=period); filters since/until (YYYY-MM-DD), category, "
        "payer, group. 'mine=true' adds the user's own share of the total.",
        {
            "type": "object",
            "properties": {
                "by": S, "period": S, "since": S, "until": S, "category": S, "payer": S, "group": S,
                "mine": {"type": "boolean"},
            },
        },
    )  # fmt: skip
    @guard
    async def expense_query(a: dict[str, Any]) -> dict[str, Any]:
        by = a.get("by") or "category"
        rows = svc.query(
            by, bucket=a.get("period") or "month", since=a.get("since"), until=a.get("until"),
            category=a.get("category"), payer=a.get("payer"), group=a.get("group"),
        )  # fmt: skip
        if not rows:
            return _text("No matching expenses.")
        lines = [f"{r['key'] or '-'}: {money(r['total_cents'], r['currency'])} ({r['count']}x)" for r in rows]
        if a.get("mine"):
            gid = svc.group(a["group"])["id"] if a.get("group") else None
            mine = svc.store.my_share(svc.me, gid, a.get("since") or "", a.get("until") or "")
            lines.append(f"Your share: {money(mine)}")
        return _text("\n".join(lines))

    @tool(
        "expense_trip_start",
        "Start trip mode: a new group; chat entries go to it until it ends. name, optional currency (default "
        "EUR), until (YYYY-MM-DD), guests (names of people without Jarvis).",
        {
            "type": "object",
            "properties": {"name": S, "currency": S, "until": S, "guests": {"type": "array", "items": S}},
            "required": ["name"],
        },
    )
    @guard
    async def expense_trip_start(a: dict[str, Any]) -> dict[str, Any]:
        g = svc.trip_start(a["name"], a.get("currency"), a.get("until"), a.get("guests"))
        return _text(
            f"Trip '{g['name']}' started ({g['default_currency']}{', until ' + g['end'] if g['end'] else ''})."
        )

    @tool(
        "expense_trip_end",
        "End trip mode (the active trip, or by name); later entries go back to the household.",
        {"type": "object", "properties": {"name": S}},
    )
    @guard
    async def expense_trip_end(a: dict[str, Any]) -> dict[str, Any]:
        g = svc.trip_end(a.get("name"))
        return _text(f"Trip '{g['name']}' ended.\n{svc.balance_text(g['id'])}")

    @tool(
        "expense_recurring_add",
        "Add a recurring shared cost, booked monthly on day N: description, amount, day, optional payer, "
        "split, category, group.",
        {
            "type": "object",
            "properties": {"description": S, "amount": N, "day": {"type": "integer"}, "payer": S, "split": SPLIT, "category": S, "group": S},
            "required": ["description", "amount", "day"],
        },
    )  # fmt: skip
    @guard
    async def expense_recurring_add(a: dict[str, Any]) -> dict[str, Any]:
        rid = svc.add_recurring(
            a["description"], parse_cents(a["amount"]), int(a["day"]), payer=a.get("payer"), group=a.get("group"),
            split_spec=_split_arg(svc, a.get("split"), a.get("group")), category=a.get("category"),
        )  # fmt: skip
        svc.materialise()
        return _text(
            f"Recurring #{rid} saved: {a['description']} {a['amount']} on day {a['day']} each month."
        )

    @tool("expense_recurring_list", "The recurring shared costs.", {"type": "object", "properties": {}})
    @guard
    async def expense_recurring_list(a: dict[str, Any]) -> dict[str, Any]:
        rows = svc.store.recurring()
        return _text(
            "\n".join(
                f"#{r['id']} {r['description']} {money(r['amount_cents'], r['currency'])} day {r['day']} ({r['group_id']})"
                for r in rows
            )
            or "No recurring costs."
        )

    tools = [
        expense_add, expense_list, expense_balance, expense_settle, expense_mark_paid, expense_edit,
        expense_delete, expense_undo, expense_query, expense_trip_start, expense_trip_end,
        expense_recurring_add, expense_recurring_list, *analysis_tools(svc),
    ]  # fmt: skip
    return create_sdk_mcp_server(name="expenses", tools=tools), list(NAMES)


__all__ = ["EXPENSES_PROMPT", "create_expenses_server", "date", "dec"]
