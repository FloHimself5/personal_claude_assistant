"""``/api/v1`` for the companion app, mounted on the dashboard server. Bearer device tokens (not the
dashboard cookie), per-device rate limits, body caps. Documented in docs/app-api.md."""

import asyncio
import hashlib
import hmac
import inspect
import json
import logging
import math
import re
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from datetime import datetime, timedelta
from pathlib import Path
from typing import Annotated, Any, Protocol

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse

from ..channels.app_ch import AppChannel
from ..core.driving import DrivingState
from ..core.feature import ApiDeps
from ..core.interfaces import Attachment
from ..core.kiosk import KIOSK_LANGS, kiosk_chat_id, set_kiosk_lang
from ..core.notice import LANGUAGES, save_app_language, save_app_notifications, stored_notifications
from ..location.api import SlidingLimit
from ..location.owntracks import PayloadError, parse
from ..media.stt_text import clean_lang
from ..util.clock import written_at
from . import help as help_request
from .devices import Device, DeviceStore
from .download import add_download_routes, apk_response
from .inbox_state import InboxState
from .kiosk_local import PER_MINUTE as LOCAL_PAIR_PER_MINUTE
from .kiosk_local import LocalKioskPairing, is_local_request
from .kiosk_routes import check_kiosk_request
from .release import UpdateOffer, effective_channel
from .update import ApkSource, ApkWatcher

log = logging.getLogger(__name__)

PREFIX = "/api/v1"
APP_VERSION_HEADER = "X-App-Version"
"""Optional request header with the app's version name (recorded per device, shown to the admin)."""
SMALL_BODY = 4 * 1024
COMMUTE_TTL = 300.0
CHAT_BODY = 64 * 1024
MAX_TEXT = 16000
LATE = timedelta(minutes=2)
"""A chat message typed at least this long before it arrives says when it was written."""
FILE_TTL = 900.0
PAIR_PER_MINUTE = 10
FAILED_AUTH_PER_MINUTE = 30
MULTIPART_SLACK = 64 * 1024
MAX_UPLOAD_FILES = 10
"""Files per `POST /upload` (one chat message; their total counts against `max_upload`)."""
DASHBOARD_SESSIONS_PER_MINUTE = 6


class DashboardLogin(Protocol):
    """``dashboard.sessions.WebSessions``: issues one-time ``/app-login`` nonces bound to a device."""

    def issue_nonce(self, device_id: int) -> str: ...


class HealthSink(Protocol):
    """``health.app.HealthIngest``: stores days/sessions/HR/SpO2 pushed from Health Connect."""

    def ingest(self, up: Any) -> dict[str, int]: ...

    def summary(self) -> dict[str, Any]: ...


class WidgetSource(Protocol):
    """``app_api.widgets.WidgetFeed``: cached compact JSON for the home-screen widgets."""

    async def get(self, *, force: bool = False) -> dict[str, Any]: ...


class TodaySource(Protocol):
    """``app_api.today.TodayFeed``: cached time-ordered timeline of today's items."""

    async def get(self, *, force: bool = False) -> dict[str, Any]: ...


class HomeControl(Protocol):
    """``smarthome.service.HomeService``: Hue state and actions (raise HueError/ValueError/LookupError)."""

    async def status_json(self, force: bool = False) -> dict[str, Any]: ...

    async def set_by_id(
        self,
        rtype: str,
        rid: str,
        on: bool | None = None,
        brightness: float | None = None,
        color: str | None = None,
        ct: Any = None,
    ) -> str: ...

    async def scene_by_id(self, sid: str) -> str: ...

    async def glide_by_id(
        self,
        targets: list[tuple[str, str]],
        on: bool,
        palette: str | None = None,
        speed: str | None = None,
    ) -> str: ...


class JobControl(Protocol):
    """``delegation.manager.JobManager``: `live` (LiveJobs) for the agents strip, `cancel(id)`."""

    live: Any

    async def cancel(self, job_id: str) -> bool: ...


class LocationIngest(Protocol):
    """The parts of ``LocationService`` the app API uses (zones/pause endpoints need the full service)."""

    async def ingest(self, msg: Any) -> str: ...


async def _confirmed(text: str, options: list[str]) -> str:
    """The app already asked the user (in-app dialog), so the server-side confirmation is a yes."""
    return options[0]


def _opt_float(data: dict[str, Any], key: str) -> float | None:
    v = data.get(key)
    if v is None:
        return None
    if isinstance(v, bool) or not isinstance(v, int | float):
        raise HTTPException(400, f"{key} must be a number")
    return float(v)


def _safe_name(name: str) -> str:
    name = re.sub(r"[^\w.\-]+", "_", Path(name).name).strip("._") or "file"
    return name[-80:]


async def read_capped(request: Request, cap: int) -> bytes:
    declared = request.headers.get("content-length")
    if declared is not None and (not declared.isdigit() or int(declared) > cap):
        raise HTTPException(413, "body too large")
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > cap:
            raise HTTPException(413, "body too large")
    return bytes(body)


async def read_json(request: Request, cap: int) -> dict[str, Any]:
    try:
        data = json.loads(await read_capped(request, cap) or b"null")
    except ValueError:
        raise HTTPException(400, "invalid JSON") from None
    if not isinstance(data, dict):
        raise HTTPException(400, "expected a JSON object")
    return data


def instance_row(r: dict[str, Any]) -> dict[str, Any]:
    """One instance of `instances/ops.overview` as the app's Server tab shows it (counts only)."""
    s = r.get("summary") or {}
    errors = s.get("errors_24h") or 0
    failing = s.get("doctor_failing") or 0
    issues = (1 if r.get("enabled") and not r.get("up") else 0) + (1 if errors else 0) + int(failing)
    return {
        "name": r["name"],
        "person": r.get("person") or "",
        "role": r.get("role") or "",
        "up": bool(r.get("up")),
        "enabled": bool(r.get("enabled")),
        "version": s.get("version") or "",
        "errors_24h": errors,
        "jobs_active": s.get("jobs_active") or 0,
        "doctor_failing": failing,
        "app_versions": s.get("app_versions") or [],
        "issues": issues,
    }


WIFI_CACHE_SECONDS = 20.0


