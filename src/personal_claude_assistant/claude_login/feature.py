"""ClaudeLoginFeature (R09): notice when Claude's subscription login is gone, and log in again from the app.

Admin only. A user instance only loads the shared long-lived token (if the admin stored one) and, when its
replies show an auth error, hands "Claude login needed" to the admin (it never sees the login itself)."""

import logging
import time
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request

from ..config import ClaudeLoginConfig
from ..core.feature import ApiDeps, BackgroundTask, DoctorCheck, Feature, FeatureContext, ReplyHook
from ..doctor.checks import Check
from .status import is_auth_error, status_line
from .token import TokenError, load_token, token_path

log = logging.getLogger(__name__)
WATCH_LOGGER = "personal_claude_assistant"
USER_NOTE_GAP_S = 3600.0


class _AuthLogWatch(logging.Handler):
    """Errors logged anywhere in the app that look like an auth failure -> ``svc.suspect()``."""

    def __init__(self, on_suspect: Any) -> None:
        super().__init__(logging.WARNING)
        self.on_suspect = on_suspect

    def emit(self, record: logging.LogRecord) -> None:
        try:
            exc = record.exc_info[1] if record.exc_info else None
            text = f"{exc}" if exc is not None else record.getMessage()
            if is_auth_error(text):
                self.on_suspect()
        except Exception:  # noqa: BLE001 - a log handler must never raise
            pass


def _actor(device: Any) -> str:
    return f"app:{getattr(device, 'name', '') or 'device'}"


class ClaudeLoginFeature(Feature):
    name = "claude_login"
    config_model = ClaudeLoginConfig
    config_section = "claude_login"

    def __init__(self) -> None:
        self.svc: Any = None
        self.ctx: FeatureContext | None = None  # no __future__ annotations here: FastAPI reads Authed
        self.role = "admin"
        self._watch: _AuthLogWatch | None = None
        self._loop: Any = None
        self._user_noted = -1e9

    def build(self, ctx: FeatureContext, cfg: ClaudeLoginConfig) -> Any | None:
        settings = ctx.settings
        self.ctx, self.role = ctx, settings.instance.role
        tok = token_path(settings)
        if load_token(tok):
            log.info("claude login: using the stored long-lived token")
        if self.role == "user":
            return self  # only the reply hook below: tells the admin
        from ..admin_console.audit import AuditLog
        from ..admin_console.service import audit_path
        from .service import ClaudeLoginService

        try:
            audit = AuditLog(audit_path(settings))
        except Exception:  # noqa: BLE001 - no audit db is no reason to lose the login check
            log.exception("claude login: audit log unavailable")
            audit = None
        notify = ctx.notify.send if ctx.notify is not None else None
        self.svc = ClaudeLoginService(cfg, ctx.data_dir, tok, audit=audit, notify=notify)
        return self.svc

    def started(self, ctx: FeatureContext) -> None:
        if self.svc is None or self._watch is not None:
            return
        import asyncio

        try:
            self._loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        svc, loop = self.svc, self._loop
        self._watch = _AuthLogWatch(lambda: loop.call_soon_threadsafe(svc.suspect))
        logging.getLogger(WATCH_LOGGER).addHandler(self._watch)

    def background(self) -> list[BackgroundTask]:
        return [self.svc.loop] if self.svc is not None else []

    def reply_hooks(self) -> list[ReplyHook]:
        async def on_reply(channel: str, chat_id: str, text: str, ids: list[str], user_turn: bool) -> None:
            if not is_auth_error(text):
                return
            if self.svc is not None:
                self.svc.suspect(text)
                return
            notify = self.ctx.notify if self.ctx else None
            now = time.monotonic()
            if notify is not None and now - self._user_noted > USER_NOTE_GAP_S:
                self._user_noted = now
                person = self.ctx.settings.instance.person if self.ctx else ""
                await notify.to_admin(f"Claude login needed: {person or 'a user instance'} got an auth error")

        return [on_reply]

    def doctor_checks(self) -> dict[str, DoctorCheck]:
        if self.svc is None:
            return {}

        async def login() -> Check:
            st = await self.svc.check("doctor")
            line = status_line(st).removeprefix("Claude: ")
            if self.svc.needs_login(st):
                return Check("Claude login", False, line, "log in from the app: Server > Claude login")
            return Check("Claude login", st.logged_in is True, line)

        return {"Claude login": login}

    def api_routes(self, router: APIRouter, deps: ApiDeps) -> None:
        if self.svc is None or self.role == "user":
            return
        from ..app_api.api import SMALL_BODY, read_json

        Authed = Annotated[Any, Depends(deps.auth)]
        svc, feature = self.svc, self

        def need_admin() -> Any:
            if feature.role == "user":
                raise HTTPException(403, "admin only")
            return svc

        @router.get("/admin/claude")
        async def claude_status(device: Authed) -> dict[str, Any]:
            """Admin only: the Claude login status line and any running login."""
            return need_admin().view()

        @router.post("/admin/claude/check")
        async def claude_check(device: Authed) -> dict[str, Any]:
            await need_admin().check("app")
            return svc.view()

        @router.post("/admin/claude/login")
        async def claude_login_start(device: Authed) -> dict[str, Any]:
            """Start the URL + code login: ``flow.url`` is the sign-in page to open."""
            return await need_admin().start_login(_actor(device))

        @router.post("/admin/claude/login/code")
        async def claude_login_code(request: Request, device: Authed) -> dict[str, Any]:
            need_admin()
            data = await read_json(request, SMALL_BODY)
            code = data.get("code")
            if not isinstance(code, str):
                raise HTTPException(400, "code must be a string")
            try:
                return await svc.submit_code(_actor(device), code)
            except ValueError as e:
                raise HTTPException(400, str(e)) from None
            except RuntimeError as e:
                raise HTTPException(409, str(e)) from None

        @router.post("/admin/claude/login/cancel")
        async def claude_login_cancel(device: Authed) -> dict[str, Any]:
            return need_admin().cancel(_actor(device))

        @router.post("/admin/claude/token")
        async def claude_token(request: Request, device: Authed) -> dict[str, Any]:
            """Body ``{"token": ...}`` from ``claude setup-token``: stored (mode 600), never returned."""
            need_admin()
            data = await read_json(request, SMALL_BODY)
            token = data.get("token")
            if not isinstance(token, str):
                raise HTTPException(400, "token must be a string")
            try:
                return await svc.store_token(_actor(device), token)
            except TokenError as e:
                raise HTTPException(400, str(e)) from None

    async def close(self) -> None:
        if self._watch is not None:
            logging.getLogger(WATCH_LOGGER).removeHandler(self._watch)
            self._watch = None
        if self.svc is not None:
            self.svc.flow.cancel()
