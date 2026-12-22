# ruff: noqa: E501
"""The contracts feature: subscriptions and contracts with notice deadlines.

Chat tools ("what do I pay for?"), confirm cards for suggestions (recurring expenses, contract letters),
notice reminders (30 and 7 days ahead; quiet hours and tiers via notify), action-inbox items and
`/api/v1/contracts*`. No `from __future__ import annotations`: FastAPI reads the runtime ``Authed`` annotation."""

import logging
import mimetypes
from datetime import datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse

from ..config import ContractsConfig
from ..core.feature import ApiDeps, BackgroundTask, ChatRef, Feature, FeatureContext, McpServer

log = logging.getLogger("assistant")

ADD, DISMISS = "contracts.add", "contracts.dismiss"
NAMES = [
    f"mcp__contracts__{n}"
    for n in (
        "contracts_overview",
        "contracts_upcoming",
        "contracts_add",
        "contracts_update",
        "contracts_remove",
    )
]
PROMPT = (
    'Subscriptions and contracts: contracts_overview answers "what do I pay for?" (list, totals per month and '
    "year and category); contracts_upcoming lists the notice deadlines; contracts_add / contracts_update / "
    "contracts_remove (ask first) change the list. contracts_suggest posts confirm cards for candidates found "
    "in recurring expenses and contract letters: never add a suggestion without the user's tap."
)


