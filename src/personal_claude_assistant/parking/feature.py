"""The parking feature: car Bluetooth events -> spot; `where_did_i_park` tool, `/park`, `/api/v1/car/*`.

The spot tells where a person is, so every instance keeps its own ``data/parking.db``. Up to 0.8.15 the
members of ``shared.car`` kept one file for all; `take_own_spots` moves each person's own spots back out."""

import logging
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request

from ..config import ParkingConfig
from ..core.feature import ApiDeps, ChatRef, Feature, FeatureContext, McpServer
from ..core.interfaces import CommandHandler
from ..core.notice import tagged

log = logging.getLogger("assistant")

DB_NAME = "parking.db"


class ParkingFeature(Feature):
    name = "parking"
    config_model = ParkingConfig
    config_section = "parking"
    app_capability = "parking"
    after = ("location", "driving", "calendar")

    def __init__(self) -> None:
        self.svc: Any = None
        self.channels: dict[str, Any] = {}
        self.location: Any = None

    def build(self, ctx: FeatureContext, cfg: ParkingConfig) -> Any:
        from ..instances.shared import feature_dir
        from ..location.geocode import ReverseGeocoder
        from .service import ParkingService
        from .store import ParkingStore, take_own_spots

        settings = ctx.settings
        store = ParkingStore(settings.data_dir / DB_NAME, cfg.keep_days)
        if settings.instance.managed:
            try:
                take_own_spots(store, feature_dir("car") / DB_NAME, settings.base_dir.name)
            except Exception:  # an old file must not stop the instance; the next start tries again
                log.exception("parking: could not take my spots out of the former shared file")
        self.location = ctx.get("location")
        self.channels = ctx.channels
        if self.location is None:
            log.warning(
                "parking enabled but location is off: every car disconnect is stored (no saved places)"
            )
        log.info("parking on (ignore radius %s m)", cfg.ignore_radius_m)
        geo = ReverseGeocoder(settings.location.nominatim_url)
        self.svc = ParkingService(
            cfg,
            store,
            self.location.zones if self.location is not None else None,
            geo.reverse,
            driving=ctx.get("driving"),
            calendar=ctx.get("calendar"),
            post=tagged(ctx.alert, "nudge", open="today"),
        )
        return self.svc

    def prompt(self) -> str:
        from .tools import PARKING_PROMPT

        return PARKING_PROMPT

    def turn_servers(self, chat: ChatRef) -> dict[str, McpServer]:
        from .tools import create_parking_server

        server, names = create_parking_server(self.svc, self.channels.get(chat.channel), chat.chat_id)
        return {"parking": (server, names)}

    def commands(self) -> dict[str, CommandHandler]:
        return {"park": self.svc.command}

    def api_routes(self, router: APIRouter, deps: ApiDeps) -> None:
        from ..app_api.api import SMALL_BODY, read_json

        Authed = Annotated[Any, Depends(deps.auth)]
        svc = self.svc

        @router.post("/car/event")
        async def car_event(request: Request, device: Authed) -> dict[str, Any]:
            """Car Bluetooth connected/disconnected (+ one fix on disconnect) -> parking spot."""
            data = await read_json(request, SMALL_BODY)

            def num(k: str, lo: float, hi: float) -> float | None:
                v = data.get(k)
                if v is None:
                    return None
                if isinstance(v, bool) or not isinstance(v, int | float) or not lo <= v <= hi:
                    raise HTTPException(400, f"invalid {k}")
                return float(v)

            kind = data.get("kind")
            if kind not in ("connected", "disconnected"):
                raise HTTPException(400, "kind must be connected or disconnected")
            lat, lon = num("lat", -90, 90), num("lon", -180, 180)
            if (lat is None) != (lon is None):
                raise HTTPException(400, "lat and lon go together")
            result = await svc.event(kind, lat, lon, num("accuracy", 0, 1e6), num("ts", 0, 1e11))
            return {"ok": True, "result": result}

        @router.get("/car/parking")
        async def car_parking(device: Authed) -> dict[str, Any]:
            """Current spot {ts, address, left, walk_min|null, maps_url} or {spot: null};
            only where this person parked."""
            here = getattr(self.location, "fresh_position", None)
            return {"spot": svc.current(here() if callable(here) else None)}

    async def close(self) -> None:
        if self.svc is not None:
            self.svc.store.close()
