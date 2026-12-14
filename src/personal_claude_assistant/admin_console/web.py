"""``/admin`` routes on the admin instance's dashboard server.

Every route first passes the network guard (404 outside loopback/tailnet). Console pages and the JSON API
need a console device token (Bearer header, or the httponly cookie the window gets through a one-time
nonce). Pairing codes are created from the dashboard (admin login) or with ``/console`` in chat.
Data comes only from ``instances/ops.overview`` rows (counts-only summaries) and the registry."""

import asyncio
import base64
import csv
import hashlib
import io
import json
import re
import secrets
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlencode

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from jinja2 import Environment, FileSystemLoader, select_autoescape

from ..instances.registry import ROLES
from . import automations, people, views
from .control import Controller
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
MOVED = {
    "/admin/users": "/admin/people",
    "/admin/features": "/admin/compare/features",
    "/admin/permissions": "/admin/compare/permissions",
    "/admin/connections": "/admin/compare/connections",
    "/admin/insights": "/admin/activity/usage",
    "/admin/agents": "/admin/activity/jobs",
    "/admin/audit": "/admin/activity/audit",
    "/admin/security": "/admin/system/health",
    "/admin/secrets": "/admin/people?tab=secrets",
}
"""Screens of the first console layout and where they live now (old links and bookmarks keep working)."""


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


_BACK = re.compile(r"/admin(/[A-Za-z0-9_./\-]*)?(\?sel=[A-Za-z0-9_.\-]{1,60})?")


def _back(path: str) -> str:
    """Where a form returns to: a console page only (no open redirect), old paths mapped to new ones;
    the only query kept is the selected row of a list (``?sel=<name>``)."""
    path = path or "/admin"
    ok = _BACK.fullmatch(path) is not None and "//" not in path and ".." not in path
    if not ok:
        return "/admin"
    base, _, query = path.partition("?")
    moved = MOVED.get(base, base)
    if "?" in moved:
        return moved
    return f"{moved}?{query}" if query else moved


def _with(back: str, params: dict[str, Any]) -> str:
    return back + ("&" if "?" in back else "?") + urlencode(params)


FORM_ARGS = ("feature", "on", "key", "value", "role", "service", "kind", "level")
EVENTS_TICK = 10.0
PING_EVERY = 20.0


def live_marks(rows: list[dict[str, Any]]) -> str:
    """What the Overview and the menu bar show, as a hash: states, spend, needs and job counts. Uptimes and
    other always-moving numbers are left out so an unchanged console sends no event."""
    mb = views.menubar(rows, limit=50)
    jobs = [(a["name"], a["queued"], a["running"], a["waiting"]) for a in views.agents(rows)]
    sec = [(x["name"], x["scan"], x["backup"]) for x in views.security(rows)]  # "Scan now" / "Backup now"
    body = json.dumps([mb, jobs, sec], sort_keys=True, default=str)
    return hashlib.sha256(body.encode()).hexdigest()[:16]


async def event_stream(
    marks: Callable[[], Awaitable[dict[str, str]]],
    disconnected: Callable[[], Awaitable[bool]],
    tick: float = EVENTS_TICK,
    max_ticks: int | None = None,
) -> AsyncIterator[str]:
    """``event: <name>`` whenever a mark changes (``overview``, ``audit``), a comment ping otherwise.
    Each event carries only the word ``changed``: clients fetch what they show."""
    seen = await marks()
    yield "retry: 5000\n\n"
    quiet = 0.0
    n = 0
    while max_ticks is None or n < max_ticks:
        n += 1
        await asyncio.sleep(tick)
        if await disconnected():
            return
        try:
            now = await marks()
        except Exception:  # noqa: BLE001 - one failed fetch is not an event
            continue
        changed = [k for k, v in now.items() if seen.get(k) != v]
        seen = now
        for k in changed:
            yield f"event: {k}\ndata: changed\n\n"
        quiet = 0.0 if changed else quiet + tick
        if quiet >= PING_EVERY:
            quiet = 0.0
            yield ": ping\n\n"


def _csv_safe(value: Any) -> str:
    """No spreadsheet formulas from audit text (a target or result starting with = + - @)."""
    text = str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@") else text


