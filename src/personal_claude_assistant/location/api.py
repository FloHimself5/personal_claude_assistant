"""``POST /owntracks`` for the dashboard app: HTTP Basic auth (not the dashboard cookie), size cap,
rate limit, JSON validation. Always answers ``[]`` on success (OwnTracks expects a JSON array)."""

from __future__ import annotations

import base64
import binascii
import json
import logging
import secrets
import time
from collections.abc import Callable

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

from .owntracks import PayloadError, parse
from .service import LocationService

log = logging.getLogger(__name__)

PATH = "/owntracks"
REALM = 'Basic realm="owntracks"'


def check_basic(header: str | None, user: str, password: str) -> bool:
    """Constant-time check of an ``Authorization: Basic …`` header (both parts always compared)."""
    if not user or not password or not header:
        return False
    scheme, _, value = header.partition(" ")
    if scheme.lower() != "basic":
        return False
    try:
        raw = base64.b64decode(value.strip(), validate=True)
    except (binascii.Error, ValueError):
        return False
    got_user, sep, got_pw = raw.partition(b":")
    ok_user = secrets.compare_digest(got_user, user.encode())
    ok_pw = secrets.compare_digest(got_pw, password.encode())
    return bool(sep) & ok_user & ok_pw


class SlidingLimit:
    def __init__(self, per_minute: int, clock: Callable[[], float] = time.monotonic) -> None:
        self.per_minute, self.clock = per_minute, clock
        self.stamps: list[float] = []

    def allow(self) -> bool:
        now = self.clock()
        self.stamps = [t for t in self.stamps if now - t < 60]
        if len(self.stamps) >= self.per_minute:
            return False
        self.stamps.append(now)
        return True


def owntracks_router(
    service: LocationService,
    user: str,
    password: str,
    *,
    max_body: int = 64 * 1024,
    rate_per_minute: int = 60,
    clock: Callable[[], float] = time.monotonic,
) -> APIRouter:
    router = APIRouter()
    limit = SlidingLimit(rate_per_minute, clock)

    @router.post(PATH)
    async def owntracks(request: Request) -> Response:
        if not limit.allow():  # before auth: also slows down password guessing
            return JSONResponse({"error": "rate limited"}, status_code=429, headers={"Retry-After": "60"})
        if not check_basic(request.headers.get("authorization"), user, password):
            log.warning("owntracks: rejected request (bad or missing credentials)")
            return Response(status_code=401, headers={"WWW-Authenticate": REALM})
        declared = request.headers.get("content-length")
        if declared is not None and (not declared.isdigit() or int(declared) > max_body):
            return JSONResponse({"error": "body too large"}, status_code=413)
        body = bytearray()
        async for chunk in request.stream():
            body += chunk
            if len(body) > max_body:
                return JSONResponse({"error": "body too large"}, status_code=413)
        try:
            msg = parse(json.loads(body))
        except (ValueError, PayloadError) as e:  # JSONDecodeError is a ValueError
            log.info("owntracks: invalid payload (%s)", type(e).__name__)
            return JSONResponse({"error": "invalid payload"}, status_code=400)
        result = await service.ingest(msg)
        log.debug("owntracks: %s", result)
        return JSONResponse([])

    return router
