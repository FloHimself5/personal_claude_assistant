# ruff: noqa: E501
"""The expenses feature: shared ledger (share point `expenses`), tools, `/money`, `/api/v1/money/*`.

Members of ``instances.yaml shared.expenses`` use ``<root>/shared/expenses/expenses.db``; everyone else
(including a plain repo-root run) keeps a private ``<data_dir>/expenses.db``, so it works alone too."""

import logging
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse

from ..config import ExpensesConfig
from ..core.feature import ApiDeps, BackgroundTask, ChatRef, Feature, FeatureContext, McpServer
from ..core.interfaces import CommandHandler
from ..core.notice import tagged
from ..core.notify import NotDelivered

log = logging.getLogger("assistant")

DB_NAME = "expenses.db"


def expenses_identity(settings: Any) -> tuple[Path, str, dict[str, str]]:
    """(db path, my member key, member key -> person name)."""
    own = settings.data_dir / DB_NAME
    if not settings.instance.managed:
        return own, "me", {"me": "Me"}
    from ..instances.registry import load
    from ..instances.shared import members, shared_dir

    me = settings.base_dir.name
    try:
        names = {i.name: i.display_name for i in load()}
    except Exception:  # noqa: BLE001 - a broken registry must not stop the instance
        names = {}
    shared = shared_dir("expenses", me)
    group = (members("expenses") or [me]) if shared else [me]
    people = {n: names.get(n) or n.capitalize() for n in group}
    return (shared / DB_NAME if shared else own), me, people


def make_service(settings: Any, cfg: ExpensesConfig, post: Any = None, tz: Any = None) -> Any:
    from .service import ExpenseService
    from .store import ExpenseStore

    db, me, people = expenses_identity(settings)
    return ExpenseService(
        ExpenseStore(db), me, people, post, currency=cfg.currency, category_rules=cfg.category_rules,
        export_dir=settings.library.dir, tz=tz, poll_seconds=cfg.poll_seconds, notify_others=cfg.notify_others,
    )  # fmt: skip


def open_service() -> Any:
    """For scripts (importers): this instance's service from its settings (JARVIS_HOME / cwd)."""
    from ..config import load_settings

    settings = load_settings()
    return make_service(settings, settings.expenses)


