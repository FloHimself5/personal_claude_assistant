"""Static kiosk page: `GET /kiosk` and `GET /kiosk/<asset>` from `kiosk/web/`.

No credentials in it (the page pairs with a one-time code and keeps its token in the browser), no
external requests, strict CSP. Only the files listed in `ASSETS` are served, looked up by exact name, so
no request path ever reaches the filesystem (path traversal has nothing to traverse)."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response

WEB = Path(__file__).parent / "web"
ASSETS: dict[str, str] = {
    "index.html": "text/html; charset=utf-8",
    "app.js": "text/javascript; charset=utf-8",
    "orb.js": "text/javascript; charset=utf-8",
    "orbgl.js": "text/javascript; charset=utf-8",
    "room.js": "text/javascript; charset=utf-8",
    "phones.js": "text/javascript; charset=utf-8",
    "glide.js": "text/javascript; charset=utf-8",
    "keyboard.js": "text/javascript; charset=utf-8",
    "idle.js": "text/javascript; charset=utf-8",
    "sky.js": "text/javascript; charset=utf-8",
    "scene.js": "text/javascript; charset=utf-8",
    "skydata.js": "text/javascript; charset=utf-8",
    "wakehook.js": "text/javascript; charset=utf-8",
    "tiles.js": "text/javascript; charset=utf-8",
    "idle.css": "text/css; charset=utf-8",
    "style.css": "text/css; charset=utf-8",
    "manrope.woff2": "font/woff2",  # SIL Open Font License, text beside it
    "manrope-OFL.txt": "text/plain; charset=utf-8",
}
CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data: blob:; "
    "font-src 'self'; "
    "media-src 'self' blob:; connect-src 'self'; base-uri 'none'; form-action 'none'; "
    "frame-ancestors 'none'"
)
HEADERS = {
    "Content-Security-Policy": CSP,
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "microphone=(self), camera=(), geolocation=()",
}


def kiosk_web_router() -> APIRouter:
    router = APIRouter()

    def serve(name: str) -> Response:
        media = ASSETS.get(name)
        if media is None:
            raise HTTPException(404, "not found")
        return Response((WEB / name).read_bytes(), media_type=media, headers=HEADERS)

    @router.get("/kiosk", include_in_schema=False)
    async def page() -> Response:
        return serve("index.html")

    @router.get("/kiosk/{asset}", include_in_schema=False)
    async def asset(asset: str) -> Response:
        return serve(asset)

    return router
