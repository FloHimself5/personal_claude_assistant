"""Loopback proxy between the browser on the screen machine and the remote server.

Why: `http://localhost` lets the browser use the microphone without a certificate, the page keeps the address
(and so its pairing and settings) it had when the server ran here, the server learns which screen the page is
on (`X-Jarvis-Screen`), and there is a page to show while the server is away.

It adds no rights: the page's own kiosk token passes through and the agent's token is never used here. It
listens on 127.0.0.1 only, answers only a loopback Host and Origin (no DNS rebinding, no other web page), and
passes on nothing but the kiosk page and the app API. `kiosk/pair/local` is refused: on the server's side that
route means "a browser on the server itself", which this is not."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from typing import Any

import aiohttp
from aiohttp import web
from yarl import URL

from ..kiosk.screens import HEADER
from ..kiosk.wifi import current_wifi, wifi_info
from .config import ScreenConfig

API = "/api/v1/"
AWAY = (502, 503, 504)  # what a reverse proxy in front of a stopped server answers
FORWARD = ("Authorization", "Content-Type", "Content-Length", "Accept", "Last-Event-ID", "Range")
RETURN = (
    "Content-Type",
    "Content-Length",
    "Content-Range",
    "Accept-Ranges",
    "Content-Disposition",
    "Content-Security-Policy",
    "Permissions-Policy",
    "Referrer-Policy",
    "X-Content-Type-Options",
    "Cache-Control",
    "Retry-After",
    "WWW-Authenticate",
)
TIMEOUT = aiohttp.ClientTimeout(total=None, connect=5, sock_read=120)
FAILURES = (aiohttp.ClientError, OSError, TimeoutError)
ASSET_PAUSE = 1.5

WAITING = """<!doctype html>
<html lang="{lang}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<meta http-equiv="refresh" content="5;url=/kiosk"><title>Jarvis</title>
<style>:root{{color-scheme:dark}}
body{{margin:0;height:100vh;display:flex;flex-direction:column;align-items:center;justify-content:center;
background:#0b0f14;color:#dfe6ee;font-family:system-ui,sans-serif;text-align:center}}
b{{font-size:20vmin;font-weight:500}}p{{font-size:4vmin;margin:1vmin 4vmin;color:#93a1b0}}</style></head>
<body><b>{clock}</b><p>{line}</p></body></html>"""
LINES = {
    "de": "Jarvis ist gerade nicht erreichbar. Ich versuche es weiter.",
    "en": "Jarvis cannot be reached right now. Still trying.",
}


def waiting_page(accept_language: str) -> web.Response:
    lang = "de" if accept_language.lower().startswith("de") else "en"
    text = WAITING.format(lang=lang, clock=time.strftime("%H:%M"), line=LINES[lang])
    headers = {
        "Cache-Control": "no-store",
        "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'",
    }
    return web.Response(text=text, status=503, content_type="text/html", headers=headers)


class Proxy:
    def __init__(
        self,
        cfg: ScreenConfig,
        session: aiohttp.ClientSession,
        screen: str,
        wifi: Callable[[], Awaitable[Any]] = current_wifi,
    ):
        self._cfg, self._http, self._screen, self._wifi = cfg, session, screen, wifi
        self._hosts = {f"{h}:{cfg.port}" for h in ("localhost", "127.0.0.1")}

    async def start(self) -> web.AppRunner:
        app = web.Application()
        app.router.add_route("*", "/{path:.*}", self.handle)
        # no access log: signed file links are credentials
        runner = web.AppRunner(app, access_log=None, handler_cancellation=True, shutdown_timeout=1.0)
        await runner.setup()
        await web.TCPSite(runner, "127.0.0.1", self._cfg.port).start()
        return runner

    async def handle(self, req: web.Request) -> web.StreamResponse:
        origin = req.headers.get("Origin")
        if req.host not in self._hosts or (origin and origin.removeprefix("http://") not in self._hosts):
            raise web.HTTPForbidden(text="only for the kiosk page on this machine")
        path = req.path
        # An <img> on any other page sends no Origin; its refused calls would use up the server's shared
        # limit for wrong tokens and lock out the phones for a minute.
        if path.startswith(API) and req.headers.get("Sec-Fetch-Site") in ("cross-site", "same-site"):
            raise web.HTTPForbidden(text="only for the kiosk page on this machine")
        if path == "/" and req.method == "GET":
            raise web.HTTPFound("/kiosk")
        page = path == "/kiosk"
        if ".." in path or path == API + "kiosk/pair/local":
            raise web.HTTPNotFound()
        if not (page or path.startswith(("/kiosk/", API))):
            raise web.HTTPNotFound()
        if self._cfg.wifi_qr and path == API + "kiosk/wifi" and req.method == "GET":
            return await self._local_wifi(req)
        # A page whose scripts failed to load would stay broken: hold them until the server is back.
        part = req.headers.get("Sec-Fetch-Dest") in ("script", "style", "font")
        while True:
            try:
                return await self._pass(req)
            except FAILURES:
                if not part:
                    break
                await asyncio.sleep(ASSET_PAUSE)
        if page:
            return waiting_page(req.headers.get("Accept-Language", ""))
        # The page has its own offline handling; let it see what it would see without a proxy: no answer.
        if req.transport is not None:
            req.transport.abort()
        return web.Response(status=502)

    def _head(self, req: web.Request) -> dict[str, str]:
        head = {k: req.headers[k] for k in FORWARD if k in req.headers}
        head[HEADER] = self._screen
        head["Forwarded"] = "for=_kiosk-screen"  # never "a local browser" to the server (kiosk_local.py)
        return head

    async def _pass(self, req: web.Request) -> web.StreamResponse:
        """One request to the server and its answer, streamed. Raises only before the answer began."""
        async with self._http.request(
            req.method,
            URL(self._cfg.server + req.raw_path, encoded=True),
            headers=self._head(req),
            data=req.content if req.can_read_body else None,
            timeout=TIMEOUT,
            allow_redirects=False,
        ) as up:
            if up.status in AWAY:
                raise ConnectionError("server away")
            out = web.StreamResponse(status=up.status)
            for name in RETURN:
                if name in up.headers:
                    out.headers[name] = up.headers[name]
            await out.prepare(req)
            try:
                async for chunk in up.content.iter_any():
                    await out.write(chunk)
                await out.write_eof()
            except FAILURES:
                if req.transport is not None:  # cut it off, so half an answer does not look complete
                    req.transport.abort()
            return out

    async def _local_wifi(self, req: web.Request) -> web.Response:
        """This machine's Wi-Fi, for a caller the server accepts; the password stays on this machine."""
        try:
            async with self._http.get(
                self._cfg.server + API + "status",
                headers=self._head(req),  # with the screen's name, else the server unlinks the page
                timeout=aiohttp.ClientTimeout(total=10),
                allow_redirects=False,
            ) as r:
                status = r.status
        except FAILURES:
            status = 404
        if status != 200:
            raise web.HTTPUnauthorized() if status == 401 else web.HTTPNotFound()
        info = await self._wifi()
        if info is None:
            raise web.HTTPNotFound()
        return web.json_response(wifi_info(info), headers={"Cache-Control": "no-store"})