def app_api_router(
    channel: AppChannel,
    devices: DeviceStore,
    *,
    version: str = "0",
    instance: dict[str, str] | None = None,
    role: str = "admin",
    admin_name: str = "",
    location: LocationIngest | None = None,
    inbox: Path | None = None,
    max_upload: int = 20 * 1024 * 1024,
    location_body: int = 64 * 1024,
    rate_per_minute: int = 120,
    apk_path: Path | None = None,
    apk: Any | None = None,
    release_data_dir: Path | None = None,
    update_channel: str | None = None,
    features: dict[str, bool] | None = None,
    dashboard: DashboardLogin | None = None,
    health: HealthSink | None = None,
    health_summary: Callable[[], dict[str, Any]] | None = None,
    widgets: WidgetSource | None = None,
    today: TodaySource | None = None,
    home: HomeControl | None = None,
    kitchen: Any | None = None,
    jobs: JobControl | None = None,
    commute: Any | None = None,
    messages: Any | None = None,
    todos: Any | None = None,
    briefing: Callable[[], dict[str, Any]] | None = None,
    brief_prefs: Any | None = None,
    extra_routes: Sequence[Callable[[APIRouter, Any], None]] = (),
    set_home: Callable[[dict[str, Any]], Awaitable[dict[str, Any]]] | None = None,
    on_ingest: Callable[[str, str], None] | None = None,
    clock: Callable[[], float] = time.monotonic,
    wall: Callable[[], float] = time.time,
    ping_every: float = 15.0,
    settings_file: Path | None = None,
    driving_file: Path | None = None,
    notice_defaults: tuple[str, list[str]] | None = None,
    admin_ops: Any | None = None,
    inbox_sources: Sequence[Callable[[], list[dict[str, Any]]]] = (),
    inbox_answerers: Sequence[Callable[[str, dict[str, Any]], Awaitable[str | None]]] = (),
    inbox_rules: Any | None = None,
    glance: Callable[[str], Awaitable[dict[str, Any]]] | None = None,
    display: Any | None = None,
    guest_wifi: Any | None = None,
    wifi_current: Callable[[], Awaitable[Any]] | None = None,
    local_pairing: LocalKioskPairing | None = None,
    screens: Any | None = None,
    wall_todos: Callable[[], dict[str, Any]] | None = None,
    kiosk_only: bool = False,
) -> APIRouter:
    """`kiosk_only`: the household's instance; a device that is not a kiosk gets nothing (403)."""
    router = APIRouter(prefix=PREFIX)
    pair_limit = SlidingLimit(PAIR_PER_MINUTE, clock)
    failed_auth = SlidingLimit(FAILED_AUTH_PER_MINUTE, clock)
    local_pair_limit = SlidingLimit(LOCAL_PAIR_PER_MINUTE, clock)
    per_device: dict[int, SlidingLimit] = {}
    session_limit: dict[int, SlidingLimit] = {}
    secret = channel.log.secret()
    wifi_cache: dict[str, tuple[float, Any]] = {}  # kiosk.guest_wifi source=current, WIFI_CACHE_SECONDS

    def limited() -> HTTPException:
        return HTTPException(429, "rate limited", headers={"Retry-After": "60"})

    def device_auth(request: Request) -> Device:
        now = clock()
        failed_auth.stamps = [t for t in failed_auth.stamps if now - t < 60]
        if len(failed_auth.stamps) >= FAILED_AUTH_PER_MINUTE:
            raise limited()  # too many bad tokens lately: slow down guessing
        scheme, _, token = (request.headers.get("authorization") or "").partition(" ")
        device = devices.authenticate(token.strip()) if scheme.lower() == "bearer" else None
        if device is None:
            failed_auth.allow()
            raise HTTPException(401, "invalid or revoked token", headers={"WWW-Authenticate": "Bearer"})
        if device.user_id != channel.user_id:
            raise HTTPException(403, "device belongs to another user")
        if kiosk_only and not device.is_kiosk:
            raise HTTPException(403, "only for the shared display")
        if device.is_kiosk:  # deny by default: only the routes on the kiosk allow-list
            check_kiosk_request(request, PREFIX)
            if screens is not None:  # which screen machine the page is on (kiosk/screens.py)
                screens.note(device, request.headers)
        lim = per_device.setdefault(device.id, SlidingLimit(rate_per_minute, clock))
        if not lim.allow():
            raise limited()
        if app_ver := request.headers.get(APP_VERSION_HEADER, "").strip():
            devices.set_app_version(device.id, app_ver)  # for the admin's Instances page (counts only)
        return device

    Authed = Annotated[Device, Depends(device_auth)]

    def chat_of(device: Device) -> str:
        """The chat a device reads and writes: the owner's, or a kiosk's own one."""
        return kiosk_chat_id(device.id) if device.is_kiosk else channel.chat_id

    # ---- signed file URLs --------------------------------------------------------------------

    def sign(file_id: str, exp: int) -> str:
        return hmac.new(secret, f"{file_id}.{exp}".encode(), hashlib.sha256).hexdigest()

    def file_url(file_id: str) -> str:
        exp = int(wall() + FILE_TTL)
        return f"{PREFIX}/files/{file_id}?exp={exp}&sig={sign(file_id, exp)}"

    def with_urls(message: dict[str, Any]) -> dict[str, Any]:
        files = [{**f, "url": file_url(f["id"])} if f.get("id") else f for f in message.get("files", [])]
        out = {**message, "files": files}
        if (audio := message.get("audio")) and audio.get("id"):
            out["audio"] = {**audio, "url": file_url(audio["id"])}
        return out

    def present_event(e: dict[str, Any]) -> dict[str, Any]:
        data = e["data"]
        if e["type"] in ("message.created", "message.edited"):
            data = with_urls(data)
        return {**e, "data": data}

    # ---- endpoints ---------------------------------------------------------------------------

    @router.post("/pair")
    async def pair(request: Request) -> JSONResponse:
        if not pair_limit.allow():
            raise limited()
        data = await read_json(request, SMALL_BODY)
        code, name = data.get("code"), data.get("device_name")
        if not isinstance(code, str) or not isinstance(name, str) or not code.strip():
            raise HTTPException(400, "code and device_name required")
        result = devices.redeem(code, name)
        if result is None:
            log.warning("app: rejected pairing attempt (bad, used or expired code)")
            raise HTTPException(401, "invalid or expired code")
        token, device = result
        log.info("app: paired device %r", device.name)
        return JSONResponse({"token": token, "device": {"name": device.name}, "user": device.user_id})

    @router.post("/kiosk/pair/local")
    async def kiosk_pair_local(request: Request) -> JSONResponse:
        """Self-healing kiosk pairing, only for a local browser (`app_api/kiosk_local.py`); 404 otherwise."""
        peer = request.client.host if request.client else None
        if local_pairing is None or not is_local_request(peer, request.headers, local_pairing.port):
            raise HTTPException(404, "Not Found")
        if not local_pair_limit.allow():
            raise limited()
        raw = await read_capped(request, SMALL_BODY)
        data: Any = {}
        if raw.strip():
            try:
                data = json.loads(raw)
            except ValueError:
                raise HTTPException(400, "invalid JSON") from None
        name = data.get("name", "kiosk") if isinstance(data, dict) else None
        if not isinstance(name, str):
            raise HTTPException(400, "name must be a string")
        token, device = devices.pair_local_kiosk(channel.user_id, name)
        log.info("app: auto-paired local kiosk %r", device.name)
        if local_pairing.audit is not None:
            local_pairing.audit(device.name)
        return JSONResponse(
            {"token": token, "device": {"name": device.name, "role": device.role}, "user": device.user_id}
        )

    @router.get("/status")
    async def status(device: Authed) -> dict[str, Any]:
        if device.is_kiosk:  # ping only: no owner id, features, instance or role details
            return {
                "ok": True,
                "name": "jarvis",
                "ready": channel.ready,
                "device": device.name,
                "kiosk": True,
            }
        return {
            "ok": True,
            "name": "jarvis",
            "version": version,
            "user": device.user_id,
            "device": device.name,
            "ready": channel.ready,
            "features": {
                "chat": True,
                "upload": inbox is not None,
                "location": location is not None,
                "dashboard": dashboard is not None,
                "health": health is not None,
                "widgets": widgets is not None,
                "today": today is not None,
                "home": home is not None,
                "kitchen": kitchen is not None,
                "jobs": jobs is not None,
                "commute": commute is not None,
                "messages": messages is not None,
                "todos": todos is not None,
                "briefing": briefing is not None,
                **(features or {}),
            },
            "max_upload_bytes": max_upload if inbox is not None else 0,
            "instance": dict(instance or {"name": "", "color": ""}),
            "role": role,
            "admin_name": admin_name,
        }

    def need_ready() -> None:
        if not channel.ready:
            raise HTTPException(503, "assistant is not ready")

    if apk is None and apk_path is not None:
        apk = ApkSource(apk_path)
    offer: UpdateOffer | None = None
    if apk is not None:  # without a release store there is only the newest app
        chan = effective_channel(update_channel) if release_data_dir is not None else "every"
        offer = UpdateOffer(apk, release_data_dir or Path(), chan, version)
    apk_watch = ApkWatcher(offer, channel) if offer is not None else None
    add_download_routes(router, devices, offer, secret, device_auth, clock=clock, wall=wall)

    @router.get("/app/update")
    async def app_update(device: Authed) -> dict[str, Any]:
        info = await asyncio.to_thread(offer.info) if offer else None
        named = offer is not None and release_data_dir is not None
        extra = {"channel": offer.channel, "channel_label": offer.label} if named else {}
        return {**info, **extra} if info else {"available": False, **extra}

    @router.get("/app/apk")
    async def app_apk(device: Authed) -> Response:
        return await apk_response(offer)

    @router.post("/chat")
    async def chat(request: Request, device: Authed) -> dict[str, Any]:
        data = await read_json(request, CHAT_BODY)
        text, cid = data.get("text"), data.get("client_msg_id")
        if not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT:
            raise HTTPException(400, f"text required (max {MAX_TEXT} chars)")
        if cid is not None and (not isinstance(cid, str) or len(cid) > 100):
            raise HTTPException(400, "client_msg_id must be a short string")
        reply_to = data.get("reply_to")
        if reply_to is not None and (not isinstance(reply_to, str) or len(reply_to) > 40):
            raise HTTPException(400, "reply_to must be a message id")
        need_ready()
        own = chat_of(device)
        now = datetime.now()
        written = written_at(data.get("at"), now)  # typed offline: "tomorrow" counts from then
        if device.is_kiosk:
            set_kiosk_lang(f"app:{own}", data.get("lang"))
        return {
            "message": with_urls(
                await channel.incoming(
                    device.user_id,
                    text,
                    cid,
                    reply_to=reply_to,
                    chat_id=own,
                    written=written if now - written >= LATE else None,
                )
            )
        }

    @router.post("/chat/stop")
    async def chat_stop(device: Authed) -> dict[str, Any]:
        """Stop button: cancels the chat turn(s) running now. `{"ok": true, "stopped": <count>}`."""
        need_ready()
        return {
            "ok": True,
            "stopped": channel.stop_turn(kiosk_chat_id(device.id) if device.is_kiosk else None),
        }

    @router.post("/chat/feedback")
    async def chat_feedback(request: Request, device: Authed) -> dict[str, Any]:
        """Thumbs on a Jarvis reply: {message_id, rating: 1 | -1 | 0 (clear), note?}. Kept in the instance db;
        the weekly review reads the thumbs-down turns."""
        data = await read_json(request, SMALL_BODY)
        mid, rating, note = data.get("message_id"), data.get("rating"), data.get("note") or ""
        if not isinstance(mid, str | int) or isinstance(mid, bool):
            raise HTTPException(400, "message_id required")
        if rating not in (-1, 0, 1) or isinstance(rating, bool):
            raise HTTPException(400, "rating must be 1, -1 or 0")
        if not isinstance(note, str) or len(note) > 500:
            raise HTTPException(400, "note must be a short string")
        if not channel.log.set_feedback(channel.chat_id, mid, rating, note.strip()):
            raise HTTPException(404, "no such reply")
        return {"ok": True, "rating": rating}

    @router.post("/help-request")
    async def help_request_route(request: Request, device: Authed) -> dict[str, Any]:
        """User instances: ``{topic, text}`` (topic from ``help.TOPICS``, text required, max 1000 chars)
        goes to the admin as one message with a status note (app/server version). An empty body sends the
        status note only (older apps)."""
        if messages is None or not admin_name:
            raise HTTPException(404, "no admin to ask")
        try:
            raw = await read_capped(request, SMALL_BODY)
            try:
                data = json.loads(raw) if raw.strip() else {}
            except ValueError:
                raise HTTPException(400, "invalid JSON") from None
            if not isinstance(data, dict):
                raise HTTPException(400, "expected a JSON object")
            topic, text = help_request.parse(data)
        except help_request.HelpRequestError as e:
            raise HTTPException(400, str(e)) from e
        app_ver = request.headers.get(APP_VERSION_HEADER, "").strip()[:40]
        body = help_request.build(topic, text, app_ver, version)
        try:
            _, confirmation = messages.send(admin_name, body)
        except (ValueError, LookupError) as e:
            raise HTTPException(404, str(e)) from e
        return {"ok": True, "message": confirmation}

    @router.post("/dashboard-session")
    async def dashboard_session(request: Request, device: Authed) -> dict[str, Any]:
        """A one-time, 60 s login link for the dashboard (the app opens it in its WebView)."""
        if dashboard is None:
            raise HTTPException(404, "the dashboard is not available")
        lim = session_limit.setdefault(device.id, SlidingLimit(DASHBOARD_SESSIONS_PER_MINUTE, clock))
        if not lim.allow():
            raise limited()
        path = f"/app-login?t={dashboard.issue_nonce(device.id)}"
        base = str(request.base_url).rstrip("/")
        return {"path": path, "url": base + path, "expires_in": 60}

    @router.post("/actions")
    async def actions(request: Request, device: Authed) -> dict[str, Any]:
        data = await read_json(request, SMALL_BODY)
        mid, aid = data.get("message_id"), data.get("action_id")
        if not isinstance(mid, str | int) or not isinstance(aid, str) or not aid:
            raise HTTPException(400, "message_id and action_id required")
        need_ready()
        result = await channel.click(device.user_id, str(mid), aid)
        if result == "unknown":
            raise HTTPException(404, "no such message or button")
        if result == "used":
            raise HTTPException(409, "already done")
        if result == "expired":
            raise HTTPException(410, "expired, ask again")
        return {"ok": True}

    @router.get("/messages")
    async def get_messages(device: Authed, before: int | None = None, limit: int = 50) -> dict[str, Any]:
        limit = max(1, min(limit, 100))
        rows = channel.log.history(chat_of(device), before, limit)
        return {
            "messages": [with_urls(channel.present(m)) for m in rows],
            "last_event_id": channel.log.last_event_id(),
        }

    @router.delete("/messages/{message_id}")
    async def delete_chat_message(message_id: int, device: Authed) -> dict[str, Any]:
        """Remove one chat message (soft delete, all devices get `message.deleted`). Idempotent: a
        message that is already gone answers `{"ok": true, "deleted": false}`."""
        existed = channel.log.message(channel.chat_id, message_id) is not None
        await channel.delete_message(channel.chat_id, str(message_id))
        return {"ok": True, "deleted": existed}

    @router.get("/messages/latest")
    async def latest_message(device: Authed) -> dict[str, Any]:
        """Last message received from another Jarvis: {message: {id, person, text, at, unread}|null}."""
        if messages is None:
            raise HTTPException(404, "messages are disabled (messages.enabled)")
        return messages.latest()

    @router.post("/messages/send")
    async def send_message(request: Request, device: Authed) -> dict[str, Any]:
        """`{text, to?}` sends a message to another Jarvis (`to` = instance or person name; optional when
        there is exactly one other member). `{ok, message, to}`; `404` unknown recipient."""
        if messages is None:
            raise HTTPException(404, "messages are disabled (messages.enabled)")
        data = await read_json(request, SMALL_BODY)
        text = str(data.get("text", "")).strip()
        if not text:
            raise HTTPException(400, "text required")
        to = str(data.get("to") or "").strip()
        if not to:
            others = list(messages.others)
            if len(others) != 1:
                raise HTTPException(400, "say who the message is for")
            to = others[0]
        try:
            msg, confirmation = messages.send(to, text)
        except (ValueError, LookupError) as e:
            raise HTTPException(404, str(e)) from None
        return {"ok": True, "message": confirmation, "to": messages.person(msg.to_instance)}

    @router.post("/upload")
    async def upload(request: Request, device: Authed) -> dict[str, Any]:
        if inbox is None:
            raise HTTPException(404, "uploads are disabled (media.enabled)")
        declared = request.headers.get("content-length")
        if declared is None:
            raise HTTPException(411, "Content-Length required")
        if not declared.isdigit() or int(declared) > max_upload + MULTIPART_SLACK:
            raise HTTPException(413, "file too large")
        need_ready()
        form = await request.form(max_files=MAX_UPLOAD_FILES, max_fields=4)
        try:
            files = [f for f in form.getlist("file") if not isinstance(f, str)]
            if not files:
                raise HTTPException(400, "multipart field 'file' required")
            text = form.get("text") or ""
            voice_lang = None
            cid = form.get("client_msg_id")
            if device.is_kiosk:  # voice only: one audio clip, never documents or images
                if len(files) != 1 or not (files[0].content_type or "").startswith("audio/"):
                    raise HTTPException(415, "a kiosk may upload one voice message (audio) only")
                text = ""
                set_kiosk_lang(f"app:{chat_of(device)}", form.get("lang"))
                voice_lang = clean_lang(form.get("lang"))
            if not isinstance(text, str) or len(text) > MAX_TEXT:
                raise HTTPException(400, "text too long")
            atts, total = [], 0
            inbox.mkdir(parents=True, exist_ok=True)
            for file in files:
                content = await file.read(max_upload + 1)
                total += len(content)
                if total > max_upload:
                    for a in atts:  # don't leave a partial batch in the inbox
                        Path(a.path).unlink(missing_ok=True)
                    raise HTTPException(413, "file too large")
                name = _safe_name(file.filename or "upload")
                dest = inbox / f"{time.strftime('%Y%m%d-%H%M%S')}_{uuid.uuid4().hex[:6]}_{name}"
                dest.write_bytes(content)
                atts.append(
                    Attachment(name, "", file.content_type, len(content), path=str(dest), lang=voice_lang)
                )
        finally:
            await form.close()
        cid = cid if isinstance(cid, str) and len(cid) <= 100 else None
        own = chat_of(device)
        return {"message": with_urls(await channel.incoming(device.user_id, text, cid, atts, chat_id=own))}

    @router.post("/location")
    async def post_location(request: Request, device: Authed) -> Response:
        if location is None:
            raise HTTPException(404, "location is disabled (location.enabled)")
        try:
            msg = parse(json.loads(await read_capped(request, location_body)))
        except (ValueError, PayloadError):
            return JSONResponse({"error": "invalid payload"}, status_code=400)
        await location.ingest(msg)
        if on_ingest is not None:
            on_ingest("location", "position update")
        return JSONResponse([])

    @router.post("/health")
    async def post_health(request: Request, device: Authed) -> dict[str, Any]:
        """Health Connect summaries + sessions/HR/SpO2 from the app; idempotent per date/timestamp."""
        from ..health.app import BODY_CAP, PayloadError, parse_upload

        if health is None:
            log.info("app: health upload from %r refused: health sync is disabled", device.name)
            raise HTTPException(404, "health sync is disabled (health.enabled, provider app|auto)")
        data = await read_json(request, BODY_CAP)
        try:
            up = parse_upload(data)
        except PayloadError as e:
            log.warning("app: health upload from %r rejected: %s", device.name, e)
            raise HTTPException(400, str(e)) from None
        received = {
            "days": len(up.days),
            "sleep_sessions": len(up.sleep),
            "heart_rate_5min": len(up.hr),
            "spo2": len(up.spo2),
        }
        counts = health.ingest(up)
        if on_ingest is not None:
            on_ingest("health", f"{received['days']} days")
        log.info("app: health sync from %r: received %s, stored %s", device.name, received, counts)
        return {"ok": True, "stored": counts}

    @router.get("/health/summary")
    async def get_health_summary(device: Authed) -> dict[str, Any]:
        """Sleep / steps / resting HR / weight for the Health cards; no data -> null fields."""
        from ..health.query import summary

        if health is not None:
            return {**health.summary(), "enabled": True}
        if health_summary is not None:  # provider zepp: no upload sink, but the archive holds the cloud days
            return {**health_summary(), "enabled": True}
        return {**summary(None), "enabled": False}

    def need_location() -> Any:
        if location is None:
            raise HTTPException(404, "location is disabled (location.enabled)")
        return location

    def pause_state(svc: Any) -> dict[str, Any]:
        until = svc.paused_until()
        return {"paused": until is not None, "paused_until": None if until in (None, math.inf) else until}

    @router.get("/zones")
    async def get_zones(device: Authed) -> dict[str, Any]:
        svc = need_location()
        zones = [
            {"name": z.name, "lat": z.lat, "lon": z.lon, "radius_m": z.radius_m, "source": z.source}
            for z in svc.zones()
        ]
        return {"zones": zones, **pause_state(svc)}

    @router.post("/zones")
    async def post_zone(request: Request, device: Authed) -> dict[str, Any]:
        svc = need_location()
        data = await read_json(request, SMALL_BODY)
        name = data.get("name")
        if not isinstance(name, str) or not name.strip():
            raise HTTPException(400, "name required")
        lat, lon, radius = _opt_float(data, "lat"), _opt_float(data, "lon"), _opt_float(data, "radius_m")
        text = await svc.set_zone(name, _confirmed, 150.0 if radius is None else radius, lat, lon)
        if not text.startswith("Saved place"):
            raise HTTPException(400, text)
        log.info("app: saved a place from device %r", device.name)  # the place's name stays out of the log
        return {"ok": True, "text": text}

    @router.post("/location/pause")
    async def location_pause(request: Request, device: Authed) -> dict[str, Any]:
        svc = need_location()
        raw = await read_capped(request, SMALL_BODY)
        try:
            data = json.loads(raw) if raw.strip() else {}
        except ValueError:
            raise HTTPException(400, "invalid JSON") from None
        if not isinstance(data, dict):
            raise HTTPException(400, "expected a JSON object")
        hours = _opt_float(data, "hours")
        if hours is not None and not 0 < hours <= 24 * 365:
            raise HTTPException(400, "hours must be > 0")
        text = svc.pause(hours)
        return {"ok": True, "text": text, **pause_state(svc)}

    @router.post("/location/resume")
    async def location_resume(device: Authed) -> dict[str, Any]:
        svc = need_location()
        return {"ok": True, "text": svc.resume(), **pause_state(svc)}

    @router.get("/widgets")
    async def get_widgets(device: Authed, refresh: int = 0) -> dict[str, Any]:
        """Next appointment (+ leave-by/delay), top todos, job-hunt line; cached 5 min (refresh=1: fresh)."""
        if widgets is None:
            raise HTTPException(404, "widgets are not available")
        return await widgets.get(force=bool(refresh))

    @router.get("/today")
    async def get_today(device: Authed, refresh: int = 0) -> dict[str, Any]:
        """Today's timeline (events, leave-by, todos, decisions, routines); cached 60 s (refresh=1: fresh)."""
        if today is None:
            raise HTTPException(404, "today is not available")
        return await today.get(force=bool(refresh))

    commute_cache: list[Any] = [0.0, None]

    @router.get("/commute")
    async def get_commute(device: Authed, refresh: int = 0) -> dict[str, Any]:
        """Morning commute for the Today widget (car + next trains + recommendation); cached 5 min."""
        if commute is None:
            raise HTTPException(404, "commute is disabled (commute.enabled)")
        now = wall()
        if refresh or commute_cache[1] is None or now - commute_cache[0] > COMMUTE_TTL:
            commute_cache[0], commute_cache[1] = now, await commute.snapshot()
        return commute_cache[1]

    @router.get("/briefing/today")
    async def get_briefing(device: Authed, refresh: int = 0) -> dict[str, Any]:
        """Today's brief: {items, at, next_at} (the widget's "What matters today") plus, in the brief2
        style, {leads: [{text, kind, until}], sections: [{key, heading, lines, why}], closing, leave,
        leave_live (refresh=1: current leave-by + delay_min), edition, prefs, tomorrow, delivered}."""
        if briefing is None:
            raise HTTPException(404, "routines are disabled (routines.enabled)")
        try:
            out = briefing(bool(refresh))
        except TypeError:  # a plain `() -> dict` source
            out = briefing()
        return await out if inspect.isawaitable(out) else out

    def need_brief() -> Any:
        if brief_prefs is None or not hasattr(brief_prefs, "set_brief_prefs"):
            raise HTTPException(404, "routines are disabled (routines.enabled)")
        return brief_prefs

    @router.get("/briefing/spoken")
    async def get_briefing_spoken(device: Authed) -> dict[str, Any]:
        """{text, at}: today's brief as short spoken sentences for the app's TTS (never auto-played)."""
        svc = need_brief()
        if not hasattr(svc, "briefing_spoken"):
            raise HTTPException(404, "routines are disabled (routines.enabled)")
        return svc.briefing_spoken()

    @router.get("/briefing/prefs")
    async def get_brief_prefs(device: Authed, person: str = "default") -> dict[str, Any]:
        """{sections, modes, prefs: {section: less|notable|off}} of the brief2 style."""
        return need_brief().brief_prefs(person[:40])

    @router.put("/briefing/prefs")
    async def put_brief_prefs(request: Request, device: Authed, person: str = "default") -> dict[str, Any]:
        """Body ``{"prefs": {section: mode}}`` replaces the person's prefs (``normal`` clears one)."""
        svc = need_brief()
        data = await read_json(request, CHAT_BODY)
        prefs = data.get("prefs")
        switches = data.get("sections")
        if prefs is None and switches is None:
            raise HTTPException(400, "send prefs and/or sections")
        if prefs is not None and (
            not isinstance(prefs, dict)
            or not all(isinstance(k, str) and isinstance(v, str) for k, v in prefs.items())
        ):
            raise HTTPException(400, "prefs must be an object of section -> mode")
        if switches is not None and (
            not isinstance(switches, dict)
            or not all(isinstance(k, str) and isinstance(v, bool) for k, v in switches.items())
        ):
            raise HTTPException(400, "sections must be an object of section -> true|false")
        try:
            if switches is None:
                return svc.set_brief_prefs(prefs, person[:40])
            return svc.set_brief_prefs(prefs, person[:40], switches)
        except ValueError as e:
            raise HTTPException(400, str(e)) from None

    @router.post("/app/settings")
    async def app_settings(request: Request, device: Authed) -> dict[str, Any]:
        """Body ``{"language": "en"|"de"}``: the app's language; notification texts follow it
        (stored in ``<data_dir>/app_settings.json``, preferred over ``notifications.language``)."""
        if settings_file is None:
            raise HTTPException(404, "app settings are not available")
        data = await read_json(request, SMALL_BODY)
        lang = data.get("language")
        try:
            save_app_language(settings_file, str(lang))
        except ValueError:
            raise HTTPException(400, "language must be one of: " + ", ".join(LANGUAGES)) from None
        return {"language": lang}

    @router.get("/app/notifications")
    async def app_notifications_get(device: Authed) -> dict[str, Any]:
        """`{quiet, digests}`: the quiet window ("22:00-07:00", "" = off) and digest times in effect."""
        if settings_file is None:
            raise HTTPException(404, "app settings are not available")
        got = stored_notifications(settings_file)
        if got is None:
            got = notice_defaults or ("", [])
        return {"quiet": got[0], "digests": got[1]}

    @router.post("/app/notifications")
    async def app_notifications_set(request: Request, device: Authed) -> dict[str, Any]:
        """Body ``{"quiet": "22:00-07:00"|"", "digests": ["12:30", ...]}``; stored in app_settings.json and
        preferred by the notice gate over the config."""
        if settings_file is None:
            raise HTTPException(404, "app settings are not available")
        data = await read_json(request, SMALL_BODY)
        try:
            q, d = save_app_notifications(settings_file, str(data.get("quiet", "")), data.get("digests", []))
        except ValueError as e:
            raise HTTPException(400, str(e)) from None
        return {"quiet": q, "digests": d}

    @router.get("/context/driving")
    async def driving_get(device: Authed) -> dict[str, Any]:
        return {"on": DrivingState(driving_file).on if driving_file else False}

    @router.post("/context/driving")
    async def driving_set(request: Request, device: Authed) -> dict[str, Any]:
        """Body ``{"on": true|false}``: the phone's car connected/disconnected. While on, the agent answers
        short and spoken-style and non-urgent notifications wait (released when it ends)."""
        if driving_file is None:
            raise HTTPException(404, "driving mode is not available")
        data = await read_json(request, SMALL_BODY)
        if not isinstance(data.get("on"), bool):
            raise HTTPException(400, "on must be true or false")
        DrivingState(driving_file).set(data["on"])
        return {"on": data["on"]}

    def need_admin_ops() -> Any:
        if role != "admin":
            raise HTTPException(403, "admin only")
        if admin_ops is None or getattr(admin_ops, "instances", None) is None:
            raise HTTPException(404, "not available")
        return admin_ops

    @router.get("/admin/instances")
    async def admin_instances(device: Authed) -> dict[str, Any]:
        """Admin only: counts-only status per instance for the app's Server tab (same data as the dashboard's
        Instances page): ``{issues, instances: [{name, person, role, up, enabled, version, errors_24h,
        jobs_active, doctor_failing, issues}]}``."""
        ops = need_admin_ops()
        rows = await ops.instances()
        out = [instance_row(r) for r in rows]
        return {"issues": sum(r["issues"] for r in out), "instances": out}

    @router.post("/admin/instances/{name}/restart")
    async def admin_restart(name: str, device: Authed) -> dict[str, str]:
        """Admin only: ``jarvis-instances restart <name>`` (waits for running jobs); returns a status line."""
        ops = need_admin_ops()
        if ops.restart_instance is None:
            raise HTTPException(404, "not available")
        rows = await ops.instances()
        if name not in {r["name"] for r in rows}:
            raise HTTPException(404, "unknown instance")
        return {"status": await asyncio.to_thread(ops.restart_instance, name)}

    @router.post("/briefing/wake")
    async def brief_wake(request: Request, device: Authed) -> dict[str, Any]:
        """Body ``{"reason": alarm_dismissed|first_unlock|sleep_end}``: the phone woke up; delivers the
        prepared brief (once a day, inside ``briefing.wake_window``). Only "woke at" leaves the phone."""
        svc = need_brief()
        data = await read_json(request, CHAT_BODY)
        try:
            return svc.wake(str(data.get("reason", "")))
        except ValueError as e:
            raise HTTPException(400, str(e)) from None

    @router.post("/briefing/tomorrow")
    async def brief_tomorrow(request: Request, device: Authed) -> dict[str, Any]:
        """Body ``{"text": ...}``: a note for the next briefing ("for tomorrow")."""
        svc = need_brief()
        data = await read_json(request, CHAT_BODY)
        text = data.get("text")
        if not isinstance(text, str) or not text.strip():
            raise HTTPException(400, "text must be a non-empty string")
        return {"ok": True, "for": svc.set_tomorrow(text)}

    @router.post("/briefing/opened")
    async def brief_opened(request: Request, device: Authed) -> dict[str, bool]:
        """Body ``{"section": key}``: a briefing section was expanded (monthly drop question)."""
        svc = need_brief()
        data = await read_json(request, CHAT_BODY)
        try:
            svc.prefs.opened(str(data.get("section", "")))
        except ValueError as e:
            raise HTTPException(400, str(e)) from None
        return {"ok": True}

    def need_home() -> HomeControl:
        if home is None:
            raise HTTPException(404, "smart home is disabled (smarthome.enabled)")
        return home

    async def home_state(svc: HomeControl, force: bool) -> dict[str, Any]:
        from ..smarthome.hue import HueError

        try:
            return await svc.status_json(force)
        except HueError as e:
            raise HTTPException(502, str(e)) from None

    @router.get("/home")
    async def get_home(device: Authed, refresh: int = 0) -> dict[str, Any]:
        """Hue rooms/zones with lights and scenes (cached ~30 s; refresh=1: fresh)."""
        return await home_state(need_home(), bool(refresh))

    @router.post("/home")
    async def post_home(request: Request, device: Authed) -> dict[str, Any]:
        """{"action": "light", "type": "light"|"grouped_light", "id", on?, brightness?, color?, ct?}
        or {"action": "scene", "id"} or {"action": "glide", "type", "id", with?, on?, palette?, speed?};
        returns the
        confirmation and the new state."""
        from ..smarthome.hue import HueError

        data = await read_json(request, SMALL_BODY)
        if device.is_kiosk and ("lat" in data or "lon" in data):
            raise HTTPException(403, "not available on a kiosk device")
        if "lat" in data or "lon" in data:  # "Set home here": weather, DWD area, transit home stop
            if set_home is None:
                raise HTTPException(404, "connections are disabled (connections.enabled)")
            try:
                return await set_home(data)
            except ValueError as e:
                raise HTTPException(400, str(e)) from None
        svc = need_home()
        action, rid = data.get("action"), data.get("id")
        if not isinstance(rid, str) or not rid:
            raise HTTPException(400, "id required")
        on = data.get("on")
        if on is not None and not isinstance(on, bool):
            raise HTTPException(400, "on must be a boolean")
        color, ct = data.get("color"), data.get("ct")
        if color is not None and not isinstance(color, str):
            raise HTTPException(400, "color must be a string")
        if ct is not None and (isinstance(ct, bool) or not isinstance(ct, int | float | str)):
            raise HTTPException(400, "ct must be a number or string")
        try:
            if action == "scene":
                text = await svc.scene_by_id(rid)
            elif action == "glide":
                palette, speed = data.get("palette"), data.get("speed")
                if any(v is not None and not isinstance(v, str) for v in (palette, speed)):
                    raise HTTPException(400, "palette and speed must be strings")
                more = data.get("with") or []
                if not isinstance(more, list) or len(more) > 50 or any(not isinstance(t, dict) for t in more):
                    raise HTTPException(400, "with must be a list of {type, id}")
                targets = [(str(t.get("type") or "light"), str(t.get("id") or "")) for t in (data, *more)]
                text = await svc.glide_by_id(targets, on is not False, palette, speed)
            elif action == "light":
                text = await svc.set_by_id(
                    str(data.get("type") or "light"),
                    rid,
                    on=on,
                    brightness=_opt_float(data, "brightness"),
                    color=color or None,
                    ct=ct,
                )
            else:
                raise HTTPException(400, "action must be light, scene or glide")
        except LookupError as e:
            raise HTTPException(404, str(e)) from None
        except ValueError as e:
            raise HTTPException(400, str(e)) from None
        except HueError as e:
            raise HTTPException(502, str(e)) from None
        log.info("app: home %s from %r", action, device.name)
        return {"ok": True, "text": text, "home": await home_state(svc, True)}

    def need_jobs() -> JobControl:
        if jobs is None:
            raise HTTPException(404, "delegation is disabled (delegation.enabled)")
        return jobs

    @router.get("/jobs")
    async def get_jobs(device: Authed, active: int = 0) -> dict[str, Any]:
        """Live sub-agent jobs (active first, then finished in the last 2 h; active=1: active only)."""
        return {"jobs": need_jobs().live.snapshot(active_only=bool(active))}

    @router.post("/jobs/{job_id}/cancel")
    async def cancel_job(job_id: str, device: Authed) -> dict[str, Any]:
        mgr = need_jobs()
        if not re.fullmatch(r"[0-9a-f]{1,32}", job_id):
            raise HTTPException(404, "no such job")
        if not await mgr.cancel(job_id):
            raise HTTPException(409, "job is not running")
        log.info("app: cancelled job %s from %r", job_id, device.name)
        return {"ok": True, "job": mgr.live.get(job_id)}

    if kitchen is not None:  # kitchen.service.KitchenService: /kitchen/... (kitchen/api.py)
        from ..kitchen.api import add_kitchen_routes

        add_kitchen_routes(router, kitchen, Authed, read_json, CHAT_BODY)

    if todos is not None:  # todos.store.TodoStore: /todos (todos/api.py)
        from ..todos.api import add_todo_routes

        add_todo_routes(router, todos, Authed, read_json, SMALL_BODY, wall_todos)

    inbox_states: list[InboxState] = []
    from .inbox_rules import DEFAULT_RULES

    rules = inbox_rules or DEFAULT_RULES  # app.inbox: only asks, information expires

    def state_() -> InboxState:  # made on first use (the shared app.db connection)
        if not inbox_states:
            inbox_states.append(InboxState(channel.log.connection(), wall))
        return inbox_states[0]

    def all_sources() -> list[Callable[[], list[dict[str, Any]]]]:
        out = list(inbox_sources)
        if jobs is not None:
            from .inbox_answer import job_items

            out.append(lambda: job_items(jobs.live))
        return out

    @router.get("/inbox")
    async def get_inbox(device: Authed) -> dict[str, Any]:
        """Everything waiting for a decision: [{id, kind, title, body, actions[], open, controls}], a count
        and `snoozed` (hidden until `until`). An action is {label, action_id, message_id}: send it to
        `POST /actions` like a chat button. Every item can be snoozed or dismissed."""
        from .inbox import build_inbox

        return build_inbox(channel, all_sources(), state_(), rules)

    @router.post("/inbox/{item_id}/answer")
    async def inbox_answer(item_id: str, request: Request, device: Authed) -> dict[str, Any]:
        """Answer an item inline. Body {kind: approve|deny|option|text, option_id?, text?, client_id?}: the
        item's `answer` says which kinds it takes. Retrying with the same `client_id` is safe
        (`duplicate: true`). 400 bad answer, 404 not open, 409 already answered, 410 expired."""
        from ..core.inbox_answers import answers_for
        from .inbox_answer import AnswerError, answer_item

        data = await read_json(request, SMALL_BODY)
        store = answers_for(channel)
        if store is None:
            raise HTTPException(404, "the inbox is not available")
        need_ready()
        try:
            return await answer_item(
                channel=channel,
                user_id=device.user_id,
                sources=all_sources(),
                handlers=list(inbox_answerers),
                store=store,
                live=jobs.live if jobs is not None else None,
                item_id=item_id,
                data=data,
            )
        except AnswerError as e:
            raise HTTPException(e.status, e.detail) from e

    @router.post("/inbox/snooze")
    async def inbox_snooze(request: Request, device: Authed) -> dict[str, Any]:
        """Body {id, when}: `when` = later_today | tomorrow | next_week | YYYY-MM-DD | epoch seconds."""
        from .inbox import find
        from .inbox_state import parse_when

        data = await read_json(request, SMALL_BODY)
        item = find(channel, all_sources(), str(data.get("id") or ""), rules)
        if item is None:
            raise HTTPException(404, "no such inbox item")
        until = parse_when(data.get("when"), wall())
        if until is None:
            raise HTTPException(400, "when: later_today | tomorrow | next_week | YYYY-MM-DD | a future time")
        state_().snooze(item, until)
        return {"ok": True, "until": until}

    @router.post("/inbox/dismiss")
    async def inbox_dismiss(request: Request, device: Authed) -> dict[str, Any]:
        """Body {id} or {ids: [...]}: hidden until the item's content changes (the amount, a new expense,
        ...). With `ids`, unknown ids are skipped and `dismissed` lists the ones that were hidden."""
        from .inbox import collect, find

        data = await read_json(request, SMALL_BODY)
        if isinstance(data.get("ids"), list):
            wanted = {str(x) for x in data["ids"][:500]}
            hit = [i for i in collect(channel, all_sources(), rules) if i["id"] in wanted]
            for it in hit:
                state_().dismiss(it)
            return {"ok": True, "dismissed": [i["id"] for i in hit], "count": len(hit)}
        item = find(channel, all_sources(), str(data.get("id") or ""), rules)
        if item is None:
            raise HTTPException(404, "no such inbox item")
        state_().dismiss(item)
        return {"ok": True}

    @router.post("/inbox/clear")
    async def inbox_clear(request: Request, device: Authed) -> dict[str, Any]:
        """Body {scope: "info"}: dismiss every information item (urgency low/normal, not an ask; never an
        approval, question or pending draft). Returns `ids` (undo: `/inbox/restore` {ids}) and `count`."""
        from .inbox import clear_info

        data = await read_json(request, SMALL_BODY)
        if (data.get("scope") or "info") != "info":
            raise HTTPException(400, "scope: info")
        ids = clear_info(channel, all_sources(), state_(), rules)
        log.info("app: inbox cleared %d info item(s) from %r", len(ids), device.name)
        return {"ok": True, "ids": ids, "count": len(ids)}

    @router.post("/inbox/restore")
    async def inbox_restore(request: Request, device: Authed) -> dict[str, Any]:
        """Body {id} or {ids: [...]}: undo a snooze or dismiss."""
        data = await read_json(request, SMALL_BODY)
        if isinstance(data.get("ids"), list):
            n = sum(state_().restore(str(x)) for x in data["ids"][:500])
            return {"ok": n > 0, "count": n}
        return {"ok": state_().restore(str(data.get("id") or ""))}

    @router.post("/inbox/read")
    async def inbox_read(request: Request, device: Authed) -> dict[str, Any]:
        from .inbox import mark_read

        data = await read_json(request, SMALL_BODY)
        item = data.get("id")
        if not isinstance(item, str) or not mark_read(channel, item):
            raise HTTPException(404, "no such digest")
        return {"ok": True}

    @router.get("/kiosk/glance")
    async def kiosk_glance(device: Authed, lang: str = "en") -> dict[str, Any]:
        """Wall display glance (`kiosk/glance.py`): time, home weather, next departures; nothing else."""
        from ..kiosk.glance import build_glance

        lang = lang if lang in KIOSK_LANGS else "en"
        return await (glance(lang) if glance is not None else build_glance(lang))

    def display_of(device: Device) -> Any | None:
        """The display the page is on: a remote screen's (`kiosk/screens.py`), else this machine's."""
        return (screens.display_for(device) if screens is not None else None) or display

    @router.get("/kiosk/display")
    async def kiosk_display_get(device: Authed) -> dict[str, Any]:
        """Host screen brightness (`kiosk/display.py`); `available: false` when off or not supported."""
        from ..kiosk.display import LEVELS

        percent = None
        shown = display_of(device)
        if shown is not None and shown.enabled:
            percent = await shown.get_percent()
        return {"available": percent is not None, "percent": percent, "levels": list(LEVELS)}

    @router.get("/kiosk/wifi")
    async def kiosk_wifi(device: Authed) -> JSONResponse:
        """Guest Wi-Fi + QR (`kiosk/wifi.py`, `kiosk.guest_wifi`); 404 when not configured. Never logged."""
        from ..kiosk.wifi import current_wifi, wifi_info

        if guest_wifi is None:
            raise HTTPException(404, "guest Wi-Fi is not configured")
        info: Any = guest_wifi
        if getattr(guest_wifi, "source", "config") == "current":
            now = clock()
            cached = wifi_cache.get("v")
            if cached is None or now - cached[0] >= WIFI_CACHE_SECONDS:
                cached = (now, await (wifi_current or current_wifi)())
                wifi_cache["v"] = cached
            info = cached[1]
            if info is None:
                raise HTTPException(404, "no Wi-Fi connection available")
        return JSONResponse(wifi_info(info), headers={"Cache-Control": "no-store"})

    @router.post("/kiosk/display")
    async def kiosk_display_set(device: Authed, request: Request) -> dict[str, Any]:
        data = await read_json(request, SMALL_BODY)
        value = data.get("percent")
        if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 100:
            raise HTTPException(400, "percent must be an integer from 1 to 100")
        shown = display_of(device)
        if shown is None or not shown.enabled:
            raise HTTPException(404, "screen brightness control is not available")
        percent = await shown.set_percent(value)
        if percent is None:
            raise HTTPException(404, "screen brightness control is not available")
        return {"available": True, "percent": percent}

    @router.get("/files/{file_id}")
    async def download(file_id: str, exp: int = 0, sig: str = "") -> FileResponse:
        good = hmac.compare_digest(sig.encode(), sign(file_id, exp).encode())
        if not good or exp < wall():
            raise HTTPException(403, "invalid or expired link")
        f = channel.log.file(file_id)
        if f is None or not Path(f["path"]).is_file():
            raise HTTPException(404, "file not found")
        return FileResponse(f["path"], filename=f["name"])

    @router.get("/events")
    async def events(
        request: Request,
        device: Authed,
        last_event_id: int | None = None,
        stream: int = 1,
    ) -> Response:
        if apk_watch is not None:
            apk_watch.ensure_started()  # slow timer: announces a rebuilt APK as `app_update`
        chat = chat_of(device)
        header = request.headers.get("last-event-id", "")
        after = int(header) if header.isdigit() else (last_event_id or 0)
        if not stream:
            replay = [present_event(e) for e in channel.log.events_after(chat, after)]
            return JSONResponse({"events": replay, "reset": _needs_reset(channel, after, chat)})
        return StreamingResponse(
            event_stream(channel, after, present_event, request.is_disconnected, ping_every, chat),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    if screens is not None:
        screens.api_routes(router, ApiDeps(auth=device_auth, channel=channel))
    for add in extra_routes:  # feature routes: (router, ApiDeps), same prefix and device auth
        add(router, ApiDeps(auth=device_auth, channel=channel))
    return router


def _needs_reset(channel: AppChannel, after: int, chat: str | None = None) -> bool:
    """The client missed events that were already pruned: it should reload history."""
    oldest = channel.log.oldest_event_id(chat or channel.chat_id)
    return bool(after) and oldest is not None and after < oldest - 1


def sse(event: dict[str, Any]) -> str:
    head = f"id: {event['id']}\n" if event.get("id") is not None else ""
    return f"{head}event: {event['type']}\ndata: {json.dumps(event.get('data', {}))}\n\n"


async def event_stream(
    channel: AppChannel,
    after: int,
    present: Callable[[dict[str, Any]], dict[str, Any]],
    is_disconnected: Callable[[], Any],
    ping_every: float = 15.0,
    chat_id: str | None = None,
) -> AsyncIterator[str]:
    """Replay events after `after`, then live ones; `: ping` comments keep the connection open."""
    chat = chat_id or channel.chat_id
    q = channel.subscribe(chat)  # before the replay, so nothing falls in between (deduped by id)
    try:
        yield ": connected\n\n"
        if _needs_reset(channel, after, chat):
            yield sse({"type": "reset", "data": {}})
        last = after
        for e in channel.log.events_after(chat, after):
            last = e["id"]
            yield sse(present(e))
        while not channel.stopped:
            try:
                e = await asyncio.wait_for(q.get(), ping_every)
            except TimeoutError:
                if await is_disconnected():
                    return
                yield ": ping\n\n"
                continue
            if e["type"] == "_closed":
                return
            if e.get("id") is not None:
                if e["id"] <= last:
                    continue
                last = e["id"]
            yield sse(present(e))
    except asyncio.CancelledError:
        return
    finally:
        channel.unsubscribe(chat, q)
