"""The long-lived subscription token from ``claude setup-token`` (fallback to the URL + code login).

The CLI has no file or keychain slot for it: it reads ``CLAUDE_CODE_OAUTH_TOKEN`` from the environment. So
the token is kept in one file (mode 600) and put into this process's environment at start; the Agent SDK
passes the environment on to the CLI it runs. On a managed setup the file lives in
``<root>/shared/admin/`` so user instances on the same machine share the admin's login. The token is never
logged, returned or put into an error message."""

from __future__ import annotations

import os
import re
from collections.abc import MutableMapping
from pathlib import Path
from typing import Any

from .status import TOKEN_VAR

FILE_NAME = "claude_oauth_token"
_TOKEN = re.compile(r"^[A-Za-z0-9._~+/=-]{20,600}$")


class TokenError(ValueError):
    """A refused token (the message never contains the token)."""


def token_path(settings: Any) -> Path:
    if getattr(settings.instance, "managed", False):
        from ..instances.home import jarvis_root

        return jarvis_root() / "shared" / "admin" / FILE_NAME
    return Path(settings.data_dir) / FILE_NAME


def check_token(token: str) -> str:
    """The cleaned token, or TokenError. API keys are refused: Jarvis only runs on the subscription."""
    t = (token or "").strip()
    if t.startswith("sk-ant-api") or t.startswith("sk-ant-admin"):
        raise TokenError("that is an API key; Jarvis uses the Claude subscription (run `claude setup-token`)")
    if not _TOKEN.fullmatch(t):
        raise TokenError("that does not look like a token from `claude setup-token`")
    return t


def save_token(path: Path, token: str, environ: MutableMapping[str, str] | None = None) -> None:
    """Write the token (mode 600, created that way: never readable by others) and use it from now on."""
    t = check_token(token)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, t.encode())
    finally:
        os.close(fd)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)
    (os.environ if environ is None else environ)[TOKEN_VAR] = t


def load_token(path: Path, environ: MutableMapping[str, str] | None = None) -> bool:
    """At start: a stored token goes into the environment (unless one is set already). True if loaded."""
    env = os.environ if environ is None else environ
    if env.get(TOKEN_VAR):
        return False
    try:
        t = path.read_text(encoding="utf-8").strip()
    except OSError:
        return False
    try:
        env[TOKEN_VAR] = check_token(t)
    except TokenError:
        return False
    return True


def clear_token(path: Path, environ: MutableMapping[str, str] | None = None) -> bool:
    """Drop the stored token (after a normal login worked: it would otherwise win over that login)."""
    env = os.environ if environ is None else environ
    had = env.pop(TOKEN_VAR, None) is not None
    try:
        path.unlink()
        had = True
    except FileNotFoundError:
        pass
    return had


def has_token(path: Path) -> bool:
    try:
        return path.stat().st_size > 0
    except OSError:
        return False
