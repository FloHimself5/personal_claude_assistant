"""FastAPI app: token-protected panels (HTML fragments for HTMX), SSE updates, light actions."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import secrets
from collections.abc import AsyncIterator
from datetime import datetime
from html import escape as html_escape
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    RedirectResponse,
    Response,
    StreamingResponse,
)
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from ..delegation.reports import default_title, report_markdown, report_text
from ..library.commands import find_files
from ..library.store import CATEGORIES, slug
from ..util.text import short
from . import files as lib_files
from . import markdown, panels
from .context import DashboardContext
from .sessions import SESSION_TTL

log = logging.getLogger(__name__)

HERE = Path(__file__).parent
COOKIE = "dashboard_token"
MONTH = 30 * 86400
PING_EVERY = 15.0
CHECK_EVERY = 5
CLAUDE_EVERY = 60
THEME_DARK, THEME_LIGHT = "#0a1624", "#f6f7f9"
SHELL = (
    "/static/dashboard.css",
    "/static/htmx.min.js",
    "/static/sse.js",
    "/static/pwa.js",
    "/static/icons/icon-192.png",
    "/static/icons/icon-512.png",
    "/static/icons/apple-touch-icon.png",
    "/static/icons/favicon-32.png",
    "/static/icons/favicon.ico",
    "/offline",
)
MANIFEST = {
    "name": "Jarvis",
    "short_name": "Jarvis",
    "description": "Personal assistant dashboard",
    "start_url": "/",
    "scope": "/",
    "display": "standalone",
    "background_color": THEME_DARK,
    "theme_color": THEME_DARK,
    "icons": [
        {"src": "/static/icons/icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any"},
        {"src": "/static/icons/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any"},
        {
            "src": "/static/icons/icon-512-maskable.png",
            "sizes": "512x512",
            "type": "image/png",
            "purpose": "maskable",
        },
    ],
}
NO_STORE = {"Cache-Control": "no-cache, no-store, must-revalidate"}
FAILED_LOGINS_PER_MINUTE = 20
ADMIN_PANELS = frozenset({"plan", "credits", "usage", "claudecode", "errors"})
"""Panels only the admin instance shows (R25): shared plan, costs, the machine's Claude Code projects,
server errors. A user instance answers 403 and hides them from the overview."""


def safe_next(target: str | None) -> str:
    """A same-origin path to land on after login; anything else (other host, scheme, `//x`) -> `/`."""
    if not target or not target.startswith("/") or target.startswith("//") or "\\" in target:
        return "/"
    if any(ord(c) < 32 for c in target):
        return "/"
    parts = urlsplit(target)
    if parts.scheme or parts.netloc:
        return "/"
    return target


def resolve_token(data_dir: Path) -> str:
    """DASHBOARD_TOKEN from the environment, else a generated one persisted in data/dashboard_token."""
    env = os.environ.get("DASHBOARD_TOKEN", "").strip()
    if env:
        return env
    path = data_dir / "dashboard_token"
    try:
        if path.exists() and (tok := path.read_text(encoding="utf-8").strip()):
            return tok
    except OSError:
        pass
    tok = secrets.token_urlsafe(24)
    data_dir.mkdir(parents=True, exist_ok=True)
    # created owner-only (not written first and narrowed afterwards)
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
        f.write(tok)
    path.chmod(0o600)  # an existing, wider file
    return tok


def _usd(v: float | None) -> str:
    return "–" if v is None else (f"${v:.2f}" if v >= 0.01 or v == 0 else f"${v:.3f}")


def _tok(v: float | None) -> str:
    return panels._fmt_tok(v or 0)


def _pct(v: float | None) -> str:
    return "–" if v is None else f"{v:.0f}%"


def _local_ts(iso: str | None) -> str:
    if not iso:
        return ""
    try:
        return datetime.fromisoformat(iso).astimezone().strftime("%d.%m. %H:%M")
    except ValueError:
        return iso


def _dt(v: datetime | None, fmt: str = "%d.%m. %H:%M") -> str:
    return v.strftime(fmt) if v else ""


def _due(due: str | None) -> str:
    if not due:
        return ""
    try:
        dt = datetime.strptime(due, "%Y-%m-%d %H:%M" if " " in due else "%Y-%m-%d")
    except ValueError:
        return due
    return dt.strftime("%a %d.%m. %H:%M" if " " in due else "%a %d.%m.")


def _short(text: str, n: int = 90) -> str:
    return short(text, n)


APP_UA = "JarvisCompanion/"
"""User-Agent marker of the companion app's WebView; pages get `<body class="in-app">` (web nav hidden)."""


