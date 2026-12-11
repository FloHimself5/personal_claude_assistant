"""The parking feature: car Bluetooth events -> spot; `where_did_i_park` tool, `/park`, `/api/v1/car/*`.

Share point `car`: members of ``instances.yaml shared.car`` keep one ``parking.db`` under
``<root>/shared/car/`` (the same car, several drivers); spots record who parked."""

import logging
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request

from ..config import ParkingConfig
from ..core.feature import ApiDeps, ChatRef, Feature, FeatureContext, McpServer
from ..core.interfaces import CommandHandler
from ..core.notice import tagged

log = logging.getLogger("assistant")

DB_NAME = "parking.db"


def car_identity(settings: Any) -> tuple[Path, str, str]:
    """(parking.db path, instance name, person name). A managed instance that is a member of the `car` share
    point uses the shared db; everyone else keeps their own `data/parking.db`."""
    own = settings.data_dir / DB_NAME
    if not settings.instance.managed:
        return own, "", ""
    from ..instances.registry import find
    from ..instances.shared import shared_dir

    name = settings.base_dir.name
    try:
        inst = find(name)
    except Exception:  # noqa: BLE001 - a broken registry must not stop the instance
        inst = None
    person = inst.display_name if inst else name.capitalize()
    shared = shared_dir("car", name)
    return (shared / DB_NAME if shared else own), name, person


class ParkingFeature(Feature):
    name = "parking"
    config_model = ParkingConfig
    config_section = "parking"
    app_capability = "parking"
    share_point = "car"
    after = ("location", "driving", "calendar")

    def __init__(self) -> None:
        self.svc: Any = None
        self.channels: dict[str, Any] = {}
        self.location: Any = None

    def build(self, ctx: FeatureContext, cfg: ParkingConfig) -> Any:
        from ..location.geocode import ReverseGeocoder
        from .service import ParkingService
        from .store import ParkingStore

        settings = ctx.settings
        db, instance, person = car_identity(settings)
        self.location = ctx.get("location")
        self.channels = ctx.channels
        if self.location is None:
            log.warning(
                "parking enabled but location is off: every car disconnect is stored (no saved places)"
            )
        log.info(
            "parking on (ignore radius %s m%s)",
            cfg.ignore_radius_m,
            ", shared car" if instance and db != settings.data_dir / DB_NAME else "",
        )
        geo = ReverseGeocoder(settings.location.nominatim_url)
        self.svc = ParkingService(
            cfg,
            ParkingStore(db, cfg.keep_days),
            self.location.zones if self.location is not None else None,
            geo.reverse,
            driving=ctx.get("driving"),
            calendar=ctx.get("calendar"),
            post=tagged(ctx.alert, "nudge", open="today"),
            instance=instance,
            person=person,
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
            """Current spot {ts, address, left, walk_min|null, maps_url, by?} or {spot: null}; `by` is the
            person who parked it when that was not this instance (shared car)."""
            here = getattr(self.location, "fresh_position", None)
            return {"spot": svc.current(here() if callable(here) else None)}

    async def close(self) -> None:
        if self.svc is not None:
            self.svc.store.close()
