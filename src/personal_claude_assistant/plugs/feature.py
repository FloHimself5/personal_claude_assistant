"""The plugs feature: Shelly smart plugs (tools plug_status/plug_set, `/plug`, GET/POST /api/v1/plugs)."""

from typing import TYPE_CHECKING, Annotated, Any

from fastapi import Depends, HTTPException, Query

from ..config import PlugsConfig
from ..core.feature import ApiDeps, Collector, Feature, FeatureContext, McpServer
from ..core.interfaces import CommandHandler, IncomingMessage
from ..core.notice import DEFAULT_LANGUAGE, stored_language
from .alerts import PlugAlerts
from .energy import energy_report, energy_text, weekly_line
from .push import PlugPush
from .quiet import QuietPlugs, common_dir
from .readings import ReadingsStore, register_routes
from .rules import PlugRules
from .sampler import make_rules_runner, make_runner
from .service import ALL_NAMES, PlugService
from .shelly import PlugError

if TYPE_CHECKING:
    from fastapi import APIRouter

USAGE = "/plug [status [name]] · /plug readings [name] · /plug energy [name] [days]"
USAGE += "\n/plug on|off|toggle <name> [confirm]"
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
        self.alerts: PlugAlerts | None = None
        self.tz: Any = None
        self.weekly = True
        self.ws_connect: Any = None  # tests: a fake websocket connector

    def build(self, ctx: FeatureContext, cfg: PlugsConfig) -> Any | None:
        self.svc = PlugService(cfg, self.transport)
        self.svc.quiet_hosts = QuietPlugs(common_dir(getattr(ctx, "settings", None), ctx.data_dir))
        home = ctx.get("smarthome")
        if home is not None and any(d.light for d in cfg.devices):
            from .lights import LightPlugs

            home.light_plugs = LightPlugs(self.svc)
        self.store = ReadingsStore(ctx.data_dir / "plugs.db")
        self.interval = cfg.readings_interval_seconds
        self.rules_poll = cfg.rules_poll_seconds
        self.rules_push = cfg.rules_push
        if cfg.rules:
            self.rules = PlugRules(cfg.rules, getattr(home, "automatic", home))
        self.tz, self.weekly = ctx.tz, cfg.weekly_line
        if any(a.enabled for a in cfg.alerts) and ctx.notify is not None:
            svc, location, us = self.svc, ctx.get("location"), ctx.get("us")
            self.alerts = PlugAlerts(
                cfg.alerts,
                ctx.notify.send,
                lambda: everyone_away(location, us),
                lambda name: svc.set(name, False),
                lambda: stored_language() or DEFAULT_LANGUAGE,
            )
        return self.svc

    def background(self) -> list[Any]:
        if not self.svc:
            return []
        tasks: list[Any] = []
        if (self.store and self.interval > 0) or self.alerts:
            store = self.store if self.interval > 0 else None
            tasks.append(make_runner(self.svc, store, self.interval or 60, None, self.alerts))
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

        return {"plugs": create_plugs_server(self.svc, self.rules, self.store, self.tz)} if self.svc else {}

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
                if verb == "energy" and self.store:
                    days = 7
                    if words[-1].isdigit() and len(words) > 1:
                        days, name = int(words[-1]), " ".join(words[1:-1])
                    plug_name = svc.resolve(name).name if name else ""
                    return energy_text(energy_report(self.store, plug_name, days, self.tz))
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

    def collectors(self) -> dict[str, Collector]:
        if not self.weekly or self.store is None:
            return {}
        from ..routines.collectors import KINDS

        if "plugs" not in KINDS["weekly"]:
            KINDS["weekly"].append("plugs")
        store = self.store

        async def plugs(ctx: Any, kind: str) -> Any:
            if kind != "weekly":
                return None
            line = weekly_line(energy_report(store, "", 7, self.tz, ctx.now))
            return [line] if line else None

        return {"plugs": plugs}

    def api_routes(self, router: "APIRouter", deps: ApiDeps) -> None:
        Authed = Annotated[Any, Depends(deps.auth)]
        svc = self.svc
        if svc is None:
            return

        if self.store:
            register_routes(router, deps, self.store)

        if self.store:
            store, tz = self.store, self.tz

            @router.get("/plugs/energy")
            async def get_energy(
                device: Authed, plug: str = "", days: Annotated[int, Query(ge=1, le=366)] = 7
            ) -> dict[str, Any]:
                return {"energy": energy_report(store, plug, days, tz)}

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


def everyone_away(location: Any, us: Any) -> bool:
    """True only when my fresh position is away from home and there is no partner who may still be there
    (nobody's location is shared)."""
    if location is None:
        return False
    p = location.fresh()
    if p is None or location.at_home(p):
        return False
    return not getattr(us, "partner", None)
