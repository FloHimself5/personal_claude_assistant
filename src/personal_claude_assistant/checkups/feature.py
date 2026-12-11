"""CheckupsFeature: the checkups list (A25): chat tools, `/checkups`, phone API, My day / This week items and
the daily due check (todo "Book ... appointment", visits learned from the calendar)."""

from datetime import date, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException

from ..config import CheckupsConfig
from ..core.feature import ApiDeps, BackgroundTask, Feature, FeatureContext, McpServer
from ..core.interfaces import CommandHandler
from .service import CheckupService
from .store import CheckupStore


class CheckupsFeature(Feature):
    name = "checkups"
    config_model = CheckupsConfig
    config_section = "checkups"
    app_capability = "checkups"

    def __init__(self) -> None:
        self.svc: CheckupService | None = None

    def build(self, ctx: FeatureContext, cfg: CheckupsConfig) -> Any:
        tz = ctx.tz
        self.svc = CheckupService(
            cfg,
            CheckupStore(ctx.data_dir / "checkups.db"),
            todos=ctx.get("todos"),
            calendar=ctx.get("calendar"),
            now=lambda: datetime.now(tz).replace(tzinfo=None),
        )
        return self.svc

    def prompt(self) -> str:
        from .tools import CHECKUPS_PROMPT

        return CHECKUPS_PROMPT

    def mcp_servers(self) -> dict[str, McpServer]:
        from .tools import create_checkups_server

        assert self.svc is not None
        return {"checkups": create_checkups_server(self.svc)}

    def commands(self) -> dict[str, CommandHandler]:
        assert self.svc is not None
        return {"checkups": self.svc.command}

    def background(self) -> list[BackgroundTask]:
        return [self.svc.run] if self.svc else []

    def today_items(self, now: datetime) -> list[dict[str, Any]]:
        return self.svc.today_items(now) if self.svc else []

    def week_items(self, start: date, days: int) -> list[dict[str, Any]]:
        return self.svc.week_items(start, days) if self.svc else []

    def api_routes(self, router: APIRouter, deps: ApiDeps) -> None:
        Authed = Annotated[Any, Depends(deps.auth)]
        svc = self.svc
        assert svc is not None

        def one(ref: int) -> dict[str, Any]:
            c = svc.store.get(ref)
            if c is None:
                raise HTTPException(404, "no such checkup")
            return svc.row(c, svc.now().date())

        @router.get("/checkups")
        async def checkups_list(device: Authed) -> dict[str, Any]:
            return {"checkups": svc.rows()}

        @router.post("/checkups")
        async def checkups_add(body: dict[str, Any], device: Authed) -> dict[str, Any]:
            try:
                c = svc.add(
                    str(body.get("name", "")),
                    body.get("every_months"),  # type: ignore[arg-type]
                    body.get("last_done"),
                    str(body.get("kind") or "health"),
                    str(body.get("match") or ""),
                )
            except ValueError as e:
                raise HTTPException(400, str(e)) from e
            return one(c.id)

        @router.patch("/checkups/{cid}")
        async def checkups_edit(cid: int, body: dict[str, Any], device: Authed) -> dict[str, Any]:
            one(cid)
            fields = {k: body[k] for k in ("name", "every_months", "last_done", "kind", "match") if k in body}
            try:
                svc.edit(cid, **fields)
            except ValueError as e:
                raise HTTPException(400, str(e)) from e
            return one(cid)

        @router.post("/checkups/{cid}/done")
        async def checkups_done(
            cid: int, device: Authed, body: dict[str, Any] | None = None
        ) -> dict[str, Any]:
            one(cid)
            try:
                svc.done(cid, (body or {}).get("date"))
            except ValueError as e:
                raise HTTPException(400, str(e)) from e
            return one(cid)

        @router.delete("/checkups/{cid}")
        async def checkups_delete(cid: int, device: Authed) -> dict[str, Any]:
            one(cid)
            svc.remove(cid)
            return {"ok": True}

    async def close(self) -> None:
        if self.svc is not None:
            self.svc.store.close()
