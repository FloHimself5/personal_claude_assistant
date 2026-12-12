"""ClaudeLoginService: the status check (start + periodic + on an auth error), the "Claude login needed"
notice, and the two ways to log in from the phone (URL + code, or a pasted ``claude setup-token`` token).

Admin only, every login action audited (names and results only). Status is kept in
``<data_dir>/claude_login.json`` (safe fields only) for the admin console's Secrets page."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from ..core.interfaces import Card, CardButton
from .flow import DONE, LoginFlow, Spawner, spawn
from .status import LoginStatus, Runner, check_status, cli_env, is_auth_error, run_cli, status_line
from .token import TokenError, clear_token, has_token, save_token

log = logging.getLogger(__name__)

STATE_FILE = "claude_login.json"
DEEP_LINK = "jarvis://open/server/claude"
NOTICE_TEXT = (
    "Claude login needed: Jarvis cannot reach Claude (not logged in, or the login expired). "
    "Open login on the Server page to sign in from your phone."
)
SUSPECT_GAP_S = 120.0
TEST_PROMPT = "Reply with the single word OK."

Notify = Callable[..., Awaitable[Any]]


def read_state(data_dir: Path) -> LoginStatus | None:
    try:
        return LoginStatus.from_dict(json.loads((Path(data_dir) / STATE_FILE).read_text(encoding="utf-8")()))
    except (OSError, ValueError, AttributeError):
        return None


class ClaudeLoginService:
    def __init__(
        self,
        cfg: Any,
        data_dir: Path,
        token_file: Path,
        *,
        audit: Any = None,
        notify: Notify | None = None,
        cli: Callable[[], str | None] | None = None,
        run: Runner = run_cli,
        spawner: Spawner = spawn,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if cli is None:
            from ..doctor.checks import find_claude_cli

            cli = find_claude_cli
        self.cfg, self.data_dir, self.token_file = cfg, Path(data_dir), token_file
        self.audit, self.notify, self.cli, self.run, self.clock = audit, notify, cli, run, clock
        self.flow = LoginFlow(cli, spawner, timeout_s=cfg.flow_timeout_minutes * 60)
        self.status: LoginStatus | None = read_state(self.data_dir)
        self.notified = False
        self.wake = asyncio.Event()
        self._last_suspect = -1e9

    # ---- status ------------------------------------------------------------------------------------------

    def _save(self) -> None:
        if self.status is None:
            return
        path = self.data_dir / STATE_FILE
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text((json.dumps(self.status.as_dict())), encoding="utf-8", encoding="utf-8")
        except OSError:
            log.warning("claude login: could not save the status")

    def needs_login(self, st: LoginStatus | None = None) -> bool:
        st = st or self.status
        return st is not None and (st.logged_in is False or st.method == "api_key")

    async def check(self, reason: str = "") -> LoginStatus:
        st = await check_status(self.cli(), self.run)
        self.status = st
        self._save()
        log.info("claude login check (%s): %s", reason or "manual", status_line(st))
        if self.needs_login(st):
            if not self.notified:
                self.notified = True
                await self._notice()
        elif st.logged_in:
            self.notified = False
        return st

    async def _notice(self) -> None:
        if self.notify is None:
            log.warning("claude login needed (no notify)")
            return
        card = Card(
            title="Claude login needed",
            subtitle="Not logged in, or the login expired",
            accent="attention",
            buttons=[CardButton("Open login", url=DEEP_LINK)],
        )
        try:
            await self.notify(
                NOTICE_TEXT, None, card=card, kind="needs_you", open=DEEP_LINK, title="Claude login needed",
                audience="system",
            )  # fmt: skip
        except Exception:
            log.exception("claude login: notice failed")

    def suspect(self, text: str | None = None) -> bool:
        """An auth-looking error showed up (reply or log): re-check soon (at most every 2 minutes)."""
        if text is not None and not is_auth_error(text):
            return False
        now = self.clock()
        if now - self._last_suspect < SUSPECT_GAP_S:
            return False
        self._last_suspect = now
        self.wake.set()
        return True

    async def loop(self, stop: asyncio.Event) -> None:
        """Start check after a short delay, then every ``check_hours`` or at once after an auth error."""
        delay: float = max(0, self.cfg.check_delay_seconds)
        reason = "start"
        while not stop.is_set():
            waiter = asyncio.ensure_future(self.wake.wait())
            stopper = asyncio.ensure_future(stop.wait())
            done, pending = await asyncio.wait(
                {waiter, stopper}, timeout=delay, return_when=asyncio.FIRST_COMPLETED
            )
            for p in pending:
                p.cancel()
            if stop.is_set():
                return
            if waiter in done:
                reason = "auth error seen"
            self.wake.clear()
            try:
                await self.check(reason)
            except Exception:
                log.exception("claude login check failed")
            delay, reason = max(60.0, self.cfg.check_hours * 3600), "periodic"

    def view(self) -> dict[str, Any]:
        st = self.status
        return {
            "status": st.as_dict() if st else None,
            "line": status_line(st),
            "needs_login": self.needs_login(),
            "token_stored": has_token(self.token_file),
            "flow": self.flow.view(),
        }

    # ---- login -----------------------------------------------------------------------------------------

    def _audit(self, actor: str, action: str, result: str, **detail: Any) -> None:
        if self.audit is None:
            return
        try:
            self.audit.record(actor, action, "claude", detail or None, result)
        except Exception:
            log.exception("claude login: audit failed")

    async def start_login(self, actor: str) -> dict[str, Any]:
        view = await self.flow.start()
        self._audit(actor, "claude_login.start", "ok" if view.get("state") == "waiting_code" else "failed")
        return self.view()

    async def submit_code(self, actor: str, code: str) -> dict[str, Any]:
        ok = await self.flow.submit(code)  # ValueError / RuntimeError for the API to show
        if ok:
            clear_token(self.token_file)  # a stored token would win over the fresh login
            ok, err = await self._verify("subscription")
            self.flow.finish(ok, err)
        self._audit(actor, "claude_login.code", "ok" if ok else "failed")
        return self.view()

    async def store_token(self, actor: str, token: str) -> dict[str, Any]:
        try:
            save_token(self.token_file, token)
        except TokenError:
            self._audit(actor, "claude_login.token", "refused")
            raise
        ok, err = await self._verify("token")
        if not ok:
            clear_token(self.token_file)
        self.flow.finish(ok, err)
        self._audit(actor, "claude_login.token", "ok" if ok else "failed")
        return self.view()

    def cancel(self, actor: str) -> dict[str, Any]:
        self.flow.cancel()
        self._audit(actor, "claude_login.cancel", "ok")
        return self.view()

    async def _verify(self, how: str) -> tuple[bool, str]:
        st = await self.check(f"after login ({how})")
        if not st.logged_in:
            return False, "still not logged in"
        if st.method == "api_key":
            return False, "the CLI uses an API key; Jarvis needs the subscription login"
        if not self.cfg.test_call:
            return True, ""
        cli = self.cli()
        if cli is None:
            return False, "Claude CLI not found"
        argv = [cli, "-p", TEST_PROMPT, "--max-turns", "1"]
        try:
            rc, out, _err = await self.run(argv, cli_env(), 120)
        except (TimeoutError, OSError):
            return False, "the test call did not answer"
        if rc != 0 or not out.strip() or is_auth_error(out):
            return False, "the test call failed"
        return True, ""

    def done(self) -> bool:
        return self.flow.state == DONE
