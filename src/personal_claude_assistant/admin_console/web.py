"""``/admin`` routes on the admin instance's dashboard server.

Every route first passes the network guard (404 outside loopback/tailnet). Console pages and the JSON API
need a console device token (Bearer header, or the httponly cookie the window gets through a one-time
nonce). Pairing codes are created from the dashboard (admin login) or with ``/console`` in chat.
Data comes only from ``instances/ops.overview`` rows (counts-only summaries) and the registry."""

import base64
import secrets
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from jinja2 import Environment, FileSystemLoader, select_autoescape

from ..instances.registry import ROLES
from . import views
from .control import PERM_LABELS, Controller
from .netguard import allowed, is_loopback
from .service import ConsoleService

HERE = Path(__file__).parent
COOKIE = "jarvis_admin"
HEADERS = {
    "Cache-Control": "no-store",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
}
SCREENS = [
    ("Monitor", [("overview", "Overview", "/admin"), ("insights", "Insights", None),
                 ("agents", "Agents & jobs", None), ("security", "Security & backups", None)]),
    ("Manage", [("users", "Users & roles", "/admin/users"),
                ("permissions", "Permissions", "/admin/permissions"),
                ("features", "Features", "/admin/features"),
                ("connections", "Connections", "/admin/connections")]),
    ("Record", [("audit", "Audit log", None)]),
]  # fmt: skip
"""Sidebar: screens without a path come in later phases (shown, not clickable)."""


def _bearer(request: Request) -> str:
    scheme, _, tok = (request.headers.get("authorization") or "").partition(" ")
    return tok.strip() if scheme.lower() == "bearer" else ""


async def instance_rows(ctx: Any) -> list[dict[str, Any]]:
    """Overview rows: every registered instance (managed), or just this one (classic mode)."""
    if ctx is None:
        return []
    if ctx.instances is not None:
        return await ctx.instances()
    if ctx.ops_summary is not None:
        s = ctx.ops_summary()
        inst = ctx.settings.instance
        return [
            {"name": s.get("name") or inst.name or "jarvis", "person": inst.person,
             "port": ctx.settings.dashboard.port, "enabled": True, "role": s.get("role") or "admin",
             "up": True, "summary": s}
        ]  # fmt: skip
    return []


def _back(path: str) -> str:
    """Where a form returns to: a console page only (no open redirect)."""
    path = path or "/admin"
    ok = path.startswith("/admin") and "//" not in path and "\\" not in path and "?" not in path
    return path if ok else "/admin"


FORM_ARGS = ("feature", "on", "key", "value", "role", "service")


