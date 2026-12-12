"""The devbridge feature (admin instance only): a two-way inbox between Jarvis and the Claude Code dev
session, `<workspace>/dev-inbox.jsonl`. Tools `dev_note`/`dev_status`, `/dev`, GET/POST `/api/v1/dev/inbox`.
It only reads and writes that file: no code execution, no git, no network."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request

from ..config import DevbridgeConfig
from ..core.feature import ApiDeps, Feature, FeatureContext, McpServer
from ..core.interfaces import CommandHandler


class DevbridgeFeature(Feature):
    name = "devbridge"
    config_model = DevbridgeConfig
    config_section = "devbridge"
    app_capability = "devbridge"

    def __init__(self) -> None:
        self.inbox: Any = None
        self.workspace: Any = None

    def build(self, ctx: FeatureContext, cfg: DevbridgeConfig) -> Any:
        if getattr(getattr(ctx.settings, "instance", None), "role", "admin") != "admin":
            return None  # user instances get no tools, commands or routes
        from .store import DevInbox

        self.workspace = ctx.settings.agent.workspace
        self.inbox = DevInbox.in_workspace(self.workspace)
        return self.inbox

    def mcp_servers(self) -> dict[str, McpServer]:
        from .tools import create_devbridge_server

        return {"devbridge": create_devbridge_server(self.inbox, self.workspace)} if self.inbox else {}

    def commands(self) -> dict[str, CommandHandler]:
        from ..core.interfaces import admin_only
        from .commands import dev_command

        return {"dev": admin_only(dev_command(self.inbox, self.workspace))} if self.inbox else {}

    def api_routes(self, router: APIRouter, deps: ApiDeps) -> None:
        from ..app_api.api import read_json

        if not self.inbox:
            return
        Authed = Annotated[Any, Depends(deps.auth)]
        inbox = self.inbox

        @router.get("/dev/inbox")
        async def dev_inbox_list(device: Authed, status: str = "", limit: int = 100) -> dict[str, Any]:
            """Entries, newest first; `status=open` limits to new/seen/working."""
            from .store import OPEN

            found = inbox.entries()
            if status == "open":
                found = [e for e in found if e.get("status") in OPEN]
            elif status:
                found = [e for e in found if e.get("status") == status]
            return {"entries": list(reversed(found))[: max(1, min(limit, 500))], "count": len(found)}

        @router.post("/dev/inbox")
        async def dev_inbox_add(request: Request, device: Authed) -> dict[str, Any]:
            data = await read_json(request, 16 * 1024)
            text, kind, prio = data.get("text"), data.get("kind") or "hint", data.get("priority") or "normal"
            if not isinstance(text, str) or not text.strip():
                raise HTTPException(400, "text required")
            try:
                return {"ok": True, "entry": inbox.add(str(kind), text, str(prio), by="app")}
            except ValueError as e:
                raise HTTPException(400, str(e)) from e