def _text(s: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": s}]}


def suggestion_card(s: dict[str, Any]) -> tuple[str, Any]:
    from ..core.interfaces import Card, CardSection

    lines = [
        f"Amount: {s['amount_cents'] / 100:.2f} {s['currency']} {s['interval']}",
        f"Category: {s['category']}",
        *([f"Since: {s['start']}"] if s.get("start") else []),
        *([f"Minimum term: {s['min_term']}"] if s.get("min_term") else []),
        *([f"Notice: {s['notice']}"] if s.get("notice") else []),
    ]
    footer = "Add to subscriptions and contracts?"
    card = Card(
        title=s["name"], subtitle=s["text"], accent="attention", sections=[CardSection("Details", lines)],
        footer=footer,
    )  # fmt: skip
    return f"{s['text']}\n" + "\n".join(f"• {x}" for x in lines) + f"\n{footer}", card


def run_choice(svc: Any, kind: str, p: dict[str, Any]) -> str:
    key = str(p.get("key") or "")
    try:
        if kind == DISMISS:
            svc.dismiss(key)
            return "Okay, I will not suggest that again."
        c = svc.accept(key)
    except LookupError as e:
        return str(e)
    except ValueError as e:
        return f"Could not add it: {e}"
    return f"Added #{c.id} {c.name} ({c.amount_cents / 100:.2f} {c.currency} {c.interval})."


def create_contracts_server(svc: Any) -> McpServer:
    from claude_agent_sdk import create_sdk_mcp_server, tool

    S, I, N = {"type": "string"}, {"type": "integer"}, {"type": "number"}  # noqa: E741
    fields = {
        "name": S, "provider": S, "category": S, "amount": N, "currency": S,
        "interval": {"type": "string", "enum": ["weekly", "monthly", "quarterly", "yearly"]},
        "start": S, "min_term": S, "notice": S, "end_of_month": {"type": "boolean"},
        "renewal": {"type": "string", "enum": ["none", "monthly", "yearly"]}, "note": S,
        "intent": {"type": "string", "enum": ["keep", "cancel", "unused"]},
    }  # fmt: skip

    def guarded(fn: Any) -> Any:
        async def run(a: dict[str, Any]) -> dict[str, Any]:
            try:
                return _text(fn(a))
            except (LookupError, ValueError) as e:
                return _text(f"Error: {e}")

        return run

    @tool(
        "contracts_overview",
        "What the user pays regularly: every subscription/contract with amount and next notice date, then the "
        "total per month and year and by category.",
        {"type": "object", "properties": {}},
    )
    async def overview(a: dict[str, Any]) -> dict[str, Any]:
        return _text(svc.overview_text())

    @tool(
        "contracts_upcoming",
        "Notice deadlines coming up within `days` (default 90): cancel by <date> to leave at <end>.",
        {"type": "object", "properties": {"days": I}},
    )
    async def upcoming(a: dict[str, Any]) -> dict[str, Any]:
        rows = svc.upcoming(int(a.get("days") or 90))
        if not rows:
            return _text("No notice deadlines coming up.")
        return _text(
            "\n".join(
                f"#{v['id']} {v['name']}: cancel by {v['notice_by']} ({v['days_left']} days) to leave at {v['end']}"
                for v in rows
            )
        )

    @tool(
        "contracts_add",
        "Save a subscription or contract the user named (amount per `interval`, `start` YYYY-MM-DD, `min_term` "
        "and `notice` like '12 months' / '3 months', `renewal` after the minimum term).",
        {"type": "object", "properties": fields, "required": ["name"]},
    )
    @guarded
    def add(a: dict[str, Any]) -> str:
        c = svc.add({**a, "source": "manual"})
        return f"Saved #{c.id} {c.name}: {svc.look(c)}"

    @tool(
        "contracts_update",
        "Change a saved contract by `id` (any field of contracts_add); `cancelled` true = notice given for the "
        "current term end, false = undo; `active` false = ended/hidden. When the user says they want to cancel a "
        "contract (or never use it), set `intent` to cancel (or unused): Jarvis then offers a cancellation "
        "letter shortly before the notice deadline; keep = back to normal.",
        {
            "type": "object",
            "properties": {
                **fields,
                "id": I,
                "cancelled": {"type": "boolean"},
                "active": {"type": "boolean"},
            },
            "required": ["id"],
        },
    )
    @guarded
    def update(a: dict[str, Any]) -> str:
        cid = int(a["id"])
        data = {k: v for k, v in a.items() if k not in ("id", "cancelled")}
        if data:
            svc.update(cid, data)
        if "cancelled" in a:
            svc.cancel(cid, undo=not a["cancelled"])
        return f"Updated #{cid}: {svc.view(svc.get(cid))}"

    @tool(
        "contracts_remove",
        "Delete a saved contract by `id` (ask the user first).",
        {"type": "object", "properties": {"id": I}, "required": ["id"]},
    )
    @guarded
    def remove(a: dict[str, Any]) -> str:
        svc.remove(int(a["id"]))
        return "Removed."

    server = create_sdk_mcp_server(name="contracts", tools=[overview, upcoming, add, update, remove])
    return server, list(NAMES)


def contracts_db(ctx: Any) -> Any:
    """``contracts.db`` of the share point when this instance is a member, else its own."""
    own = ctx.data_dir / "contracts.db"
    settings = getattr(ctx, "settings", None)
    if settings is None or not settings.instance.managed:
        return own
    from ..instances.shared import shared_dir

    shared = shared_dir("contracts", settings.base_dir.name)
    return shared / "contracts.db" if shared else own


class ContractsFeature(Feature):
    name = "contracts"
    config_model = ContractsConfig
    config_section = "contracts"
    app_capability = "contracts"
    after = ("expenses", "paperwork")
    share_point = "contracts"

    def __init__(self) -> None:
        self.svc: Any = None
        self.channels: dict[str, Any] = {}

    def build(self, ctx: FeatureContext, cfg: ContractsConfig) -> Any:
        from ..core.actions import register_action
        from .service import ContractService
        from .store import ContractStore

        notify = ctx.notify
        expenses, paperwork = ctx.get("expenses"), ctx.get("paperwork")

        async def post(text: str, lead: int, title: str) -> None:
            if notify is None:
                return
            kind, tier = ("time_critical", None) if lead <= 7 else ("nudge", "for_you")
            await notify.send(text, None, kind=kind, tier=tier, open="money", title=title, must_deliver=True)

        recurring = letters = None
        if expenses is not None:
            from ..expenses import analysis

            def recurring(min_count: int) -> list[dict[str, Any]]:
                since = (datetime.now(ctx.tz) - timedelta(days=548)).date().isoformat()
                return analysis.recurring_like(expenses.store, analysis.Filters(since=since), min_count)

        if paperwork is not None:

            def letters() -> list[Any]:
                return paperwork.store.letters()

        self.channels = ctx.channels
        self.svc = ContractService(
            ContractStore(contracts_db(ctx)), post, lambda: datetime.now(ctx.tz),
            cfg.hour, tuple(cfg.lead_days), recurring, letters, cfg.min_expense_count,
        )  # fmt: skip
        for kind in (ADD, DISMISS):
            register_action(kind, self._handler(kind))
        if paperwork is not None:
            from ..core.notice import stored_language
            from .automations import register as register_automations

            def language() -> str:
                return stored_language() or ctx.settings.notifications.language

            register_automations(self.svc, paperwork, language)
        return self.svc

    def prompt(self) -> str:
        return PROMPT

    def mcp_servers(self) -> dict[str, McpServer]:
        return {"contracts": create_contracts_server(self.svc)} if self.svc else {}

    def background(self) -> list[BackgroundTask]:
        return [self.svc.run] if self.svc else []

    def inbox_items(self) -> list[dict[str, Any]]:
        return self.svc.inbox_items() if self.svc else []

    def _handler(self, kind: str) -> Any:
        async def run(p: dict[str, Any]) -> None:
            text = run_choice(self.svc, kind, p)
            ch = self.channels.get(str(p.get("channel") or ""))
            if ch is not None and p.get("chat_id"):
                from ..core.interfaces import OutgoingMessage

                await ch.send(OutgoingMessage(str(p["chat_id"]), text))

        return run

    async def show(self, chat: ChatRef, limit: int = 3) -> str:
        from ..core.actions import durable_choices
        from ..core.interfaces import send_with_actions
        from ..core.notice import make_notice

        found = self.svc.suggestions()[:limit]
        if not found:
            return "No new subscription or contract candidates."
        channel = self.channels.get(chat.channel)
        for s in found:
            text, card = suggestion_card(s)
            if channel is None or not chat.chat_id:
                return text
            where = {"channel": chat.channel, "chat_id": chat.chat_id, "key": s["key"]}
            actions = durable_choices({"Add": (ADD, where), "Not now": (DISMISS, where)})
            await send_with_actions(
                channel, chat.chat_id, text, actions, card=card, once=True,
                notice=make_notice("needs_you", open="money"),
            )  # fmt: skip
        return f"{len(found)} confirm card(s) shown; nothing is added before the user taps Add."

    def turn_servers(self, chat: ChatRef) -> dict[str, McpServer]:
        if self.svc is None:
            return {}
        from claude_agent_sdk import create_sdk_mcp_server, tool

        async def suggest(args: dict[str, Any]) -> dict[str, Any]:
            return _text(await self.show(chat))

        t = tool(
            "contracts_suggest",
            "Post confirm cards (Add / Not now) for subscription and contract candidates found in recurring "
            "expenses and filed contract letters.",
            {"type": "object", "properties": {}},
        )(suggest)
        return {
            "contracts_chat": (
                create_sdk_mcp_server(name="contracts_chat", tools=[t]),
                ["mcp__contracts_chat__contracts_suggest"],
            )
        }

    # -- phone API ------------------------------------------------------------------------------
    def api_routes(self, router: APIRouter, deps: ApiDeps) -> None:
        from ..app_api.api import SMALL_BODY, read_json
        from .service import ContractError

        Authed = Annotated[Any, Depends(deps.auth)]
        svc = self.svc

        def errors(fn: Any) -> Any:
            try:
                return fn()
            except LookupError as e:
                raise HTTPException(404, str(e)) from None
            except ContractError as e:
                raise HTTPException(400, str(e)) from None

        @router.get("/contracts")
        async def contracts_list(device: Authed) -> dict[str, Any]:
            return {"contracts": svc.views(), **svc.totals(), "suggestions": svc.suggestions()}

        @router.get("/contracts/{cid}/doc")
        async def contracts_doc(cid: int, device: Authed) -> FileResponse:
            """The contract's shared document (inline)."""
            f = svc.doc_file(errors(lambda: svc.get(cid)))
            if f is None:
                raise HTTPException(404, "No document in the shared storage.")
            mime = mimetypes.guess_type(f.name)[0] or "application/octet-stream"
            return FileResponse(f, media_type=mime, filename=f.name, content_disposition_type="inline")

        @router.post("/contracts")
        async def contracts_add(request: Request, device: Authed) -> dict[str, Any]:
            data = await read_json(request, SMALL_BODY)
            return {"ok": True, "contract": svc.view(errors(lambda: svc.add({**data, "source": "manual"})))}

        @router.patch("/contracts/{cid}")
        async def contracts_patch(cid: int, request: Request, device: Authed) -> dict[str, Any]:
            data = await read_json(request, SMALL_BODY)

            def go() -> Any:
                if "cancelled" in data:
                    svc.cancel(cid, undo=not data["cancelled"])
                edits = {k: v for k, v in data.items() if k != "cancelled"}
                return svc.update(cid, edits) if edits else svc.get(cid)

            return {"ok": True, "contract": svc.view(errors(go))}

        @router.delete("/contracts/{cid}")
        async def contracts_delete(cid: int, device: Authed) -> dict[str, Any]:
            errors(lambda: svc.remove(cid))
            return {"ok": True}

        @router.post("/contracts/suggestions/accept")
        async def suggestion_accept(request: Request, device: Authed) -> dict[str, Any]:
            data = await read_json(request, SMALL_BODY)
            edits = data.get("edits") if isinstance(data.get("edits"), dict) else None
            c = errors(lambda: svc.accept(str(data.get("key") or ""), edits))
            return {"ok": True, "contract": svc.view(c)}

        @router.post("/contracts/suggestions/dismiss")
        async def suggestion_dismiss(request: Request, device: Authed) -> dict[str, Any]:
            data = await read_json(request, SMALL_BODY)
            svc.dismiss(str(data.get("key") or ""))
            return {"ok": True}

    async def close(self) -> None:
        if self.svc is not None:
            self.svc.store.close()
