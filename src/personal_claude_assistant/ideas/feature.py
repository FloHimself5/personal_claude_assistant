"""The ideas feature: an ideas inbox per instance (`<workspace>/ideas.md`) the developer session reads later.

`idea: ...` (fast path), `/idea`, `/ideas`, tools `idea_add`/`ideas_list`, `/api/v1/ideas` for the app.
Never touches PLAN.md or any other plan file."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request

from ..config import IdeasConfig
from ..core.feature import ApiDeps, Feature, FeatureContext, McpServer
from ..core.interfaces import CommandHandler
from ..routines.collectors import Collector
from .digest import weekly_digest


class IdeasFeature(Feature):
    name = "ideas"
    config_model = IdeasConfig
    config_section = "ideas"
    app_capability = "ideas"

    def __init__(self) -> None:
        self.svc: Any = None
        self.weekly = False
        self.me = ""
        self.is_admin = True

    def build(self, ctx: FeatureContext, cfg: IdeasConfig) -> Any:
        from .service import IdeasService, author_name
        from .store import IdeasStore

        inst = getattr(ctx.settings, "instance", None)
        self.me = author_name(ctx.settings)
        self.is_admin = getattr(inst, "role", "admin") == "admin"
        self.weekly = getattr(cfg, "weekly_line", True)
        self.svc = IdeasService(IdeasStore(ctx.settings.agent.workspace, by=self.me))
        return self.svc

    def mcp_servers(self) -> dict[str, McpServer]:
        from .tools import create_ideas_server

        return {"ideas": create_ideas_server(self.svc)} if self.svc else {}

    def collectors(self) -> dict[str, Collector]:
        if not (self.weekly and self.is_admin and self.svc):
            return {}
        from ..routines.collectors import KINDS

        if "ideas" not in KINDS["weekly"]:
            KINDS["weekly"].append("ideas")
        store, me = self.svc.store, self.me

        async def ideas(ctx: Any, kind: str) -> Any:
            if kind != "weekly":
                return None
            line = weekly_digest(store.all(), me, ctx.now)
            return [line] if line else None

        return {"ideas": ideas}

    def commands(self) -> dict[str, CommandHandler]:
        from .commands import idea_command, ideas_command

        if not self.svc:
            return {}
        return {"idea": idea_command(self.svc), "ideas": ideas_command(self.svc)}

    def api_routes(self, router: APIRouter, deps: ApiDeps) -> None:
        from ..app_api.api import read_json
        from ..app_api.dedupe import ClientIds

        Authed = Annotated[Any, Depends(deps.auth)]
        svc = self.svc
        seen = ClientIds()

        @router.get("/ideas")
        async def ideas_list(device: Authed, q: str = "", limit: int = 100) -> dict[str, Any]:
            """Ideas, newest first; `q` filters by words."""
            limit = max(1, min(limit, 500))
            found = svc.store.search(q, limit) if q.strip() else svc.store.recent(limit)
            return {"ideas": [i.as_dict() for i in found], "count": svc.store.count()}

        @router.post("/ideas")
        async def ideas_add(request: Request, device: Authed) -> dict[str, Any]:
            data = await read_json(request, 16 * 1024)
            text = data.get("text")
            if not isinstance(text, str) or not text.strip():
                raise HTTPException(400, "text required")
            if not seen.first_time("idea", data.get("client_id")):
                return {"ok": True, "duplicate": True}  # replayed from the phone's offline queue
            tag = data.get("tag")
            return {"ok": True, "idea": svc.add(text, tag if isinstance(tag, str) else "", "app").as_dict()}

        @router.delete("/ideas/{idea_id}")
        async def ideas_delete(idea_id: str, device: Authed) -> dict[str, Any]:
            if not svc.store.delete(idea_id):
                raise HTTPException(404, "no such idea")
            return {"ok": True}
