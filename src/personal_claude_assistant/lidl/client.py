"""Minimal Lidl Plus client over httpx (no extra dependency). UNOFFICIAL: it talks to the app's API with
the app's OAuth client and version header, may break any time and is likely against Lidl's terms (the
user opted in, docs/lidl.md). Tokens never reach a log line or an exception message."""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, quote, urlparse

import httpx

from .parse import LidlApiError, LidlAuthError, LidlSchemaError

AUTH = "https://accounts.lidl.com"
TICKETS = "https://tickets.lidlplus.com/api"
CLIENT_ID = "LidlPlusNativeClient"
REDIRECT = "com.lidlplus.app://callback"
SCOPE = "openid profile offline_access lpprofile lpapis"
_BASIC = base64.b64encode(f"{CLIENT_ID}:secret".encode()).decode()  # the app's public client "secret"


def pkce() -> tuple[str, str]:
    """(verifier, S256 challenge)."""
    verifier = secrets.token_urlsafe(48)[:64]
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return verifier, base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def login_url(challenge: str, country: str, language: str, state: str = "") -> str:
    q = (
        f"client_id={CLIENT_ID}&response_type=code&scope={quote(SCOPE)}&redirect_uri={quote(REDIRECT)}"
        f"&code_challenge={challenge}&code_challenge_method=S256"
        f"&Country={country.upper()}&language={language.lower()}-{country.upper()}"
        + (f"&state={quote(state)}" if state else "")
    )
    return f"{AUTH}/connect/authorize?{q}"


def code_from(pasted: str) -> str:
    """The `code` from the pasted callback URL (or the bare code)."""
    pasted = pasted.strip()
    if "code=" in pasted:
        query = urlparse(pasted).query or pasted.split("?", 1)[-1]
        codes = parse_qs(query).get("code")
        if codes and codes[0]:
            return codes[0]
        raise ValueError("no code in that URL")
    if not pasted or any(c.isspace() for c in pasted):
        raise ValueError("paste the whole com.lidlplus.app://callback?code=... URL")
    return pasted


def _mask(value: str) -> str:
    if "@" in value:
        user, _, domain = value.partition("@")
        host, dot, tld = domain.rpartition(".")
        return f"{user[:1]}***@{(host or tld)[:1]}***{dot}{tld if host else ''}"
    return f"***{value[-2:]}" if len(value) > 4 else "***"


def mask_account(id_token: Any) -> str | None:
    """Masked e-mail (or phone) from the OpenID id token's claims; the signature is not needed here (it
    came straight from the token endpoint over TLS and is only shown, never trusted for access)."""
    if not isinstance(id_token, str) or id_token.count(".") != 2:
        return None
    try:
        part = id_token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
    except ValueError:
        return None
    if not isinstance(claims, dict):
        return None
    for key in ("email", "phone_number", "preferred_username"):
        if isinstance(claims.get(key), str) and claims[key]:
            return _mask(claims[key])
    return None


class LidlClient:
    def __init__(
        self,
        country: str,
        language: str,
        app_version: str,
        refresh_token: str | None,
        save_token: Callable[[str], None],
        transport: httpx.AsyncBaseTransport | None = None,
        timeout: float = 20.0,
    ) -> None:
        self.country, self.language, self.app_version = country.upper(), language.lower(), app_version
        self._refresh = refresh_token or ""
        self._save = save_token
        self._access = ""
        self._expires = datetime.min.replace(tzinfo=UTC)
        self._http = httpx.AsyncClient(transport=transport, timeout=timeout)
        self.account: str | None = None  # masked e-mail/phone from the id token (display only)
        self.fingerprint: str | None = None  # hashed account id (lidl/accounts.py: duplicate check)

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _token(self, payload: dict[str, str]) -> None:
        try:
            r = await self._http.post(
                f"{AUTH}/connect/token",
                data=payload,
                headers={"Authorization": f"Basic {_BASIC}", "Accept": "application/json"},
            )
        except httpx.HTTPError as e:
            raise LidlApiError(f"login server unreachable ({type(e).__name__})") from None
        if r.status_code in (400, 401, 403):
            raise LidlAuthError(f"login rejected (HTTP {r.status_code}); run lidl-login again")
        if not r.is_success:
            raise LidlApiError(f"login server answered HTTP {r.status_code}")
        try:
            data = r.json()
            access, expires = str(data["access_token"]), int(data.get("expires_in", 300))
        except (ValueError, KeyError, TypeError):
            raise LidlSchemaError("token answer changed shape") from None
        self._access = access
        self._expires = datetime.now(UTC) + timedelta(seconds=max(30, expires - 30))
        self.account = mask_account(data.get("id_token")) or self.account
        from .accounts import fingerprint

        self.fingerprint = fingerprint(data.get("id_token")) or self.fingerprint
        if new := data.get("refresh_token"):  # refresh tokens rotate: keep the newest one
            self._refresh = str(new)
            self._save(self._refresh)

    async def exchange_code(self, code: str, verifier: str) -> None:
        """One-time login: authorization code + PKCE verifier -> tokens (saved through `save_token`)."""
        await self._token(
            {
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": REDIRECT,
                "code_verifier": verifier,
            }
        )
        if not self._refresh:
            raise LidlAuthError("no refresh token in the login answer")

    async def _headers(self) -> dict[str, str]:
        if not self._access or datetime.now(UTC) >= self._expires:
            if not self._refresh:
                raise LidlAuthError("not logged in; run lidl-login")
            await self._token({"grant_type": "refresh_token", "refresh_token": self._refresh})
        return {
            "Authorization": f"Bearer {self._access}",
            "App-Version": self.app_version,
            "Operating-System": "Android",
            "App": "com.lidl.eci.lidlplus",
            "Accept-Language": self.language,
            "Country": self.country,
            "Accept": "application/json",
        }

    async def _get(self, url: str) -> Any:
        try:
            r = await self._http.get(url, headers=await self._headers())
        except httpx.HTTPError as e:
            raise LidlApiError(f"API unreachable ({type(e).__name__})") from None
        if r.status_code in (401, 403):
            raise LidlAuthError(f"API refused the login (HTTP {r.status_code})")
        if not r.is_success:
            hint = " (maybe lidl.app_version is outdated)" if r.status_code in (400, 410, 412, 426) else ""
            raise LidlApiError(f"API answered HTTP {r.status_code}{hint}")
        try:
            return r.json()
        except ValueError:
            raise LidlSchemaError("API answer is not JSON") from None

    async def tickets(self, page: int = 1) -> Any:
        return await self._get(f"{TICKETS}/v2/{self.country}/tickets?pageNumber={page}&onlyFavorite=false")

    async def ticket(self, ticket_id: str) -> Any:
        return await self._get(f"{TICKETS}/v3/{self.country}/tickets/{quote(ticket_id, safe='')}")
