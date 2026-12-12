"""The plugs feature: Shelly smart plugs (tools plug_status/plug_set, `/plug`, GET/POST /api/v1/plugs)."""

from typing import TYPE_CHECKING, Annotated, Any

from fastapi import Depends, HTTPException

from ..config import PlugsConfig
from ..core.feature import ApiDeps, Feature, FeatureContext, McpServer
from ..core.interfaces import CommandHandler, IncomingMessage
from .push import PlugPush
from .readings import ReadingsStore, register_routes
from .rules import PlugRules
from .sampler import make_rules_runner, make_runner
from .service import ALL_NAMES, PlugService
from .shelly import PlugError

if TYPE_CHECKING:
    from fastapi import APIRouter

USAGE = "/plug [status [name]] · /plug readings [name] · /plug on|off|toggle <name> [confirm]"
USAGE += "\n/plug rules · /plug pause <rule> [hours] · /plug resume <rule>"


class PlugsFeature(Feature):
    name = "plugs"
    config_model = PlugsConfig
    config_section = "plugs"

    def __init__(self) -> None:
        self.svc: PlugService | None = None
        self.transport: Any = None  # tests: an httpx.MockTransport
        self.store: ReadingsStore | None = None
        self.interval = 0
        self.rules_poll = 1.0
        self.rules: PlugRules | None = None
        self.rules_push = True
        self.ws_connect: Any = None  # tests: a fake websocket connector

    def build(self, ctx: FeatureContext, cfg: PlugsConfig) -> Any | None:
        self.svc = PlugService(cfg, self.transport)
        self.store = ReadingsStore(ctx.data_dir / "plugs.db")
        self.interval = cfg.readings_interval_seconds
        self.rules_poll = cfg.rules_poll_seconds
        self.rules_push = cfg.rules_push
        if cfg.rules:
            self.rules = PlugRules(cfg.rules, ctx.get("smarthome"))
        return self.svc

    def background(self) -> list[Any]:
        if not self.svc:
            return []
        tasks: list[Any] = []
        if self.store and self.interval > 0:
            tasks.append(make_runner(self.svc, self.store, self.interval))
        if self.rules:  # the plugs that drive lights are checked every second or so, apart from the log
            push = None
            if self.rules_push:
                try:
                    plugs = sorted({self.svc.resolve(r.plug).name for r in self.rules.rules})
                    push = PlugPush(self.svc, self.rules, plugs, self.ws_connect)
                except LookupError:
                    push = None
            tasks.append(make_rules_runner(self.svc, self.rules, self.rules_poll, push))
        return tasks

    def prompt(self) -> str | None:
        from .tools import PLUGS_PROMPT

        return PLUGS_PROMPT

    def mcp_servers(self) -> dict[str, McpServer]:
        from .tools import create_plugs_server

        return {"plugs": create_plugs_server(self.svc, self.rules)} if self.svc else {}

    def commands(self) -> dict[str, CommandHandler]:
        svc = self.svc
        if svc is None:
            return {}

        async def plug(msg: IncomingMessage, arg: str) -> str:
            words = arg.split()
            confirm = bool(words) and words[-1].lower() == "confirm"
            if confirm:
                words = words[:-1]
            verb = words[0].lower() if words else "status"
            name = " ".join(words[1:])
            try:
                if verb == "rules":
                    return "\n".join(self.rules.lines()) if self.rules else "no plug rules configured"
                if verb in ("pause", "resume") and self.rules:
                    hours = 1.0
                    if verb == "pause" and len(words) > 2:
                        try:
                            hours = float(words[-1].lower().rstrip("h"))
                            words = words[:-1]
                        except ValueError:
                            pass
                    return self.rules.pause(" ".join(words[1:]), hours * 3600 if verb == "pause" else 0)
                if verb == "readings" and self.store:
                    return self.store.summary_text(svc.resolve(name).name if name else "")
                if verb == "status":
                    rows = [await svc.status(name)] if name else await svc.list()
                    return "\n".join(svc.line(r) for r in rows) or "no plugs configured"
                if verb in ("on", "off") and name.lower() in ALL_NAMES:
                    return "\n".join(svc.line(r) for r in await svc.set_all(verb == "on"))
                if verb in ("on", "off", "toggle"):
                    return svc.line(await svc.set(name, {"on": True, "off": False}.get(verb), confirm))
            except PermissionError as e:
                return f"{e}. Repeat with: /plug off {name} confirm"
            except (LookupError, PlugError) as e:
                return str(e)
            return USAGE

        return {"plug": plug}

    def api_routes(self, router: "APIRouter", deps: ApiDeps) -> None:
        Authed = Annotated[Any, Depends(deps.auth)]
        svc = self.svc
        if svc is None:
            return

        if self.store:
            register_routes(router, deps, self.store)

        @router.get("/plugs")
        async def get_plugs(device: Authed) -> dict[str, Any]:
            return {"plugs": await svc.list()}

        @router.post("/plugs/{name}")
        async def post_plug(name: str, body: dict[str, Any], device: Authed) -> dict[str, Any]:
            on = body.get("on")
            if on is not None and not isinstance(on, bool):
                raise HTTPException(400, "on must be true or false")
            if name.lower() in ALL_NAMES and on is not None:
                return {"plugs": await svc.set_all(on)}
            try:
                return await svc.set(name, on, body.get("confirm") is True)
            except LookupError as e:
                raise HTTPException(404, str(e)) from e
            except PermissionError as e:
                raise HTTPException(409, str(e)) from e
            except PlugError as e:
                raise HTTPException(502, str(e)) from e
