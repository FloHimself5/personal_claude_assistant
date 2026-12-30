"""The app on a phone that does not have it yet (or only a very old one): a page opened from a QR code.

The QR code holds ``…/api/v1/app/get#<code>``. The code is one-time and valid for 10 minutes like a pairing
code, but it only fetches the APK: it never pairs a device. It sits behind the ``#``, so it reaches no server
log, and a QR scanner's link preview does not use it up. The page trades it for a signed link (15 minutes, so
that a broken download can be repeated)."""

import asyncio
import hashlib
import hmac
import ipaddress
import json
import logging
import secrets
import time
from collections.abc import Callable
from datetime import datetime
from html import escape
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response

from .devices import CODE_TTL, Device, DeviceStore

log = logging.getLogger(__name__)

PAGE_PATH = "/api/v1/app/get"
APK_TYPE = "application/vnd.android.package-archive"
LINK_TTL = 900.0
WRONG_CODES_PER_MINUTE = 10
"""Per client; right codes do not count."""
NO_STORE = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}

TEXTS = {
    "en": {
        "title": "Get the Jarvis app",
        "intro": "For Android phones. The code works once.",
        "code": "Code",
        "button": "Download",
        "bad": "This code is wrong, used or too old. Ask for a new QR code.",
        "none": "This server has no app to offer yet.",
        "busy": "Too many attempts. Wait a minute and try again.",
        "failed": "No answer from the server. Check the connection and try again.",
        "ready": "Version {version} is loading. If nothing happens, tap Download again.",
        "s1": "Open the downloaded file.",
        "s2": "If Android asks, allow your browser to install apps, then go back.",
        "s3": "Tap Install. An app you already have keeps its data.",
        "s4": "New phone: open Jarvis and scan the pairing QR code.",
    },
    "de": {
        "title": "Die Jarvis-App holen",
        "intro": "Für Android-Handys. Der Code gilt einmal.",
        "code": "Code",
        "button": "Herunterladen",
        "bad": "Dieser Code ist falsch, benutzt oder zu alt. Lass dir einen neuen QR-Code zeigen.",
        "none": "Dieser Server hat noch keine App.",
        "busy": "Zu viele Versuche. Warte eine Minute und versuche es noch einmal.",
        "failed": "Keine Antwort vom Server. Prüfe die Verbindung und versuche es noch einmal.",
        "ready": "Version {version} wird geladen. Wenn nichts passiert, tippe noch einmal auf Herunterladen.",
        "s1": "Öffne die heruntergeladene Datei.",
        "s2": "Wenn Android fragt: Erlaube deinem Browser, Apps zu installieren, und geh zurück.",
        "s3": "Tippe auf Installieren. Eine vorhandene App behält ihre Daten.",
        "s4": "Neues Handy: Öffne Jarvis und scanne den QR-Code zum Koppeln.",
    },
}

STYLE = """
:root{color-scheme:dark}
body{margin:0;background:#0b0d11;color:#eceff4;font:17px/1.5 system-ui,sans-serif}
main{max-width:26rem;margin:0 auto;padding:3rem 1.25rem}
h1{font-size:1.6rem;line-height:1.2;margin:0 0 .5rem}
p,li,label{color:#aab2c0}
label{display:block;margin-top:1.5rem}
input{box-sizing:border-box;width:100%;margin:.4rem 0 1rem;padding:.8rem;border:0;border-radius:12px;
background:#1a1e26;color:#eceff4;font:600 1.3rem ui-monospace,monospace;letter-spacing:.12em}
button{width:100%;padding:.95rem;border:0;border-radius:12px;background:#7ab8ff;color:#08111d;
font:600 1.1rem system-ui}
button:disabled{opacity:.5}
input:focus-visible,button:focus-visible{outline:3px solid #eceff4;outline-offset:2px}
#msg{min-height:3em;color:#eceff4}
ol{padding-left:1.3rem}
"""

SCRIPT = """
const T=JSON.parse(document.getElementById('t').textContent),f=document.forms[0],
m=document.getElementById('msg'),b=f.querySelector('button'),i=document.getElementById('code');
let link='';
const take=()=>{const c=location.hash.slice(1);
if(c){i.value=c;link='';history.replaceState(null,'',location.pathname)}};
take();addEventListener('hashchange',take);
i.addEventListener('input',()=>{link=''});
f.addEventListener('submit',async e=>{e.preventDefault();
if(link){location.href=link;return}
b.disabled=true;m.textContent='';
try{const r=await fetch('get/link',{method:'POST',headers:{'Content-Type':'application/json'},
body:JSON.stringify({code:i.value})});
if(r.ok){const d=await r.json();link=d.url;
m.textContent=T.ready.replace('{version}',d.version);location.href=link}
else m.textContent=r.status===404?T.none:r.status===429?T.busy:T.bad}
catch(_){m.textContent=T.failed}
b.disabled=false});
"""


def download_link(public_url: str, code: str) -> str:
    return f"{public_url.rstrip('/')}{PAGE_PATH}#{code}"


def download_text(public_url: str, code: str, expires: float) -> str:
    until = datetime.fromtimestamp(expires).astimezone().strftime("%H:%M")
    lines = [
        "Get the Jarvis app on an Android phone: scan the QR code with its camera, or open the link there.",
        f"Link: `{download_link(public_url or '<dashboard.public_url>', code)}` "
        f"(one-time, valid {int(CODE_TTL // 60)} min, until {until})",
        "It only downloads the app. Pair a new phone afterwards with `/app pair`.",
    ]
    if not public_url:
        lines.insert(0, "Note: dashboard.public_url is empty; set it so the phone knows where to connect.")
    return "\n".join(lines)