class ExpensesFeature(Feature):
    name = "expenses"
    config_model = ExpensesConfig
    config_section = "expenses"
    app_capability = "expenses"
    share_point = "expenses"
    after = ("kitchen",)

    def __init__(self) -> None:
        self.svc: Any = None
        self.channels: dict[str, Any] = {}
        self.monthly: Any = None
        self.agent: Any = None
        self._notify: Any = None
        self._cfg: ExpensesConfig | None = None
        self.kitchen: Any = None
        self._state: Path | None = None
        self._inbox: Path | None = None

    def build(self, ctx: FeatureContext, cfg: ExpensesConfig) -> Any:
        notify = ctx.notify

        async def post(text: str) -> None:
            if notify is not None and notify.targets():
                from ..core.interfaces import Card

                await notify.send(
                    text,
                    None,
                    card=Card(title=text, kind="quiet"),
                    importance="low",
                    kind="nudge",
                    open="money",
                    must_deliver=True,
                )
            elif ctx.alert is not None:
                await tagged(ctx.alert, "nudge", open="money")(text)
            else:
                raise NotDelivered("no channel to post to")

        self.channels = ctx.channels
        self.kitchen = ctx.get("kitchen") if hasattr(ctx, "get") else None
        self._notify, self._cfg, self._state = notify, cfg, ctx.settings.data_dir / "expenses_reports.json"
        self.svc = make_service(ctx.settings, cfg, post, ctx.tz)
        self._make_monthly()
        from .automations import register as register_automations
        from .tools import register_receipt_actions

        self._inbox = ctx.settings.data_dir / "inbox"
        register_automations(self.svc, self._inbox)
        self._migrate_receipts()
        stock = self._stock()
        register_receipt_actions(self.svc, self.channels, stock, self._inbox)
        log.info(
            "expenses on (%s)",
            "shared" if self.svc.store.members("household") and len(self.svc.people) > 1 else "private",
        )
        return self.svc

    def _migrate_receipts(self) -> None:
        """One-time (idempotent): attachments on one instance's disk -> the shared receipts folder."""
        from .receipts import migrate_legacy

        try:
            n = migrate_legacy(self.svc.store)
        except Exception:  # noqa: BLE001 - never stop the instance over old attachments
            log.exception("expenses: receipt migration failed")
            return
        if n:
            log.info("expenses: %d receipt file(s) copied into the shared folder", n)

    def _stock(self) -> Any:
        """Receipt lines -> kitchen (A04 receipt action first, direct stock as the fallback)."""
        if self.kitchen is None:
            return None
        from ..kitchen.automations import receipt_stocker

        return receipt_stocker(self.kitchen)

    def started(self, ctx: FeatureContext) -> None:
        self.agent = ctx.agent

    def _make_monthly(self) -> None:
        if self._notify is None or self._cfg is None or not self._cfg.monthly_report:
            return
        from .reports import MonthlyReport

        notify = self._notify

        async def post(text: str, card: Any) -> None:
            await notify.send(text, None, card=card, kind="report", open="money", must_deliver=True)

        async def comment(prompt: str) -> str | None:
            if self.agent is None:
                return None
            return await self.agent.oneshot(prompt, source="routine", ref="money_report", minimal=True)

        self.monthly = MonthlyReport(self.svc, post, comment, self._state, self._cfg.report_hour)  # type: ignore[arg-type]

    def prompt(self) -> str:
        from .tools import EXPENSES_PROMPT

        return EXPENSES_PROMPT

    def turn_servers(self, chat: ChatRef) -> dict[str, McpServer]:
        from .tools import create_expenses_server

        stock = self._stock()
        return {
            "expenses": create_expenses_server(
                self.svc, self.channels.get(chat.channel), chat.chat_id, stock, self._inbox
            )
        }

    def commands(self) -> dict[str, CommandHandler]:
        from .commands import money_command

        return {"money": money_command(self.svc)}

    def background(self) -> list[BackgroundTask]:
        return [self.svc.run] + ([self.monthly.run] if self.monthly is not None else [])

    def api_routes(self, router: APIRouter, deps: ApiDeps) -> None:
        from ..app_api.api import SMALL_BODY, read_json
        from .api_logic import (
            breakdown_payload,
            delete_entry,
            entries_payload,
            entry_json,
            patch_entry,
            post_entry,
            post_settle,
            query_payload,
            suggest_payload,
            summary_payload,
            top_payload,
            undo_entry,
        )

        Authed = Annotated[Any, Depends(deps.auth)]
        svc = self.svc

        def guarded(fn):
            try:
                return fn()
            except LookupError as e:
                raise HTTPException(404, str(e)) from e
            except ValueError as e:  # includes SplitError
                raise HTTPException(400, str(e)) from e

        @router.get("/money/summary")
        async def money_summary(device: Authed, group: str = "") -> dict[str, Any]:
            return guarded(lambda: summary_payload(svc, group or None))

        @router.get("/money/entries")
        async def money_entries(
            device: Authed, group: str = "", limit: int = 50, before: str = ""
        ) -> dict[str, Any]:
            return guarded(lambda: entries_payload(svc, group or None, limit, before))

        @router.get("/money/query")
        async def money_query(request: Request, device: Authed) -> dict[str, Any]:
            return guarded(lambda: query_payload(svc, dict(request.query_params)))

        @router.get("/money/breakdown")
        async def money_breakdown(request: Request, device: Authed) -> dict[str, Any]:
            return guarded(lambda: breakdown_payload(svc, dict(request.query_params)))

        @router.get("/money/top")
        async def money_top(request: Request, device: Authed) -> dict[str, Any]:
            return guarded(lambda: top_payload(svc, dict(request.query_params)))

        @router.post("/money/entries")
        async def money_add(request: Request, device: Authed) -> dict[str, Any]:
            data = await read_json(request, SMALL_BODY)
            return guarded(lambda: post_entry(svc, data))

        @router.patch("/money/entries/{entry_id}")
        async def money_edit(entry_id: str, request: Request, device: Authed) -> dict[str, Any]:
            data = await read_json(request, SMALL_BODY)
            return guarded(lambda: patch_entry(svc, entry_id, data))

        @router.delete("/money/entries/{entry_id}")
        async def money_delete(entry_id: str, device: Authed) -> dict[str, Any]:
            return guarded(lambda: delete_entry(svc, entry_id))

        @router.post("/money/entries/{entry_id}/undo")
        async def money_undo(entry_id: str, device: Authed) -> dict[str, Any]:
            return guarded(lambda: undo_entry(svc, entry_id))

        @router.get("/money/entries/{entry_id}/receipts/{name}")
        async def money_receipt(entry_id: str, name: str, device: Authed) -> FileResponse:
            """A receipt/attachment of an expense, from the shared folder (any member's scan)."""
            from . import receipts

            e = guarded(lambda: svc.get(entry_id))
            p = receipts.receipt_path(svc.store, e, name)
            if p is None:
                raise HTTPException(404, "This receipt file is missing from the shared storage.")
            return FileResponse(
                p, media_type=receipts.mime_of(p.name), filename=p.name, content_disposition_type="inline"
            )

        @router.post("/money/entries/{entry_id}/receipts")
        async def money_receipt_add(
            entry_id: str, request: Request, device: Authed, name: str = "receipt"
        ) -> dict[str, Any]:
            from ..app_api.api import read_capped
            from . import receipts

            e = guarded(lambda: svc.get(entry_id))
            data = await read_capped(request, receipts.MAX_BYTES)
            if not data:
                raise HTTPException(400, "empty file")
            receipts.attach(svc.store, e["id"], name, data)
            return {"ok": True, "entry": entry_json(svc, svc.get(e["id"]))}

        @router.get("/money/suggest")
        async def money_suggest(device: Authed, category: str = "groceries") -> dict[str, Any]:
            return guarded(lambda: suggest_payload(svc, category))

        @router.post("/money/settle")
        async def money_settle(request: Request, device: Authed) -> dict[str, Any]:
            data = await read_json(request, SMALL_BODY)
            return guarded(lambda: post_settle(svc, data))

    def inbox_items(self) -> list[dict[str, Any]]:
        from .insights import inbox_items

        return inbox_items(self.svc)

    def dashboard_routes(self, app: Any) -> None:
        from .web import register

        register(app, self.svc)

    async def close(self) -> None:
        if self.svc is not None:
            self.svc.store.close()
