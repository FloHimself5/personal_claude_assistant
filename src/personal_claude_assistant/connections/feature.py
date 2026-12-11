"""The connections feature: services linked from the phone app (see docs/app-api.md)."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter

from ..config import ConnectionsConfig
from ..core.feature import ApiDeps, DoctorCheck, Feature, FeatureContext, McpServer

log = logging.getLogger("assistant")

PROMPT = (
    "Phone links: contact_lookup(name) asks the phone for one contact; media_control / media_now_playing / "
    "media_play (Spotify link or alias) / media_alias control music on the phone. If it says the phone is "
    "not reachable, say so; do not retry in a loop."
)


class ConnectionsFeature(Feature):
    name = "connections"
    config_model = ConnectionsConfig
    config_section = "connections"
    app_capability = "connections"

    def __init__(self) -> None:
        self.svc: Any = None

    def build(self, ctx: FeatureContext, cfg: ConnectionsConfig) -> Any:
        from ..connections.commands import CommandQueue
        from ..connections.hue_pair import HuePairing, default_discover, http_post
        from ..connections.service import ConnectionsService
        from ..connections.source import CalendarSource
        from ..connections.store import ConnectionsStore

        source = ctx.get("calendar")
        if not isinstance(source, CalendarSource):
            return None
        settings = ctx.settings
        data = ctx.data_dir
        commands = CommandQueue(data / "connections.db", cfg.command_ttl_hours * 3600)
        if (app := ctx.channels.get("app")) is not None and hasattr(app, "has_listeners"):
            commands.bind(app)
        hue_cfg = settings.smarthome.hue
        creds = hue_cfg.credentials if hue_cfg.credentials.is_absolute() else data / hue_cfg.credentials

        async def discover() -> str | None:
            return await default_discover(hue_cfg.host)

        hue = HuePairing(creds, discover, http_post, seconds=cfg.hue_pair_seconds, poll=cfg.hue_poll_seconds)
        self.svc = ConnectionsService(
            settings,
            ConnectionsStore(data / "connections.json"),
            source,
            commands,
            hue,
            _nearest_stop(settings),
        )
        source.connections = self.svc
        return self.svc

    def started(self, ctx: FeatureContext) -> None:
        pass

    def prompt(self) -> str:
        return PROMPT

    def mcp_servers(self) -> dict[str, McpServer]:
        from ..connections.tools import create_connections_server

        return {"connections": create_connections_server(self.svc)} if self.svc else {}

    def api_routes(self, router: APIRouter, deps: ApiDeps) -> None:
        from ..connections.api import add_routes

        if deps.channel is not None and hasattr(deps.channel, "has_listeners"):
            self.svc.commands.bind(deps.channel)
        add_routes(router, deps.auth, self.svc)

    async def close(self) -> None:
        if self.svc is not None:
            await self.svc.hue.close()

    def doctor_checks(self) -> dict[str, DoctorCheck]:
        async def check() -> Any:
            from ..doctor.checks import Check

            src = self.svc.source
            age = src.phone_age()
            if age is None:
                return Check("Phone calendar: last sync", True, "no phone calendar linked")
            hours = age / 3600
            detail = f"last sync {hours:.1f} h ago"
            if age > src.fresh_s:
                return Check(
                    "Phone calendar: last sync", False, detail, "Open the app (it syncs when opened)"
                )
            return Check("Phone calendar: last sync", True, detail)

        return {"Phone calendar: last sync": check}


def _nearest_stop(settings: Any):
    """(lat, lon) -> (stop id, name) through the EFA client; None when transit is not EFA."""
    tc = settings.transit
    if tc.provider != "efa":
        return None

    async def nearest(lat: float, lon: float):
        from ..transit.client import RateLimiter
        from ..transit.efa import EfaClient

        client = EfaClient(tc.efa_url, tc.products, RateLimiter(tc.rate_per_minute))
        places = await client.nearby(lat, lon, 1)
        return (places[0].id, places[0].name) if places and places[0].id else None

    return nearest
