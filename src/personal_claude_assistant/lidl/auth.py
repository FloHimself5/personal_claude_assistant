"""One-time Lidl login for the phone app's WebView: the server builds the authorize URL with PKCE (the
verifier stays here, keyed by `state`, 10 minutes), the app intercepts the `com.lidlplus.app://callback`
redirect and posts it back; the server exchanges the code and stores the refresh token."""

from __future__ import annotations

import secrets
import time
from collections.abc import Callable
from typing import Any

from .client import code_from, login_url, pkce

TTL_SECONDS = 600
MAX_PENDING = 20


class LoginError(ValueError):
    """Bad or expired state / URL (the app shows the message)."""


class PendingLogins:
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self.clock = clock
        self._pending: dict[str, tuple[str, float]] = {}  # state -> (verifier, expires)

    def _prune(self) -> None:
        now = self.clock()
        for k in [k for k, (_, exp) in self._pending.items() if exp <= now]:
            del self._pending[k]
        while len(self._pending) >= MAX_PENDING:
            del self._pending[next(iter(self._pending))]

    def start(self, country: str, language: str) -> dict[str, Any]:
        self._prune()
        state = secrets.token_urlsafe(24)
        verifier, challenge = pkce()
        self._pending[state] = (verifier, self.clock() + TTL_SECONDS)
        return {
            "auth_url": login_url(challenge, country, language, state),
            "state": state,
            "expires_in": TTL_SECONDS,
        }

    def take(self, state: str, url: str) -> tuple[str, str]:
        """(code, verifier) for a pending state; the state is used up either way."""
        self._prune()
        entry = self._pending.pop(str(state or ""), None)
        if entry is None:
            raise LoginError("unknown or expired login; start again")
        try:
            return code_from(str(url or "")), entry[0]
        except ValueError as e:
            raise LoginError(str(e)) from None
