"""Is the Claude Code CLI logged in? ``claude auth status --json`` (no model call), reduced to safe fields,
and a classifier for auth errors in replies / logs.

Jarvis uses the user's Claude subscription login, never an API key: the subprocess environment drops
``ANTHROPIC_API_KEY`` / ``ANTHROPIC_AUTH_TOKEN`` so a check always looks at the subscription login. The
account's e-mail, org and ids are never copied out of the CLI's answer."""

from __future__ import annotations

import asyncio
import json
import os
import re
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any

API_KEY_VARS = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")
TOKEN_VAR = "CLAUDE_CODE_OAUTH_TOKEN"

AUTH_ERROR = re.compile(
    r"not logged in|please run /login|run `?claude`? .*?/login|invalid api key|oauth token (has )?expired"
    r"|token (has )?expired|authentication_error|invalid (x-api-key|bearer token)|\b401\b.*unauthori[sz]ed"
    r"|unauthori[sz]ed.*\b401\b|login (has )?expired",
    re.IGNORECASE,
)
MAX_CLASSIFY = 600
"""Longer texts are ordinary answers (that may merely talk about logins): not classified."""


def is_auth_error(text: str | None) -> bool:
    """True when a reply / error text looks like the CLI's "not logged in / token expired" answer."""
    if not text:
        return False
    t = str(text).strip()
    return len(t) <= MAX_CLASSIFY and bool(AUTH_ERROR.search(t))


def cli_env(environ: Mapping[str, str] | None = None, *, keep_token: bool = True) -> dict[str, str]:
    """The environment for our CLI subprocesses: never an API key; the long-lived token only if asked."""
    env = dict(os.environ if environ is None else environ)
    for k in API_KEY_VARS:
        env.pop(k, None)
    if not keep_token:
        env.pop(TOKEN_VAR, None)
    return env


METHODS = {"claude.ai": "subscription", "claudeai": "subscription", "oauth_token": "token"}


@dataclass
class LoginStatus:
    logged_in: bool | None  # None: unknown (CLI missing / check failed)
    method: str = ""  # subscription | token | api_key | other | ""
    subscription: str = ""  # pro / max / ... (plan name only)
    expires_at: str | None = None
    checked_at: str | None = None
    error: str = ""

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> LoginStatus:
        li = d.get("logged_in")
        return cls(
            logged_in=li if isinstance(li, bool) else None,
            method=str(d.get("method") or "")[:20],
            subscription=str(d.get("subscription") or "")[:20],
            expires_at=str(d["expires_at"])[:40] if d.get("expires_at") else None,
            checked_at=str(d["checked_at"])[:40] if d.get("checked_at") else None,
            error=str(d.get("error") or "")[:160],
        )


def parse_status(raw: str) -> LoginStatus:
    """``claude auth status --json`` -> LoginStatus (only loggedIn, authMethod, subscriptionType, expiry)."""
    try:
        d = json.loads(raw)
    except (TypeError, ValueError):
        return LoginStatus(None, error="unreadable auth status")
    if not isinstance(d, dict):
        return LoginStatus(None, error="unreadable auth status")
    logged = d.get("loggedIn")
    method_raw = str(d.get("authMethod") or "").lower()
    method = METHODS.get(method_raw, "")
    if not method and method_raw:
        method = "api_key" if ("api" in method_raw or "console" in method_raw) else "other"
    sub = d.get("subscriptionType") or d.get("planTier") or ""
    exp = d.get("loginExpiresAt")
    return LoginStatus(
        logged_in=bool(logged) if isinstance(logged, bool) else None,
        method=method if logged else "",
        subscription=re.sub(r"[^A-Za-z0-9 _-]", "", str(sub))[:20] if logged else "",
        expires_at=str(exp)[:40] if exp and logged else None,
    )


Runner = Callable[[list[str], Mapping[str, str], float], Awaitable[tuple[int, str, str]]]
"""async run(argv, env, timeout) -> (returncode, stdout, stderr)."""


async def run_cli(argv: list[str], env: Mapping[str, str], timeout: float) -> tuple[int, str, str]:
    proc = await asyncio.create_subprocess_exec(
        *argv,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=dict(env),
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout)
    except TimeoutError:
        proc.kill()
        await proc.wait()
        raise
    return proc.returncode or 0, out.decode(errors="replace"), err.decode(errors="replace")


async def check_status(
    cli: str | None, run: Runner = run_cli, now: Callable[[], datetime] | None = None
) -> LoginStatus:
    stamp = (now or (lambda: datetime.now().astimezone()))().isoformat(timespec="seconds")
    if cli is None:
        return LoginStatus(None, checked_at=stamp, error="Claude CLI not found")
    try:
        code, out, _err = await run([cli, "auth", "status", "--json"], cli_env(), 30)
    except TimeoutError:
        return LoginStatus(None, checked_at=stamp, error="auth status timed out")
    except OSError as e:
        return LoginStatus(None, checked_at=stamp, error=f"CLI not runnable ({type(e).__name__})")
    st = parse_status(out)
    if st.logged_in is None and code != 0:
        st = LoginStatus(False, error="not logged in")  # older CLIs exit non-zero without JSON
    st.checked_at = stamp
    return st


LABELS = {"subscription": "subscription", "token": "long-lived token", "api_key": "API key", "other": "other"}


def status_line(st: LoginStatus | None) -> str:
    """``Claude: logged in (subscription) · checked HH:MM`` and its other forms."""
    if st is None or st.checked_at is None:
        return "Claude: not checked yet"
    try:
        hhmm = datetime.fromisoformat(st.checked_at).strftime("%H:%M")
    except ValueError:
        hhmm = "?"
    if st.logged_in is None:
        what = f"unknown ({st.error})" if st.error else "unknown"
    elif st.logged_in:
        what = f"logged in ({LABELS.get(st.method, st.method or 'subscription')})"
    else:
        what = "not logged in"
    return f"Claude: {what} · checked {hhmm}"