def register(app: FastAPI, svc: ConsoleService, controller: Controller | None = None) -> None:
    env = Environment(
        loader=FileSystemLoader(str(HERE / "templates")), autoescape=select_autoescape(["html"])
    )
    env.filters["ago"] = lambda ts: views.ago(ts, svc.clock())

    def page(name: str, status: int = 200, **data: Any) -> HTMLResponse:
        html = env.get_template(name).render(screens=SCREENS, **data)
        return HTMLResponse(html, status_code=status, headers=HEADERS)

    def guard(request: Request) -> None:
        host = request.client.host if request.client else None
        if not allowed(host, request.headers, svc.networks):
            raise HTTPException(404)

    def device_of(request: Request) -> Any:
        guard(request)
        return svc.authenticate(_bearer(request) or request.cookies.get(COOKIE, ""))

    def require_device(request: Request) -> Any:
        dev = device_of(request)
        if dev is None:
            raise HTTPException(401, "console token required", headers={"WWW-Authenticate": "Bearer"})
        return dev

    def dashboard_admin(request: Request) -> None:
        guard(request)
        app.state.require_admin(request)  # the dashboard login of the admin instance

    def ctx() -> Any:
        return getattr(app.state, "dashboard_ctx", None)

    ctl = controller or Controller(svc, lambda: instance_rows(ctx()))

    def https(request: Request) -> bool:
        return request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"

    def base_url(request: Request) -> str:
        scheme = "https" if https(request) else request.url.scheme
        host = request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc
        return f"{scheme}://{host}"

    def signed_in(request: Request, token: str) -> Response:
        resp = RedirectResponse("/admin", status_code=303, headers=HEADERS)
        resp.set_cookie(
            COOKIE, token, max_age=svc.cfg.session_days * 86400, httponly=True, samesite="strict",
            secure=https(request), path="/admin",
        )  # fmt: skip
        return resp

    # ---- pages ----------------------------------------------------------------------------------

    @app.get("/admin", response_class=HTMLResponse)
    async def console_overview(request: Request) -> Response:
        dev = device_of(request)
        if dev is None:
            return RedirectResponse("/admin/welcome", status_code=303, headers=HEADERS)
        rows = await instance_rows(ctx())
        return page("overview.html", active="overview", device=dev.name, ov=views.overview(rows))

    @app.get("/admin/users", response_class=HTMLResponse)
    async def console_users(request: Request, msg: str = "", ok: int = 1) -> Response:
        dev = device_of(request)
        if dev is None:
            return RedirectResponse("/admin/welcome", status_code=303, headers=HEADERS)
        from ..instances.registry import load_shared

        rows = await instance_rows(ctx())
        shared = load_shared() if ctx() is not None and ctx().instances is not None else {}
        return page(
            "users.html", active="users", device=dev.name, users=views.users(rows, shared),
            devices=svc.list_devices(), msg=msg[:300], ok=ok, roles=ROLES,
        )  # fmt: skip

    @app.get("/admin/features", response_class=HTMLResponse)
    async def console_features(request: Request, msg: str = "", ok: int = 1) -> Response:
        dev = device_of(request)
        if dev is None:
            return RedirectResponse("/admin/welcome", status_code=303, headers=HEADERS)
        fx = views.features(await instance_rows(ctx()))
        return page("features.html", active="features", device=dev.name, fx=fx, msg=msg[:300], ok=ok)

    @app.get("/admin/permissions", response_class=HTMLResponse)
    async def console_permissions(request: Request, msg: str = "", ok: int = 1) -> Response:
        dev = device_of(request)
        if dev is None:
            return RedirectResponse("/admin/welcome", status_code=303, headers=HEADERS)
        perms = views.permissions(await instance_rows(ctx()))
        return page("permissions.html", active="permissions", device=dev.name, perms=perms, msg=msg[:300],
                    ok=ok, labels=PERM_LABELS)  # fmt: skip

    @app.get("/admin/connections", response_class=HTMLResponse)
    async def console_connections(request: Request, msg: str = "", ok: int = 1) -> Response:
        dev = device_of(request)
        if dev is None:
            return RedirectResponse("/admin/welcome", status_code=303, headers=HEADERS)
        cx = views.connections(await instance_rows(ctx()))
        return page("connections.html", active="connections", device=dev.name, cx=cx, msg=msg[:300], ok=ok)

    @app.post("/admin/do", response_class=HTMLResponse)
    async def console_do(request: Request) -> Response:
        """Every console form posts here; destructive actions come back as a typed-confirmation page."""
        dev = device_of(request)
        if dev is None:
            return RedirectResponse("/admin/welcome", status_code=303, headers=HEADERS)
        form = await request.form()
        action, target = str(form.get("action", "")), str(form.get("target", ""))
        args = {k: str(form[k]) for k in FORM_ARGS if k in form}
        back = _back(str(form.get("back", "")))
        out = await ctl.run(
            f"console:{dev.name}", action, target, args,
            confirm=str(form.get("confirm", "")), typed=str(form.get("typed", "")),
        )  # fmt: skip
        if out.confirm is not None:
            return page("confirm.html", device=dev.name, action=action, target=target, args=args, back=back,
                        nonce=out.confirm["nonce"], phrase=out.confirm["phrase"])  # fmt: skip
        query = urlencode({"msg": out.line, "ok": int(out.ok)})
        return RedirectResponse(f"{back}?{query}", status_code=303, headers=HEADERS)

    @app.get("/admin/welcome", response_class=HTMLResponse)
    async def console_welcome(request: Request) -> Response:
        guard(request)
        return page("welcome.html")

    @app.get("/admin/pair", response_class=HTMLResponse)
    async def console_pair_form(request: Request, code: str = "") -> Response:
        guard(request)
        return page("pair.html", code=code[:20], error="")

    @app.post("/admin/pair", response_class=HTMLResponse)
    async def console_pair_submit(request: Request, code: str = Form(""), name: str = Form("")) -> Response:
        guard(request)
        got = svc.redeem(code, name or "Browser")
        if got is None:
            return page("pair.html", status=400, code="", error="That code is wrong, used or expired.")
        return signed_in(request, got[0])

    @app.get("/admin/login")
    async def console_login(request: Request, once: str = "") -> Response:
        guard(request)
        token = svc.take_once(once) if once else None
        if token is None or svc.authenticate(token) is None:
            return RedirectResponse("/admin/welcome", status_code=303, headers=HEADERS)
        return signed_in(request, token)

    @app.get("/admin/logout")
    async def console_logout(request: Request) -> Response:
        guard(request)
        resp = RedirectResponse("/admin/welcome", status_code=303, headers=HEADERS)
        resp.delete_cookie(COOKIE, path="/admin")
        return resp

    @app.get("/admin/pairing", response_class=HTMLResponse)
    async def console_pairing(request: Request) -> Response:
        dashboard_admin(request)
        return page("pairing.html", code=None, devices=svc.list_devices())

    @app.post("/admin/pairing", response_class=HTMLResponse)
    async def console_pairing_new(request: Request) -> Response:
        dashboard_admin(request)
        from ..util.qr import qr_png

        code, _ = svc.new_code("dashboard")
        url = f"{base_url(request)}/admin/pair?code={code}"
        qr = "data:image/png;base64," + base64.b64encode(qr_png(url, box_size=6)).decode()
        return page("pairing.html", code=code, url=url, qr=qr, devices=svc.list_devices())

    @app.post("/admin/pairing/revoke", response_class=HTMLResponse)
    async def console_pairing_revoke(request: Request, name: str = Form("")) -> Response:
        dashboard_admin(request)
        svc.revoke(name, "dashboard")
        return RedirectResponse("/admin/pairing", status_code=303, headers=HEADERS)

    # ---- JSON API ---------------------------------------------------------------------------------

    @app.post("/admin/api/v1/pair")
    async def api_pair(request: Request) -> JSONResponse:
        guard(request)
        try:
            data = await request.json()
        except ValueError:
            raise HTTPException(400, "invalid JSON") from None
        if not isinstance(data, dict):
            raise HTTPException(400, "expected a JSON object")
        got = svc.redeem(str(data.get("code", "")), str(data.get("name", "")) or "Mac")
        if got is None:
            raise HTTPException(403, "invalid or expired code")
        return JSONResponse({"token": got[0], "device": got[1].name}, headers=HEADERS)

    @app.post("/admin/api/v1/pair/local")
    async def api_pair_local(request: Request) -> JSONResponse:
        """The Mac app on this machine pairs itself: loopback only, no forwarding, and the admin instance's
        dashboard token as Bearer (whoever can read that file already is the admin)."""
        guard(request)
        host = request.client.host if request.client else ""
        c = ctx()
        dash = str(getattr(c, "token", "") or "")
        tok = _bearer(request)
        if (
            not is_loopback(host)
            or request.headers.get("x-forwarded-for")
            or not dash
            or not tok
            or not secrets.compare_digest(tok.encode(), dash.encode())
        ):
            raise HTTPException(403, "local pairing needs the dashboard token on this machine")
        try:
            data = await request.json()
        except ValueError:
            data = {}
        name = str(data.get("name", "") if isinstance(data, dict) else "")[:40] or "Mac app"
        code, _ = svc.new_code("local")
        got = svc.redeem(code, name)
        if got is None:
            raise HTTPException(429, "try again in a minute")
        return JSONResponse({"token": got[0], "device": got[1].name}, headers=HEADERS)

    @app.post("/admin/api/v1/session")
    async def api_session(request: Request) -> JSONResponse:
        require_device(request)
        token = _bearer(request)
        if not token:
            raise HTTPException(401, "Bearer token required")
        nonce = svc.issue_once(token)
        return JSONResponse({"path": f"/admin/login?once={nonce}"}, headers=HEADERS)

    @app.get("/admin/api/v1/overview")
    async def api_overview(request: Request) -> JSONResponse:
        require_device(request)
        return JSONResponse(views.overview(await instance_rows(ctx())), headers=HEADERS)

    @app.get("/admin/api/v1/users")
    async def api_users(request: Request) -> JSONResponse:
        require_device(request)
        from ..instances.registry import load_shared

        shared = load_shared() if ctx() is not None and ctx().instances is not None else {}
        return JSONResponse({"users": views.users(await instance_rows(ctx()), shared)}, headers=HEADERS)

    @app.get("/admin/api/v1/menubar")
    async def api_menubar(request: Request) -> JSONResponse:
        require_device(request)
        return JSONResponse(views.menubar(await instance_rows(ctx())), headers=HEADERS)

    @app.get("/admin/api/v1/audit")
    async def api_audit(request: Request, limit: int = 100) -> JSONResponse:
        require_device(request)
        entries = [e.as_dict() for e in svc.audit.recent(limit)]
        return JSONResponse({"entries": entries, "verified": svc.audit.verify()}, headers=HEADERS)

    @app.get("/admin/api/v1/features")
    async def api_features(request: Request) -> JSONResponse:
        require_device(request)
        return JSONResponse(views.features(await instance_rows(ctx())), headers=HEADERS)

    @app.get("/admin/api/v1/permissions")
    async def api_permissions(request: Request) -> JSONResponse:
        require_device(request)
        return JSONResponse({"instances": views.permissions(await instance_rows(ctx()))}, headers=HEADERS)

    @app.get("/admin/api/v1/connections")
    async def api_connections(request: Request) -> JSONResponse:
        require_device(request)
        return JSONResponse(views.connections(await instance_rows(ctx())), headers=HEADERS)

    @app.post("/admin/api/v1/control")
    async def api_control(request: Request) -> JSONResponse:
        """``{action, target, args, confirm, typed}``. A destructive action without ``confirm`` answers
        ``{ok: false, confirm: {nonce, phrase}}``; send it again with ``confirm: nonce, typed: phrase``."""
        dev = require_device(request)
        try:
            data = await request.json()
        except ValueError:
            raise HTTPException(400, "invalid JSON") from None
        if not isinstance(data, dict) or not isinstance(data.get("args", {}), dict):
            raise HTTPException(400, "expected {action, target, args}")
        out = await ctl.run(
            f"console:{dev.name}", str(data.get("action", "")), str(data.get("target", "")),
            data.get("args") or {}, confirm=str(data.get("confirm", "")), typed=str(data.get("typed", "")),
        )  # fmt: skip
        body = {"ok": out.ok, "line": out.line, "data": out.data, "confirm": out.confirm}
        return JSONResponse(body, headers=HEADERS)

    @app.get("/admin/api/v1/whoami")
    async def api_whoami(request: Request) -> JSONResponse:
        dev = require_device(request)
        return JSONResponse({"device": dev.name}, headers=HEADERS)
