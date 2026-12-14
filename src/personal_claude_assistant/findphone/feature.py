"""The findphone feature: `find_phone` tool, `/findphone`, `POST /devices/ring` and `/devices/ring/stop`."""

from typing import Annotated, Any

from claude_agent_sdk import create_sdk_mcp_server, tool
from fastapi import APIRouter, Depends, HTTPException, Request

from ..config import FindPhoneConfig
from ..core.feature import ApiDeps, Feature, FeatureContext, McpServer
from ..core.interfaces import CommandHandler, IncomingMessage

PROMPT = (
    'find_phone(device?, stop?) makes the user\'s paired phone ring loudly ("find my phone", "ring it"); '
    "stop=true silences it. Report exactly what the tool says; if the phone was not reachable, say nothing "
    "rang. Only the user's own phone can be rung."
)


def _text(s: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": s}]}


class FindPhoneFeature(Feature):
    name = "findphone"
    config_model = FindPhoneConfig
    config_section = "findphone"
    after = ("connections",)
    app_capability = "findphone"

    def __init__(self) -> None:
        self.svc: Any = None

    def build(self, ctx: FeatureContext, cfg: FindPhoneConfig) -> Any:
        from .service import FindPhoneService

        connections = ctx.get("connections")
        if connections is None:
            return None
        self.svc = FindPhoneService(
            connections.commands, cfg.ack_seconds, cfg.min_interval_seconds, cfg.auto_stop_seconds
        )
        return self.svc

    def prompt(self) -> str:
        return PROMPT

    def mcp_servers(self) -> dict[str, McpServer]:
        svc = self.svc
        if svc is None:
            return {}

        @tool(
            "find_phone",
            "Make the user's phone ring loudly (alarm volume) so they can find it; stop=true silences it. "
            "Optional device = the paired device's name when they have several.",
            {"type": "object", "properties": {"device": {"type": "string"}, "stop": {"type": "boolean"}}},
        )
        async def find_phone(args: dict[str, Any]) -> dict[str, Any]:
            device = str(args.get("device", ""))
            res = await (svc.stop(device) if args.get("stop") else svc.ring(device))
            return _text(res.text)

        server = create_sdk_mcp_server(name="findphone", tools=[find_phone])
        return {"findphone": (server, ["mcp__findphone__find_phone"])}

    def commands(self) -> dict[str, CommandHandler]:
        svc = self.svc
        if svc is None:
            return {}

        async def findphone(msg: IncomingMessage, arg: str) -> str:
            arg = arg.strip()
            if arg.lower() == "stop":
                return (await svc.stop()).text
            return (await svc.ring(arg)).text

        return {"findphone": findphone}

    def api_routes(self, router: APIRouter, deps: ApiDeps) -> None:
        svc = self.svc
        Authed = Annotated[Any, Depends(deps.auth)]

        async def body(request: Request) -> dict[str, Any]:
            try:
                data = await request.json()
            except Exception:
                return {}
            return data if isinstance(data, dict) else {}

        @router.post("/devices/ring")
        async def ring(request: Request, device: Authed) -> dict[str, Any]:
            data = await body(request)
            owner = str(data.get("user") or device.user_id)
            res = await svc.ring(str(data.get("device", "")), device.user_id, owner)
            if not res.ok:
                raise HTTPException(res.status, res.text)
            return {"ok": True, "message": res.text}

        @router.post("/devices/ring/stop")
        async def ring_stop(request: Request, device: Authed) -> dict[str, Any]:
            res = await svc.stop(str((await body(request)).get("device", "")))
            if not res.ok:
                raise HTTPException(res.status, res.text)
            return {"ok": True, "message": res.text}
