# ruff: noqa: E501
"""Spotify Authorization Code flow with PKCE (no client secret). Token file `<data_dir>/spotify_token.json` (0600)."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import os
import secrets
import time
from pathlib import Path
from urllib.parse import urlencode

import httpx

log = logging.getLogger(__name__)

AUTHORIZE_URL = "https://accounts.spotify.com/authorize"
TOKEN_URL = "https://accounts.spotify.com/api/token"
SCOPES = (
    "user-read-playback-state user-modify-playback-state user-read-currently-playing "
    "user-read-private playlist-read-private playlist-modify-private playlist-modify-public user-library-read "
    "user-library-modify user-top-read user-read-recently-played"
)
PENDING_TTL = 600.0


class AuthError(Exception):
    """Login missing or failed (message is safe to show)."""


def make_verifier() -> str:
    return secrets.token_urlsafe(64)[:96]  # 43..128 chars of the unreserved set


def challenge_for(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


class SpotifyAuth:
    def __init__(
        self,
        client_id: str | None,
        redirect_uri: str,
        token_path: Path,
        transport: httpx.AsyncBaseTransport | None = None,
        clock=time.time,
    ) -> None:
        self.client_id = client_id
        self.redirect_uri = redirect_uri
        self.path = token_path
        self.transport = transport
        self.clock = clock
        self._pending: dict[str, tuple[str, float]] = {}  # state -> (verifier, created)
        self._tok: dict | None = None
        self._refresh_lock = asyncio.Lock()

    # -- token file ------------------------------------------------------------------------
    def _load(self) -> dict | None:
        if self._tok is None:
            try:
                self._tok = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return None
        return self._tok

    def _save(self, tok: dict) -> None:
        self._tok = tok
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps(tok))
        os.chmod(self.path, 0o600)

    @property
    def logged_in(self) -> bool:
        tok = self._load()
        return bool(tok and tok.get("refresh_token"))

    def logout(self) -> None:
        self._tok = None
        self.path.unlink(missing_ok=True)

    # -- login ------------------------------------------------------------------------------
    def login_url(self) -> str:
        if not self.client_id:
            raise AuthError("spotify.client_id is not set (see docs/spotify.md)")
        now = self.clock()
        self._pending = {s: v for s, v in self._pending.items() if now - v[1] < PENDING_TTL}
        state, verifier = secrets.token_urlsafe(16), make_verifier()
        self._pending[state] = (verifier, now)
        q = {
            "response_type": "code",
            "client_id": self.client_id,
            "scope": SCOPES,
            "redirect_uri": self.redirect_uri,
            "state": state,
            "code_challenge_method": "S256",
            "code_challenge": challenge_for(verifier),
        }
        return f"{AUTHORIZE_URL}?{urlencode(q)}"

    async def _token_request(self, data: dict) -> dict:
        async with httpx.AsyncClient(timeout=15, transport=self.transport) as c:
            r = await c.post(TOKEN_URL, data={**data, "client_id": self.client_id})
        if r.status_code != 200:
            try:
                err = r.json().get("error_description") or r.json().get("error")
            except ValueError:
                err = None
            raise AuthError(f"Spotify token request failed ({r.status_code}): {err or 'unknown error'}")
        return r.json()

    async def complete(self, code: str, state: str) -> None:
        """The callback: exchange the code (state must be one we issued)."""
        entry = self._pending.pop(state, None)
        if entry is None or self.clock() - entry[1] > PENDING_TTL:
            raise AuthError("unknown or expired login: run /music login again")
        body = await self._token_request(
            {
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": self.redirect_uri,
                "code_verifier": entry[0],
            }
        )
        self._save(
            {
                "access_token": body["access_token"],
                "refresh_token": body.get("refresh_token", ""),
                "expires_at": self.clock() + float(body.get("expires_in", 3600)),
            }
        )

    # -- access token ----------------------------------------------------------------------
    async def access_token(self) -> str:
        tok = self._load()
        if not tok or not tok.get("refresh_token"):
            raise AuthError("Not logged in to Spotify: run /spotify login")
        if self._fresh(tok):
            return tok["access_token"]
        # one refresh at a time: the refresh token changes with each use, so two requests that both
        # find the token expired must not both spend it (the second answer could log the account out)
        async with self._refresh_lock:
            tok = self._load()
            if not tok or not tok.get("refresh_token"):  # logged out while waiting
                raise AuthError("Not logged in to Spotify: run /spotify login")
            if self._fresh(tok):
                return tok["access_token"]  # refreshed by the request that held the lock before us
            body = await self._token_request(
                {"grant_type": "refresh_token", "refresh_token": tok["refresh_token"]}
            )
            self._save(
                {
                    "access_token": body["access_token"],
                    "refresh_token": body.get("refresh_token") or tok["refresh_token"],
                    "expires_at": self.clock() + float(body.get("expires_in", 3600)),
                }
            )
            return self._tok["access_token"]  # type: ignore[index]

    def _fresh(self, tok: dict) -> bool:
        return bool(tok.get("access_token")) and self.clock() < float(tok.get("expires_at", 0)) - 60