def register(app: FastAPI, svc: ConsoleService, controller: Controller | None = None) -> None:
    env = Environment(
        loader=FileSystemLoader(str(HERE / "templates")), autoescape=select_autoescape(["html"])
    )
    env.filters["ago"] = lambda ts: views.ago(ts, svc.clock())

    env.filters["when"] = lambda iso: views.when(iso, svc.clock())
    env.filters["hue"] = views.hue
    env.globals.update(feature_label=views.feature_label)

    def page(name: str, status: int = 200, **data: Any) -> HTMLResponse:
        html = env.get_template(name).render(**data)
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

    def own_name() -> str:
        c = ctx()
        return (c.settings.instance.name or "") if c is not None else ""

    ctl = controller or Controller(svc, lambda: instance_rows(ctx()), own=own_name)

    def https(request: Request) -> bool:
        return request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"

    def base_url(request: Request) -> str:
        scheme = "https" if https(request) else request.url.scheme
        host = request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc
        return f"{scheme}://{host}"

    def signed_in(request: Request, token: str, to: str = "/admin") -> Response:
        resp = RedirectResponse(to, status_code=303, headers=HEADERS)
        resp.set_cookie(
            COOKIE, token, max_age=svc.cfg.session_days * 86400, httponly=True, samesite="strict",
            secure=https(request), path="/admin",
        )  # fmt: skip
        return resp

    # ---- pages ----------------------------------------------------------------------------------

    def welcome() -> Response:
        return RedirectResponse("/admin/welcome", status_code=303, headers=HEADERS)

    def screen(
        name: str, dev: Any, rows: list[dict[str, Any]], active: str, status: int = 200, **data: Any
    ) -> HTMLResponse:
        """A console screen inside the window: sidebar (people, badges), toolbar, the screen's body."""
        return page(name, status, device=dev.name, nav=views.nav(rows), active=active, **data)

    def moved(new: str) -> Callable[[Request], Awaitable[Response]]:
        async def go(request: Request) -> Response:
            guard(request)
            if device_of(request) is None:
                return welcome()
            query = request.url.query
            to = new + (("&" if "?" in new else "?") + query if query else "")
            return RedirectResponse(to, status_code=303, headers=HEADERS)

        return go

    for old, new in MOVED.items():
        app.add_api_route(old, moved(new), methods=["GET"], include_in_schema=False)

    @app.get("/admin", response_class=HTMLResponse)
    async def console_overview(request: Request, msg: str = "", ok: int = 1) -> Response:
        dev = device_of(request)
        if dev is None:
            return welcome()
        rows = await instance_rows(ctx())
        from .ideas import collect

        return screen(
            "overview.html", dev, rows, "overview", ov=views.overview(rows), live=True,
            needs=views.attention_items(rows) + automations.attention(rows, ctl.root),
            ideas=collect(ctx(), rows), msg=msg[:300], ok=ok,
        )  # fmt: skip

    async def users_of(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        from ..instances.appupdate import state as app_state
        from ..instances.registry import load_shared

        shared = load_shared() if ctx() is not None and ctx().instances is not None else {}
        users = views.users(rows, shared)
        for u in users:
            try:
                s = app_state(u["name"], ctl.root)
            except ValueError:
                s = {"offered": "", "released_by": "", "build": ""}
            u.update(app_offered=s["offered"], app_released_by=s["released_by"], app_build=s["build"])
        return users

    @app.get("/admin/people", response_class=HTMLResponse)
    async def console_people(request: Request, tab: str = "", msg: str = "", ok: int = 1) -> Response:
        dev = device_of(request)
        if dev is None:
            return welcome()
        rows = await instance_rows(ctx())
        if tab and rows:
            first = quote(str(rows[0].get("name", "")), safe="")
            return RedirectResponse(f"/admin/people/{first}/{quote(tab, safe='')}", 303, headers=HEADERS)
        return screen("people.html", dev, rows, "people", users=await users_of(rows), msg=msg[:300], ok=ok)

    async def person_screen(
        dev: Any, name: str, tab: str, msg: str = "", ok: int = 1, sheet: dict[str, Any] | None = None
    ) -> Response:
        rows = await instance_rows(ctx())
        p = people.person(rows, name)
        if p is None or tab not in dict(people.TABS):
            raise HTTPException(404, "no such person or tab")
        data: dict[str, Any] = {}
        if tab == "status":
            u = next((u for u in await users_of(rows) if u["name"] == name), {})
            data["share_points"] = u.get("share_points") or []
            spend = [float(x) for x in p["usage_7d"] if isinstance(x, int | float)]
            data["spend_bars"] = views.bars(spend, []) if spend else None
        elif tab == "secrets":
            found = await ctl.secrets(only=name)
            data["secrets"] = found[0] if found else None
        elif tab == "automations":
            row = people.find(rows, name) or {}
            data["auto"] = automations.person_kinds(name, row, ctl.root)
        elif tab == "phone":
            u = next((u for u in await users_of(rows) if u["name"] == name), {})
            data["app"] = {"offered": u.get("app_offered", ""), "released_by": u.get("app_released_by", ""),
                           "build": u.get("app_build", "")}  # fmt: skip
        return screen("person.html", dev, rows, f"people/{name}", person=p, tab=tab, tabs=people.TABS,
                      roles=ROLES, perm_names=views.PERM_NAMES, msg=msg[:300], ok=ok, sheet=sheet,
                      live=tab in ("status", "connections"), **data)  # fmt: skip

    @app.get("/admin/people/{name}", response_class=HTMLResponse)
    async def console_person(request: Request, name: str, msg: str = "", ok: int = 1) -> Response:
        dev = device_of(request)
        if dev is None:
            return welcome()
        return await person_screen(dev, name, "status", msg, ok)

    @app.get("/admin/people/{name}/{tab}", response_class=HTMLResponse)
    async def console_person_tab(
        request: Request, name: str, tab: str, msg: str = "", ok: int = 1
    ) -> Response:
        dev = device_of(request)
        if dev is None:
            return welcome()
        return await person_screen(dev, name, tab, msg, ok)

    @app.post("/admin/people/{name}/permissions", response_class=HTMLResponse)
    async def console_person_permissions(request: Request, name: str) -> Response:
        """The permissions form: every changed field goes through the controller as its own ``perm`` action
        (checked, written to the overlay, audited, the user told), unchanged fields send nothing."""
        dev = device_of(request)
        if dev is None:
            return welcome()
        row = people.find(await instance_rows(ctx()), name)
        if row is None:
            raise HTTPException(404, "no such person")
        form = await request.form()
        values = people.form_values({
            "models": form.getlist("models"), "tools": form.getlist("tools"),
            "custom_tools": form.get("custom_tools", ""),
            "daily_budget_usd": form.get("daily_budget_usd", ""),
            "max_concurrent": form.get("max_concurrent", ""),
        })  # fmt: skip
        todo = people.changed(people.perm_options(row), values)
        lines, good = [], True
        for key, value in todo.items():
            out = await ctl.run(f"console:{dev.name}", "perm", name, {"key": key, "value": value})
            good = good and out.ok
            lines.append(out.line if out.ok else f"{views.PERM_NAMES[key]}: {out.line}")
        msg = "; ".join(lines) if lines else "Nothing changed."
        back = f"/admin/people/{quote(name, safe='')}/permissions"
        return RedirectResponse(_with(back, {"msg": msg[:300], "ok": int(good)}), 303, headers=HEADERS)

    @app.get("/admin/compare/features", response_class=HTMLResponse)
    async def console_features(
        request: Request, sel: str = "", show: str = "", msg: str = "", ok: int = 1
    ) -> Response:
        dev = device_of(request)
        if dev is None:
            return welcome()
        rows = await instance_rows(ctx())
        fx = views.features(rows)
        pick = next((r for r in fx["rows"] if r["feature"] == sel), None)
        recent = []
        if pick is not None:
            key = f"{pick['feature']}.enabled"
            recent = [e for e in svc.audit.recent(300) if key in json.dumps(e.as_dict()["detail"])][:5]
        return screen("compare_features.html", dev, rows, "compare/features", fx=fx, sel=sel[:60], pick=pick,
                      recent=recent, show=show, changed_n=sum(1 for r in fx["rows"] if r["changed"]),
                      msg=msg[:300], ok=ok)  # fmt: skip

    @app.get("/admin/compare/permissions", response_class=HTMLResponse)
    async def console_permissions(request: Request, msg: str = "", ok: int = 1) -> Response:
        dev = device_of(request)
        if dev is None:
            return welcome()
        rows = await instance_rows(ctx())
        return screen("compare_permissions.html", dev, rows, "compare/permissions",
                      perms=views.permissions(rows), fields=list(views.PERM_FIELDS.items()),
                      names=views.PERM_NAMES, shown=views.shown, msg=msg[:300], ok=ok)  # fmt: skip

    @app.get("/admin/compare/automations", response_class=HTMLResponse)
    async def console_automations(request: Request, msg: str = "", ok: int = 1) -> Response:
        dev = device_of(request)
        if dev is None:
            return welcome()
        rows = await instance_rows(ctx())
        return screen("compare_automations.html", dev, rows, "compare/automations",
                      ax=automations.matrix(rows, ctl.root), msg=msg[:300], ok=ok)  # fmt: skip

    @app.get("/admin/activity/did", response_class=HTMLResponse)
    async def console_did(request: Request, person: str = "", kind: str = "", state: str = "") -> Response:
        dev = device_of(request)
        if dev is None:
            return welcome()
        rows = await instance_rows(ctx())
        fd = automations.feed(rows, ctl.root, person[:60], kind[:80], state[:20])
        return screen("did.html", dev, rows, "activity/did", fd=fd, person=person[:60], kind=kind[:80],
                      state=state[:20], live=True)  # fmt: skip

    @app.get("/admin/compare/connections", response_class=HTMLResponse)
    async def console_connections(request: Request, sel: str = "", msg: str = "", ok: int = 1) -> Response:
        dev = device_of(request)
        if dev is None:
            return welcome()
        rows = await instance_rows(ctx())
        cx = views.connections(rows)
        pick = next((r for r in cx["rows"] if r["service"] == sel), None)
        return screen("compare_connections.html", dev, rows, "compare/connections", cx=cx, sel=sel[:60],
                      pick=pick, msg=msg[:300], ok=ok)  # fmt: skip

    @app.get("/admin/activity/usage", response_class=HTMLResponse)
    async def console_insights(request: Request, days: int = 7) -> Response:
        dev = device_of(request)
        if dev is None:
            return welcome()
        rows = await instance_rows(ctx())
        return screen("usage.html", dev, rows, "activity/usage", ins=views.insights(rows, days), live=True)

    @app.get("/admin/activity/jobs", response_class=HTMLResponse)
    async def console_agents(request: Request, person: str = "") -> Response:
        dev = device_of(request)
        if dev is None:
            return welcome()
        rows = await instance_rows(ctx())
        jt = people.jobs_table(rows, person[:60])
        return screen("jobs.html", dev, rows, "activity/jobs", jt=jt, person=person[:60], live=True)

    @app.get("/admin/activity/audit", response_class=HTMLResponse)
    async def console_audit(
        request: Request, q: str = "", actor: str = "", action: str = "", limit: int = 200
    ) -> Response:
        dev = device_of(request)
        if dev is None:
            return welcome()
        rows = await instance_rows(ctx())
        au = views.audit(svc.audit.recent(limit), q[:80], actor[:40], action[:60])
        return screen("audit.html", dev, rows, "activity/audit", au=au, verified=svc.audit.verify(),
                      q=q[:80], actor=actor[:40], action=action[:60], limit=limit, live=True,
                      live_events="audit")  # fmt: skip

    @app.get("/admin/system/health", response_class=HTMLResponse)
    async def console_security(request: Request, msg: str = "", ok: int = 1) -> Response:
        dev = device_of(request)
        if dev is None:
            return welcome()
        rows = await instance_rows(ctx())
        return screen("health.html", dev, rows, "system/health", sx=views.security(rows), live=True,
                      msg=msg[:300], ok=ok)  # fmt: skip

    @app.get("/admin/system/updates", response_class=HTMLResponse)
    async def console_updates(request: Request, msg: str = "", ok: int = 1) -> Response:
        dev = device_of(request)
        if dev is None:
            return welcome()
        rows = await instance_rows(ctx())
        updates = {x["name"]: x["update"] for x in views.security(rows) if isinstance(x["update"], dict)}
        return screen("updates.html", dev, rows, "system/updates", users=await users_of(rows),
                      updates=updates, msg=msg[:300], ok=ok)  # fmt: skip

    @app.get("/admin/system/devices", response_class=HTMLResponse)
    async def console_devices(request: Request, msg: str = "", ok: int = 1) -> Response:
        dev = device_of(request)
        if dev is None:
            return welcome()
        rows = await instance_rows(ctx())
        return screen("devices.html", dev, rows, "system/devices", devices=svc.list_devices(),
                      here=f"{base_url(request)}/admin", ring=svc.findphone is not None,
                      msg=msg[:300], ok=ok)  # fmt: skip

    @app.post("/admin/findphone")
    async def console_findphone(request: Request) -> Response:
        """Ring / stop this instance's own phone(s); the real result comes back as the page's flash line."""
        dev = device_of(request)
        if dev is None:
            return welcome()
        form = await request.form()
        ok, text = await svc.ring(
            f"console:{dev.name}", str(form.get("device", ""))[:100], stop=form.get("action") == "stop"
        )
        back = _back(str(form.get("back", "")))
        return RedirectResponse(_with(back, {"msg": text, "ok": int(ok)}), status_code=303, headers=HEADERS)

    @app.get("/admin/audit.csv")
    async def console_audit_csv(
        request: Request, q: str = "", actor: str = "", action: str = "", limit: int = 1000
    ) -> Response:
        dev = device_of(request)
        if dev is None:
            raise HTTPException(401, "console token required")
        au = views.audit(svc.audit.recent(limit), q[:80], actor[:40], action[:60])
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["id", "at", "actor", "action", "target", "detail", "result"])
        for e in au["entries"]:
            cells = [
                e["id"],
                e["at"],
                e["actor"],
                e["action"],
                e["target"],
                json.dumps(e["detail"]),
                e["result"],
            ]
            w.writerow([_csv_safe(c) for c in cells])
        headers = {**HEADERS, "Content-Disposition": 'attachment; filename="jarvis-admin-audit.csv"'}
        return Response(buf.getvalue(), media_type="text/csv", headers=headers)

    async def marks() -> dict[str, str]:
        last = svc.audit.recent(1)
        return {"overview": live_marks(await instance_rows(ctx())), "audit": str(last[0].id if last else 0)}

    @app.get("/admin/events")
    async def console_events(request: Request) -> Response:
        """Server-sent events for the console pages and the Mac menu bar: ``overview`` / ``audit``."""
        require_device(request)
        stream = event_stream(marks, request.is_disconnected, tick=getattr(svc, "events_tick", EVENTS_TICK))
        return StreamingResponse(stream, media_type="text/event-stream",
                                 headers={**HEADERS, "X-Accel-Buffering": "no"})  # fmt: skip

    @app.get("/admin/restart/{name}", response_class=HTMLResponse)
    async def console_restart_confirm(request: Request, name: str) -> Response:
        """From the Mac menu bar: the usual typed confirmation; nothing restarts on this GET."""
        dev = device_of(request)
        if dev is None:
            return welcome()
        out = await ctl.run(f"console:{dev.name}", "restart", name)
        if out.confirm is None:
            return RedirectResponse(
                _with("/admin", {"msg": out.line, "ok": 0}), status_code=303, headers=HEADERS
            )
        back = f"/admin/people/{quote(name, safe='')}"
        sheet = {"action": "restart", "target": name, "args": {}, "back": back,
                 "nonce": out.confirm["nonce"], "phrase": out.confirm["phrase"]}  # fmt: skip
        return await person_screen(dev, name, "status", sheet=sheet)

    @app.get("/admin/restart-status")
    async def console_restart_status(
        request: Request, name: str = "", since: float | None = None
    ) -> JSONResponse:
        """Where a restart stands: restarting / back (with the start check) / failed."""
        require_device(request)
        return JSONResponse(await ctl.restart_status(name, since), headers=HEADERS)

    @app.post("/admin/do", response_class=HTMLResponse)
    async def console_do(request: Request) -> Response:
        """Every console form posts here; destructive actions come back as a typed-confirmation page."""
        dev = device_of(request)
        if dev is None:
            return welcome()
        form = await request.form()
        action, target = str(form.get("action", "")), str(form.get("target", ""))
        args = {k: str(form[k]) for k in FORM_ARGS if k in form}
        back = _back(str(form.get("back", "")))
        out = await ctl.run(
            f"console:{dev.name}", action, target, args,
            confirm=str(form.get("confirm", "")), typed=str(form.get("typed", "")),
        )  # fmt: skip
        if out.confirm is not None:
            sheet = {"action": action, "target": target, "args": args, "back": back,
                     "nonce": out.confirm["nonce"], "phrase": out.confirm["phrase"]}  # fmt: skip
            if request.headers.get("x-jarvis-sheet"):  # the page shows it as a sheet over itself
                html = env.get_template("_sheet.html").render(sheet=sheet)
                return HTMLResponse(html, headers={**HEADERS, "X-Sheet": "1"})
            return screen("confirm.html", dev, await instance_rows(ctx()), "", sheet=sheet)
        params = {"msg": out.line, "ok": int(out.ok)}
        if action == "restart" and out.ok:
            params["restart"] = target  # the page then follows the restart (see _app.js)
        return RedirectResponse(_with(back, params), status_code=303, headers=HEADERS)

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
    async def console_login(request: Request, once: str = "", next: str = "") -> Response:
        guard(request)
        token = svc.take_once(once) if once else None
        if token is None or svc.authenticate(token) is None:
            return RedirectResponse("/admin/welcome", status_code=303, headers=HEADERS)
        return signed_in(request, token, _back(next))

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
    async def console_pairing_revoke(
        request: Request, name: str = Form(""), typed: str = Form("")
    ) -> Response:
        """Two steps: the first post asks to type the device name, the second revokes when it matches."""
        dashboard_admin(request)
        devices = svc.list_devices()
        if name not in {d.name for d in devices}:
            return page("pairing.html", status=404, code=None, devices=devices, error="No such device.")
        if not typed:
            return page("pairing.html", code=None, devices=devices, confirm=name)
        if not secrets.compare_digest(typed.strip().encode(), name.encode()):
            svc.audit.record("dashboard", "console.revoke", name, result="refused: not confirmed")
            return page("pairing.html", status=400, code=None, devices=devices, confirm=name,
                        error="The typed name did not match; nothing was revoked.")  # fmt: skip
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
    async def api_audit(
        request: Request, limit: int = 100, q: str = "", actor: str = "", action: str = ""
    ) -> JSONResponse:
        require_device(request)
        au = views.audit(svc.audit.recent(limit), q[:80], actor[:40], action[:60])
        return JSONResponse({"entries": au["entries"], "verified": svc.audit.verify()}, headers=HEADERS)

    @app.get("/admin/api/v1/insights")
    async def api_insights(request: Request, days: int = 7) -> JSONResponse:
        require_device(request)
        return JSONResponse(views.insights(await instance_rows(ctx()), days), headers=HEADERS)

    @app.get("/admin/api/v1/agents")
    async def api_agents(request: Request) -> JSONResponse:
        require_device(request)
        return JSONResponse({"instances": views.agents(await instance_rows(ctx()))}, headers=HEADERS)

    @app.get("/admin/api/v1/security")
    async def api_security(request: Request) -> JSONResponse:
        require_device(request)
        return JSONResponse({"instances": views.security(await instance_rows(ctx()))}, headers=HEADERS)

    @app.get("/admin/api/v1/secrets")
    async def api_secrets(request: Request) -> JSONResponse:
        """Which keys and credentials each instance has: names, set / missing, last changed. No values."""
        require_device(request)
        return JSONResponse({"instances": await ctl.secrets()}, headers=HEADERS)

    @app.get("/admin/api/v1/features")
    async def api_features(request: Request) -> JSONResponse:
        require_device(request)
        return JSONResponse(views.features(await instance_rows(ctx())), headers=HEADERS)

    @app.get("/admin/api/v1/permissions")
    async def api_permissions(request: Request) -> JSONResponse:
        require_device(request)
        return JSONResponse({"instances": views.permissions(await instance_rows(ctx()))}, headers=HEADERS)

    @app.get("/admin/api/v1/permissions/options")
    async def api_permission_options(request: Request) -> JSONResponse:
        """What the permissions form offers per instance: model aliases, the tool groups a user instance
        denies (and any custom patterns already enabled), current and pending values."""
        require_device(request)
        rows = await instance_rows(ctx())
        found = [{"name": r.get("name", ""), **people.perm_options(r)} for r in rows]
        body = {"tools": people.tool_options(), "instances": found}
        return JSONResponse(body, headers=HEADERS)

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
