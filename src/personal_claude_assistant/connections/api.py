"""Phone-API routes of the connections feature (mounted under /api/v1 with the device auth)."""

import logging
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request

from ..app_api.api import read_json
from .mail import MailError
from .phone_calendar import SyncError
from .service import SERVICES, ConnectionsService

log = logging.getLogger("assistant")

SYNC_BODY = 4 * 1024 * 1024
SMALL_BODY = 32 * 1024


def add_routes(router: APIRouter, auth: Any, svc: ConnectionsService) -> None:
    Authed = Annotated[Any, Depends(auth)]

    def known(name: str) -> str:
        if name not in SERVICES:
            raise HTTPException(404, f"unknown service {name!r} ({', '.join(SERVICES)})")
        return name

    @router.get("/connections")
    async def get_connections(device: Authed) -> dict[str, Any]:
        return svc.status()

    @router.get("/connections/mail")
    async def get_mail(device: Authed) -> dict[str, Any]:
        return svc.mail_status()  # provider + connected; never the password

    @router.post("/connections/mail")
    async def post_mail(request: Request, device: Authed) -> dict[str, Any]:
        data = await read_json(request, SMALL_BODY)
        try:
            out = await svc.save_mail(data)
        except MailError as e:
            raise HTTPException(400, str(e)) from None
        log.info("app: mail account linked (%s)", out["provider"])  # no user, no password
        return out

    @router.post("/connections/{name}")
    async def post_connection(name: str, request: Request, device: Authed) -> dict[str, Any]:
        known(name)
        data = await read_json(request, SMALL_BODY)
        try:
            return svc.save(name, data)
        except ValueError as e:
            raise HTTPException(400, str(e)) from None

    @router.delete("/connections/{name}")
    async def delete_connection(name: str, device: Authed) -> dict[str, Any]:
        known(name)
        gone = await svc.disconnect(name)
        log.info("app: %s disconnected (deleted: %s)", name, ", ".join(gone))
        return {"ok": True, "deleted": gone, "status": svc.status_of(name)}

    @router.post("/calendar/sync")
    async def calendar_sync(request: Request, device: Authed) -> dict[str, Any]:
        data = await read_json(request, SYNC_BODY)
        try:
            out = svc.sync_calendar(data)
        except SyncError as e:
            raise HTTPException(400, str(e)) from None
        log.info("app: calendar sync from %r: %s", device.name, out)
        return out

    @router.get("/commands")
    async def pending_commands(device: Authed) -> dict[str, Any]:
        """Queued commands the phone has not acked (ask on every event-stream connect)."""
        return {"commands": svc.commands.pending()}

    @router.post("/commands/{command_id}/ack")
    async def ack_command(command_id: str, request: Request, device: Authed) -> dict[str, Any]:
        data = await read_json(request, SMALL_BODY)
        result = data.get("result", data)
        if not isinstance(result, dict):
            raise HTTPException(400, "result must be an object")
        if not svc.commands.ack(command_id, result):
            raise HTTPException(404, "unknown or expired command")
        return {"ok": True}

    @router.post("/home/hue/pair")
    async def hue_pair(device: Authed) -> dict[str, Any]:
        return await svc.hue.start()

    @router.get("/home/hue/pair")
    async def hue_pair_status(device: Authed) -> dict[str, Any]:
        return svc.hue.status()