async def apk_response(offer: Any) -> Response:
    """The offered APK as a file; 404 when there is none."""
    found = await asyncio.to_thread(offer.resolve) if offer is not None else None
    if found is None:
        raise HTTPException(404, "no update available")
    path, info = found
    return FileResponse(path, media_type=APK_TYPE, filename=f"jarvis-{info['version']}.apk", headers=NO_STORE)


def client_key(host: str | None) -> str:
    """Who is guessing. uvicorn has already put the client's address in place of the local proxy's (it
    believes ``X-Forwarded-For`` from loopback only). A public IPv6 network counts as one client: a single
    machine can use all its addresses. Private ones (a VPN) are different people's devices."""
    try:
        ip = ipaddress.ip_address((host or "").partition("%")[0])
    except ValueError:
        return host or ""
    if ip.version == 6 and ip.is_global:
        return str(ipaddress.ip_network((ip, 64), strict=False))
    return str(ip)


class WrongCodes:
    """Failed tries per client in the last minute."""

    def __init__(self, clock: Callable[[], float]) -> None:
        self.clock = clock
        self._tries: dict[str, list[float]] = {}

    def blocked(self, key: str) -> bool:
        now = self.clock()
        self._tries = {k: v for k, v in self._tries.items() if now - v[-1] < 60}
        recent = [t for t in self._tries.get(key, []) if now - t < 60]
        return len(recent) >= WRONG_CODES_PER_MINUTE

    def add(self, key: str) -> None:
        self._tries[key] = [*self._tries.get(key, []), self.clock()][-WRONG_CODES_PER_MINUTE:]


def page(accept_language: str) -> HTMLResponse:
    lang = "de" if accept_language.strip().lower().startswith("de") else "en"
    raw, nonce = TEXTS[lang], secrets.token_urlsafe(16)
    t = {k: escape(v) for k, v in raw.items()}
    data = json.dumps(raw).replace("<", "\\u003c")
    steps = "".join(f"<li>{t[k]}</li>" for k in ("s1", "s2", "s3", "s4"))
    html = (
        f'<!doctype html><html lang="{lang}"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<meta name="robots" content="noindex">'
        f'<title>{t["title"]}</title><style nonce="{nonce}">{STYLE}</style></head><body><main>'
        f"<h1>{t['title']}</h1><p>{t['intro']}</p>"
        f'<form><label for="code">{t["code"]}</label>'
        '<input id="code" required maxlength="20" autocomplete="off" autocapitalize="characters" '
        f'spellcheck="false"><button>{t["button"]}</button></form>'
        f'<p id="msg" role="status"></p><ol>{steps}</ol></main>'
        f'<script type="application/json" id="t" nonce="{nonce}">{data}</script>'
        f'<script nonce="{nonce}">{SCRIPT}</script></body></html>'
    )
    csp = (
        f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'; connect-src 'self'; "
        "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    )
    return HTMLResponse(
        html, headers={**NO_STORE, "Content-Security-Policy": csp, "Referrer-Policy": "no-referrer"}
    )


def add_download_routes(
    router: APIRouter,
    devices: DeviceStore,
    offer: Any,
    secret: bytes,
    device_auth: Callable[[Request], Device],
    *,
    clock: Callable[[], float] = time.monotonic,
    wall: Callable[[], float] = time.time,
) -> None:
    """``/app/get`` (page), ``/app/get/link`` (code -> signed link), ``/app/get/apk`` (the signed link) and
    ``/app/download-code`` (a paired phone asks for a code to show as a QR code)."""
    Authed = Annotated[Device, Depends(device_auth)]
    wrong = WrongCodes(clock)

    def sign(exp: int) -> str:
        return hmac.new(secret, f"app-apk:{exp}".encode(), hashlib.sha256).hexdigest()

    async def available() -> dict[str, Any]:
        info = await asyncio.to_thread(offer.info) if offer is not None else None
        if not info:
            raise HTTPException(404, "no app available")
        return info

    @router.get("/app/get", include_in_schema=False)
    async def get_page(request: Request) -> HTMLResponse:
        return page(request.headers.get("accept-language", ""))

    @router.post("/app/get/link")
    async def get_link(request: Request) -> JSONResponse:
        from .api import SMALL_BODY, read_json

        code = (await read_json(request, SMALL_BODY)).get("code")
        if not isinstance(code, str) or not code.strip():
            raise HTTPException(400, "code required")
        info = await available()  # before the code is used up
        who = client_key(request.client.host if request.client else None)
        # nothing is awaited from here on, so tries sent at once cannot slip past the count
        if wrong.blocked(who):
            raise HTTPException(429, "rate limited", headers={"Retry-After": "60"})
        if not devices.redeem_download(code):
            wrong.add(who)
            log.warning("app: rejected download code (bad, used or expired)")
            raise HTTPException(401, "invalid or expired code")
        exp = int(wall() + LINK_TTL)
        url = f"get/apk?exp={exp}&sig={sign(exp)}"  # relative to the page: any address or path prefix works
        return JSONResponse({"url": url, "version": info["version"], "size": info["size"]}, headers=NO_STORE)

    @router.get("/app/get/apk")
    async def get_apk(exp: int = 0, sig: str = "") -> Response:
        if not hmac.compare_digest(sign(exp).encode(), sig.encode()) or exp < wall():
            raise HTTPException(403, "invalid or expired link")
        return await apk_response(offer)

    @router.post("/app/download-code")
    async def download_code(device: Authed) -> JSONResponse:
        await available()
        code, expires = devices.new_download_code()
        return JSONResponse({"code": code, "path": PAGE_PATH, "expires": expires}, headers=NO_STORE)
