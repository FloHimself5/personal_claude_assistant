"""The ideas feature: an ideas inbox per instance (`<workspace>/ideas.md`) the developer session reads later.

`idea: ...` (fast path), `/idea`, `/ideas`, tools `idea_add`/`ideas_list`, `/api/v1/ideas` for the app.
Never touches PLAN.md or any other plan file."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request

from ..config import IdeasConfig
from ..core.feature import ApiDeps, Feature, FeatureContext, McpServer
from ..core.interfaces import CommandHandler


class IdeasFeature(Feature):
    name = "ideas"
    config_model = IdeasConfig
    config_section = "ideas"
    app_capability = "ideas"

    def __init__(self) -> None:
        self.svc: Any = None

    def build(self, ctx: FeatureContext, cfg: IdeasConfig) -> Any:
        from .service import IdeasService
        from .store import IdeasStore

        self.svc = IdeasService(IdeasStore(ctx.settings.agent.workspace))
        return self.svc

    def mcp_servers(self) -> dict[str, McpServer]:
        from .tools import create_ideas_server

        return {"ideas": create_ideas_server(self.svc)} if self.svc else {}

    def commands(self) -> dict[str, CommandHandler]:
        from .commands import idea_command, ideas_command

        if not self.svc:
            return {}
        return {"idea": idea_command(self.svc), "ideas": ideas_command(self.svc)}

    def api_routes(self, router: APIRouter, deps: ApiDeps) -> None:
        from ..app_api.api import read_json

        Authed = Annotated[Any, Depends(deps.auth)]
        svc = self.svc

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
            tag = data.get("tag")
            return {"ok": True, "idea": svc.add(text, tag if isinstance(tag, str) else "", "app").as_dict()}

        @router.delete("/ideas/{idea_id}")
        async def ideas_delete(idea_id: str, device: Authed) -> dict[str, Any]:
            if not svc.store.delete(idea_id):
                raise HTTPException(404, "no such idea")
            return {"ok": True}
