"""Kiosk features: the wake word listener (`kiosk.wake_word.enabled`) and the room pictures (`rooms.py`)."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response

from ..core.feature import ApiDeps, BackgroundTask, Feature, FeatureContext
from .rooms import RoomStore
from .wake import EVENT, WakeListener, unavailable_reason

log = logging.getLogger(__name__)


class KioskWakeFeature(Feature):
    """Kiosk wake word as a Feature: the listener runs only when `kiosk.wake_word` is on and the host can."""

    name = "kiosk_wake"
    config_section = "kiosk"

    def __init__(self) -> None:
        self.listener: WakeListener | None = None
        self.channels: dict[str, Any] = {}

    def enabled(self, cfg: Any) -> bool:
        return bool(cfg.wake_word.enabled)

    def build(self, ctx: FeatureContext, cfg: Any) -> Any | None:
        wake = cfg.wake_word
        if (why := unavailable_reason(wake)) is not None:
            log.info("kiosk wake word is off: %s", why)
            return None
        self.channels = ctx.channels
        self.listener = WakeListener(wake, self._emit)
        return self.listener

    def _emit(self, score: float, at: str) -> None:
        app = self.channels.get("app")
        if app is not None and hasattr(app, "broadcast_kiosk"):
            app.broadcast_kiosk(EVENT, {"score": score, "at": at})

    def background(self) -> list[BackgroundTask]:
        return [self.listener.run] if self.listener else []


class KioskRoomsFeature(Feature):
    """Pictures of a room with lamps to tap: kiosk lights panel and the app's Home section (private data)."""

    name = "kiosk_rooms"
    config_section = "kiosk"

    def __init__(self) -> None:
        self.store: RoomStore | None = None

    def enabled(self, cfg: Any) -> bool:
        return True  # nothing runs; the folder decides (rooms.py)

    def build(self, ctx: FeatureContext, cfg: Any) -> Any | None:
        self.store = RoomStore(ctx.data_dir)
        return self.store

    def api_routes(self, router: APIRouter, deps: ApiDeps) -> None:
        store = self.store
        if store is None:
            return

        def kiosk_only(device: Any = Depends(deps.auth)) -> Any:  # noqa: B008
            if not getattr(device, "is_kiosk", False):
                raise HTTPException(403, "only for a kiosk device")
            return device

        @router.get("/kiosk/rooms")
        def rooms(device: Any = Depends(kiosk_only)) -> dict[str, Any]:  # noqa: B008
            return {"rooms": store.rooms()}

        def send(room: str, picture: str) -> Response:
            found = store.picture(room, picture)
            if found is None:
                raise HTTPException(404, "not found")
            data, media = found
            headers = {"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"}
            return Response(data, media_type=media, headers=headers)

        @router.get("/kiosk/rooms/{room}/{picture}")
        def room_picture(room: str, picture: str, device: Any = Depends(kiosk_only)) -> Response:  # noqa: B008
            return send(room, picture)

        # the app's Home section: every paired phone, like GET /home (a kiosk has its own routes above)
        @router.get("/home/rooms")
        def home_rooms(device: Any = Depends(deps.auth)) -> dict[str, Any]:  # noqa: B008
            return {"rooms": store.rooms_with_versions()}

        @router.get("/home/rooms/{room}/{picture}")
        def home_room_picture(room: str, picture: str, device: Any = Depends(deps.auth)) -> Response:  # noqa: B008
            return send(room, picture)