def create_app(ctx: DashboardContext) -> FastAPI:
    app = FastAPI(title="Assistant dashboard", docs_url=None, redoc_url=None, openapi_url=None)
    templates = Jinja2Templates(directory=str(HERE / "templates"))
    f = templates.env.filters
    f.update(usd=_usd, tok=_tok, pct=_pct, local_ts=_local_ts, dt=_dt, due=_due, short=_short)
    app.mount("/static", StaticFiles(directory=str(HERE / "static")), name="static")

    failed_logins: list[float] = []

    def authed(request: Request) -> bool:
        cookie = request.cookies.get(COOKIE, "")
        if not cookie:
            return False
        return secrets.compare_digest(cookie.encode(), ctx.token.encode()) or ctx.web_sessions.check(cookie)

    def login_throttled() -> bool:
        now = ctx.web_sessions.clock()
        failed_logins[:] = [t for t in failed_logins if now - t < 60]
        return len(failed_logins) >= FAILED_LOGINS_PER_MINUTE

    def login_failed() -> HTTPException:
        failed_logins.append(ctx.web_sessions.clock())
        return HTTPException(401)

    def signed_in(request: Request, value: str, max_age: int, next_path: str | None) -> Response:
        resp = RedirectResponse(safe_next(next_path), status_code=303)
        https = request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"
        resp.set_cookie(COOKIE, value, max_age=max_age, httponly=True, samesite="lax", secure=https, path="/")
        resp.headers.update(NO_STORE)
        return resp

    def require_auth(request: Request) -> None:
        if not authed(request):
            raise HTTPException(401)

    def require_action(request: Request) -> None:
        require_auth(request)
        if request.headers.get("hx-request") != "true":
            raise HTTPException(403, "HX-Request header required")

    def require_admin(request: Request) -> None:
        """Signed in and this is the admin instance (a user instance: 403)."""
        require_auth(request)
        if not ctx.is_admin:
            raise HTTPException(403, "admin only")

    def require_admin_action(request: Request) -> None:
        require_action(request)
        if not ctx.is_admin:
            raise HTTPException(403, "admin only")

    def require_ops(request: Request) -> None:
        """The dashboard cookie, or the dashboard token as a Bearer header (the admin instance's poll)."""
        scheme, _, tok = (request.headers.get("authorization") or "").partition(" ")
        if (
            scheme.lower() == "bearer"
            and tok
            and secrets.compare_digest(tok.strip().encode(), ctx.token.encode())
        ):
            return
        require_auth(request)

    def visible_panels() -> list[str]:
        return [p for p in panels.PANELS if ctx.is_admin or p not in ADMIN_PANELS]

    app.state.require_auth = require_auth  # for feature pages (Feature.dashboard_routes)
    app.state.require_admin = require_admin
    app.state.dashboard_ctx = ctx

    @app.exception_handler(401)
    async def _unauth(request: Request, exc: HTTPException) -> Response:
        return HTMLResponse(
            "<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width'>"
            "<meta name=jarvis-auth content=required>"
            "<link rel=icon href=/favicon.ico><title>Sign in</title>"
            "<body style='font-family:system-ui;max-width:32rem;margin:3rem auto;"
            "padding:0 1rem'><h1>Not signed in</h1><p>Open the login link from the bot's startup log: "
            "<code>/login?token=…</code> (or <code>data/dashboard_token</code>).</p></body>",
            status_code=401,
            headers={"X-Auth-Required": "dashboard"},
        )

    @app.exception_handler(OverflowError)
    async def _too_large(request: Request, exc: OverflowError) -> Response:
        """A number no column or date can hold (an id of 10**30, an amount of 1e308): the sender's mistake,
        so a 400 and one log line without the value instead of a 500 with a traceback."""
        log.warning("%s %s: number out of range", request.method, request.scope.get("path", ""))
        return JSONResponse({"detail": "number out of range"}, status_code=400)

    def render(request: Request, name: str, **data) -> HTMLResponse:
        in_app = APP_UA in request.headers.get("user-agent", "")  # companion app WebView: own nav chips
        resp = templates.TemplateResponse(request, name, {"ctx": ctx, "in_app": in_app, **data})
        resp.headers.update(NO_STORE)  # pages and panels hold personal data: not for the browser's disk cache
        # reports and panels link to outside sites: those must not learn this dashboard's address
        resp.headers["Referrer-Policy"] = "no-referrer"
        return resp

    app.state.render = render

    async def panel_response(request: Request, panel: str) -> HTMLResponse:
        if panel in ADMIN_PANELS and not ctx.is_admin:
            raise HTTPException(403, "admin only")
        if panel == "plan":
            return render(request, "plan.html", p=panels.plan(ctx))
        if panel == "credits":
            return render(request, "credits.html", c=await panels.credits(ctx))
        if panel == "glance":
            return render(request, "glance.html", g=panels.glance(ctx))
        if panel == "portfolio":
            return render(request, "portfolio.html", d=await panels.portfolio(ctx))
        if panel == "calendar":
            return render(request, "calendar.html", d=await panels.calendar(ctx))
        if panel == "jobs":
            return render(request, "jobs.html", d=panels.jobs(ctx))
        if panel == "usage":
            metric = request.query_params.get("metric", "cost")
            return render(request, "usage.html", u=panels.usage(ctx, metric))
        if panel == "claudecode":
            return render(request, "claudecode.html", c=await panels.claudecode(ctx))
        if panel == "tasks":
            return render(request, "tasks.html", t=panels.tasks(ctx))
        if panel == "todos":
            return render(request, "todos.html", d=panels.todos(ctx))
        if panel == "health":
            return render(request, "health.html", h=panels.health(ctx))
        if panel == "errors":
            return render(request, "errors.html", d=panels.errors(ctx))
        raise HTTPException(404)

    # ---- PWA shell (public: the browser fetches these without our cookie) ---------------------

    def sw_source() -> str:
        src = (HERE / "static" / "sw.js").read_text(encoding="utf-8")
        h = hashlib.sha1(src.encode())
        for path in SHELL:
            f = HERE / path.lstrip("/")
            if f.is_file():
                h.update(f.read_bytes())
        return src.replace("__VERSION__", h.hexdigest()[:10]).replace("__SHELL__", json.dumps(list(SHELL)))

    @app.get("/manifest.webmanifest")
    async def manifest() -> Response:
        return Response(
            json.dumps(MANIFEST),
            media_type="application/manifest+json",
            headers={"Cache-Control": "no-cache"},
        )

    @app.get("/sw.js")
    async def service_worker() -> Response:
        return Response(
            sw_source(),
            media_type="text/javascript",
            headers={**NO_STORE, "Service-Worker-Allowed": "/"},
        )

    @app.get("/offline", response_class=HTMLResponse)
    async def offline(request: Request) -> HTMLResponse:
        return render(request, "offline.html")

    @app.get("/favicon.ico")
    async def favicon() -> FileResponse:
        return FileResponse(
            HERE / "static" / "icons" / "favicon.ico",
            media_type="image/x-icon",
            headers={"Cache-Control": "public, max-age=86400"},
        )

    @app.get("/healthz")
    async def healthz(ready: bool = False) -> JSONResponse:
        """``ok``: process answers; ``ready``: agent wired up. ``?ready=1`` answers 503 until ready."""
        is_ready = ctx.agent is not None
        return JSONResponse(
            {"ok": True, "ready": is_ready}, status_code=200 if is_ready or not ready else 503
        )

    @app.get("/ops/summary", dependencies=[Depends(require_ops)])
    async def ops_summary() -> dict:
        """Counts only (instances/ops.py): never chats, memory, notes, health, money or files."""
        if ctx.ops_summary is None:
            raise HTTPException(404)
        return ctx.ops_summary()

    @app.post("/ops/control/{action}")
    async def ops_control(action: str, request: Request) -> dict:
        """The admin console's changes to this instance (instances/control.py). Bearer dashboard token only
        (never the browser cookie), so a page can't trigger it."""
        scheme, _, tok = (request.headers.get("authorization") or "").partition(" ")
        if not (
            scheme.lower() == "bearer"
            and tok
            and secrets.compare_digest(tok.strip().encode(), ctx.token.encode())
        ):
            raise HTTPException(401)
        if ctx.ops_control is None:
            raise HTTPException(404)
        from ..instances.control import ControlError

        try:
            body = await request.json()
        except ValueError:
            raise HTTPException(400, "invalid JSON") from None
        if not isinstance(body, dict):
            raise HTTPException(400, "expected a JSON object")
        try:
            return await ctx.ops_control(action, body)
        except ControlError as e:
            raise HTTPException(400, str(e)) from None

    @app.get("/instances", response_class=HTMLResponse, dependencies=[Depends(require_admin)])
    async def instances_page(request: Request) -> HTMLResponse:
        if ctx.instances is None:
            raise HTTPException(404, "instances are managed with jarvis-instances")
        rows = await ctx.instances()
        own = next((r["summary"].get("version") for r in rows if r["name"] == ctx.settings.instance.name), "")
        return render(request, "instances.html", rows=rows, own_version=own)

    @app.post(
        "/instances/{name}/{verb}", response_class=HTMLResponse, dependencies=[Depends(require_admin_action)]
    )
    async def instance_action(name: str, verb: str) -> HTMLResponse:
        if ctx.restart_instance is None or verb not in ("restart", "update"):
            raise HTTPException(404)
        status = await asyncio.to_thread(ctx.restart_instance, name)
        return HTMLResponse(f"<span class='muted'>{html_escape(status)}</span>")

    @app.get("/api/menubar", dependencies=[Depends(require_auth)])
    async def menubar() -> dict[str, int]:
        """Cheap counts for the desktop menu-bar item: running helpers and ones waiting on the user."""
        if ctx.job_manager is not None:
            jobs = ctx.job_manager.live.snapshot(active_only=True)
            return {"running": len(jobs), "waiting": sum(1 for j in jobs if j.get("needs_you"))}
        return {"running": len(ctx.job_store.list(active_only=True, limit=100)), "waiting": 0}

    @app.get("/login")
    async def login(request: Request, token: str = "", next: str = "/") -> Response:
        if login_throttled():
            raise HTTPException(429, "too many failed logins", headers={"Retry-After": "60"})
        if not token or not secrets.compare_digest(token.encode(), ctx.token.encode()):
            raise login_failed()
        return signed_in(request, ctx.token, MONTH, next)

    @app.get("/app-login")
    async def app_login(request: Request, t: str = "", next: str = "/") -> Response:
        """One-time nonce from ``POST /api/v1/dashboard-session`` -> a device-bound session cookie."""
        if login_throttled():
            raise HTTPException(429, "too many failed logins", headers={"Retry-After": "60"})
        session = ctx.web_sessions.redeem(t)
        if session is None:
            raise login_failed()
        return signed_in(request, session, int(SESSION_TTL), next)

    @app.get("/", response_class=HTMLResponse, dependencies=[Depends(require_auth)])
    async def index(request: Request) -> HTMLResponse:
        return render(request, "index.html", panel_names=visible_panels())

    @app.get("/panel/{panel}", response_class=HTMLResponse, dependencies=[Depends(require_auth)])
    async def panel(request: Request, panel: str) -> HTMLResponse:
        return await panel_response(request, panel)

    # ---- task reports ----------------------------------------------------------------------

    def report_job(job_id: str):
        job = ctx.job_store.get(job_id)
        if job is None:
            raise HTTPException(404)
        return job

    @app.get("/tasks/{job_id}", response_class=HTMLResponse, dependencies=[Depends(require_auth)])
    async def task_report(request: Request, job_id: str) -> HTMLResponse:
        job = report_job(job_id)
        body = markdown.render(report_text(job))
        return render(request, "task_report.html", job=job, title=default_title(job), body=body)

    @app.get("/tasks/{job_id}/report.md", dependencies=[Depends(require_auth)])
    async def task_report_md(job_id: str) -> Response:
        job = report_job(job_id)
        if not report_text(job):
            raise HTTPException(404)
        title = default_title(job)
        name = f"{(job.updated_at or job.created_at)[:10]}_{slug(title)}.md"
        return Response(
            report_markdown(job, title),
            media_type="text/markdown; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{name}"', **NO_STORE},
        )

    # ---- library files ----------------------------------------------------------------------

    def need_library():
        if ctx.library is None:
            raise HTTPException(404, "the library is not enabled")
        return ctx.library

    def library_file(entry_id: int):
        lib = need_library()
        e = lib.get(entry_id)
        path = lib_files.contained_path(lib, e) if e is not None else None
        if e is None or path is None:
            raise HTTPException(404)
        return e, path

    def file_rows(q: str, category: str) -> dict:
        lib = need_library()
        cats = sorted(set(CATEGORIES) | set(lib.categories()))
        cat = category if category in cats else ""
        entries = find_files(lib, q, cat or None, limit=200 if not q.strip() else 50)
        rows = [
            {"e": e, "size": lib_files.human_size(e.size), "kind": lib_files.view_kind(e)} for e in entries
        ]
        can_open = ctx.open_file is not None
        return {"rows": rows, "q": q, "category": cat, "categories": cats, "can_open": can_open}

    @app.get("/health-data", response_class=HTMLResponse, dependencies=[Depends(require_auth)])
    async def health_data(request: Request, days: int = 90) -> HTMLResponse:
        return render(request, "health_data.html", d=panels.health_data(ctx, days))

    @app.get("/files", response_class=HTMLResponse, dependencies=[Depends(require_auth)])
    async def files_page(request: Request, q: str = "", category: str = "") -> HTMLResponse:
        return render(request, "files.html", d=file_rows(q, category))

    @app.get("/files/list", response_class=HTMLResponse, dependencies=[Depends(require_auth)])
    async def files_list(request: Request, q: str = "", category: str = "") -> HTMLResponse:
        return render(request, "files_list.html", d=file_rows(q, category))

    @app.get("/files/{entry_id}/download", dependencies=[Depends(require_auth)])
    async def file_download(entry_id: int) -> FileResponse:
        e, path = library_file(entry_id)
        return FileResponse(
            path,
            media_type="application/octet-stream",
            filename=e.filename or path.name,
            headers={"X-Content-Type-Options": "nosniff", **NO_STORE},
        )

    @app.get("/files/{entry_id}/view", dependencies=[Depends(require_auth)])
    async def file_view(request: Request, entry_id: int) -> Response:
        e, path = library_file(entry_id)
        kind = lib_files.view_kind(e)
        if kind in ("image", "pdf"):
            media, headers = lib_files.inline_headers(e)
            return FileResponse(
                path, media_type=media, filename=e.filename or path.name, content_disposition_type="inline",
                headers={**headers, **NO_STORE},
            )  # fmt: skip
        if kind != "text":
            raise HTTPException(415, "no inline view for this file type; download it")
        text = lib_files.read_text(path)
        body = markdown.render(text) if lib_files.ext(e) == "md" else ""
        resp = render(request, "file_view.html", e=e, body=body, text=text)
        resp.headers["Content-Security-Policy"] = lib_files.PAGE_CSP
        resp.headers.update(NO_STORE)
        return resp

    # ---- vault (ciphertext only; the page decrypts in the browser with WebCrypto) -------------

    def need_vault():
        vault = getattr(ctx.library, "vault", None)
        if vault is None:
            raise HTTPException(404, "the vault is not enabled")
        return vault

    @app.get("/vault", response_class=HTMLResponse, dependencies=[Depends(require_auth)])
    async def vault_page(request: Request) -> HTMLResponse:
        need_vault()
        resp = render(request, "vault.html")
        resp.headers["Content-Security-Policy"] = lib_files.VAULT_CSP
        resp.headers.update({**NO_STORE, "Referrer-Policy": "no-referrer"})
        return resp

    @app.get("/vault/index.json", dependencies=[Depends(require_auth)])
    async def vault_index() -> JSONResponse:
        vault = need_vault()
        body = {"config": vault.config(), "items": [i.as_dict() for i in vault.list()]}
        return JSONResponse(body, headers=NO_STORE)

    @app.get("/vault/items/{item_id}/blob", dependencies=[Depends(require_auth)])
    async def vault_blob(item_id: str) -> Response:
        blob = need_vault().blob(item_id)
        if blob is None:
            raise HTTPException(404)
        headers = {**NO_STORE, "X-Content-Type-Options": "nosniff"}
        return Response(blob, media_type="application/octet-stream", headers=headers)

    # ---- actions (POST + cookie + HX-Request) --------------------------------------------

    @app.post("/files/{entry_id}/open", response_class=HTMLResponse, dependencies=[Depends(require_action)])
    async def file_open(request: Request, entry_id: int) -> HTMLResponse:
        if ctx.open_file is None:
            raise HTTPException(503, "opening files is not available here")
        e, _ = library_file(entry_id)
        status = await ctx.open_file(f"#{e.id}", False)
        return render(request, "file_status.html", status=status)

    @app.post("/actions/cancel/{job_id}", dependencies=[Depends(require_action)])
    async def cancel(request: Request, job_id: str) -> HTMLResponse:
        if ctx.job_manager is None:
            raise HTTPException(503, "delegation is not enabled")
        if ctx.job_store.get(job_id) is None:
            raise HTTPException(404)
        await ctx.job_manager.cancel(job_id)
        return await panel_response(request, "tasks")

    @app.post("/actions/todo/{todo_id}/done", dependencies=[Depends(require_action)])
    async def todo_done(request: Request, todo_id: int) -> HTMLResponse:
        if ctx.todo_store.update(todo_id, status="done") is None:
            raise HTTPException(404)
        return await panel_response(request, "todos")

    @app.post("/actions/session/{key}/fresh", dependencies=[Depends(require_action)])
    async def session_fresh(request: Request, key: str) -> HTMLResponse:
        if ctx.agent is None:
            raise HTTPException(503, "agent not available")
        if ctx.session_store.get(key) is None:
            raise HTTPException(404)
        try:
            await ctx.agent.summarize_and_reset(key)
        except Exception:
            raise HTTPException(503, "summary failed; session kept") from None
        return await panel_response(request, "glance")

    # ---- Web Push -------------------------------------------------------------------------

    def need_notifier():
        if ctx.notifier is None:
            raise HTTPException(503, "push notifications are not enabled")
        return ctx.notifier

    @app.get("/api/push/key", dependencies=[Depends(require_auth)])
    async def push_key() -> dict[str, str]:
        return {"key": need_notifier().public_key}

    @app.post("/api/push/subscribe", dependencies=[Depends(require_auth)])
    async def push_subscribe(request: Request) -> dict[str, bool]:
        notifier = need_notifier()
        try:
            body = await request.json()
            sub = body["subscription"]
            endpoint = str(sub["endpoint"])
            keys = {"p256dh": str(sub["keys"]["p256dh"]), "auth": str(sub["keys"]["auth"])}
        except (ValueError, KeyError, TypeError):
            raise HTTPException(422, "expected {subscription: {endpoint, keys: {p256dh, auth}}}") from None
        if not endpoint.startswith("https://"):
            raise HTTPException(422, "endpoint must be https")
        label = str(body.get("label") or request.headers.get("user-agent", ""))[:80]
        notifier.store.add(endpoint, keys, label)
        return {"ok": True}

    @app.post("/api/push/unsubscribe", dependencies=[Depends(require_auth)])
    async def push_unsubscribe(request: Request) -> dict[str, bool]:
        notifier = need_notifier()
        try:
            endpoint = str((await request.json())["endpoint"])
        except (ValueError, KeyError, TypeError):
            raise HTTPException(422, "expected {endpoint}") from None
        return {"ok": notifier.store.remove(endpoint)}

    @app.post("/api/push/test", dependencies=[Depends(require_auth)])
    async def push_test() -> dict[str, int]:
        sent = await need_notifier().notify("test", "Jarvis", "Test notification: push works.", "/")
        return {"sent": sent}

    # ---- live updates ---------------------------------------------------------------------

    async def event_stream(request: Request) -> AsyncIterator[str]:
        yield ": connected\n\n"
        seen: dict[str, str] = {}
        shown = visible_panels()
        for p in shown:
            seen[p] = await _fingerprint(p)
        tick = 0
        last_ping = last_claude = asyncio.get_running_loop().time()
        try:
            while True:
                await asyncio.sleep(ctx.sse_tick)
                if ctx.stopping or await request.is_disconnected():
                    return
                tick += 1
                now = asyncio.get_running_loop().time()
                due = [p for p in shown if p != "claudecode"] if tick % CHECK_EVERY == 0 else []
                if now - last_claude >= CLAUDE_EVERY and "claudecode" in shown:
                    last_claude = now
                    due.append("claudecode")
                for p in due:
                    try:
                        fp = await _fingerprint(p)
                    except Exception:
                        log.exception("dashboard fingerprint failed: %s", p)
                        continue
                    if fp != seen.get(p):
                        seen[p] = fp
                        yield f"event: {p}\ndata: changed\n\n"
                        last_ping = now
                if now - last_ping >= PING_EVERY:
                    last_ping = now
                    yield ": ping\n\n"
        except asyncio.CancelledError:
            return

    async def _fingerprint(p: str) -> str:
        if p == "claudecode":
            return await panels.fingerprint_claudecode(ctx)
        if p == "credits":
            return await panels.fingerprint_credits(ctx)
        if p == "portfolio":
            return await panels.fingerprint_portfolio(ctx)
        if p == "calendar":
            return await panels.fingerprint_calendar(ctx)
        return panels.fingerprint(ctx, p)

    @app.get("/events", dependencies=[Depends(require_auth)])
    async def events(request: Request) -> StreamingResponse:
        return StreamingResponse(
            event_stream(request),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    return app
