"""OAuth for Google Calendar: one-time consent (desktop flow), then a stored, auto-refreshed token."""

from __future__ import annotations

import asyncio
import json
import logging
import os
from pathlib import Path
from typing import Any

from .client import CalendarError

log = logging.getLogger(__name__)

SCOPES = [
    "https://www.googleapis.com/auth/calendar.events",
    "https://www.googleapis.com/auth/calendar.readonly",
]
CLIENT_FILE = "client_secret.json"
TOKEN_FILE = "token.json"


class CalendarAuthError(RuntimeError):
    pass


def save_token(path: Path, creds: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(creds.to_json())
    os.chmod(tmp, 0o600)
    tmp.replace(path)


class TokenProvider:
    """Hands out a valid access token from `<dir>/token.json`, refreshing (and re-saving) it when needed."""

    def __init__(self, credentials_dir: Path) -> None:
        self.dir = credentials_dir
        self.token_path = credentials_dir / TOKEN_FILE
        self._creds: Any = None
        self._lock = asyncio.Lock()

    def available(self) -> bool:
        return self.token_path.exists()

    def _load(self) -> Any:
        from google.oauth2.credentials import Credentials

        return Credentials.from_authorized_user_info(
            json.loads(self.token_path.read_text(encoding="utf-8")), SCOPES
        )

    def _refresh(self, creds: Any) -> None:
        from google.auth.exceptions import TransportError
        from google.auth.transport.requests import Request

        try:
            creds.refresh(Request())
        except TransportError as e:  # offline: the consent is still good, so not a CalendarAuthError
            raise CalendarError(f"Google Calendar unreachable: {type(e).__name__}") from e
        save_token(self.token_path, creds)

    async def token(self) -> str:
        async with self._lock:
            if self._creds is None:
                if not self.available():
                    raise CalendarAuthError("not authorized; run `uv run calendar-auth`")
                self._creds = self._load()
            creds = self._creds
            if not creds.valid:
                if not creds.refresh_token:
                    raise CalendarAuthError("token expired without refresh token; run `uv run calendar-auth`")
                try:
                    await asyncio.to_thread(self._refresh, creds)
                except CalendarError:
                    raise
                except Exception as e:
                    self._creds = None
                    raise CalendarAuthError(f"token refresh failed ({type(e).__name__})") from e
            return str(creds.token)


def run_consent(credentials_dir: Path) -> None:
    """Opens the browser for consent (Desktop-app OAuth client) and stores the token."""
    from google_auth_oauthlib.flow import InstalledAppFlow

    client = credentials_dir / CLIENT_FILE
    if not client.exists():
        raise CalendarAuthError(f"{client} not found (download the Desktop-app OAuth client JSON there)")
    flow = InstalledAppFlow.from_client_secrets_file(str(client), SCOPES)
    creds = flow.run_local_server(port=0, open_browser=True)
    save_token(credentials_dir / TOKEN_FILE, creds)


def main() -> None:
    """`uv run calendar-auth [config.yaml]`: consent flow, then print the calendars found."""
    import sys

    from ..config import load_settings
    from ..util.console import tolerant_stdout
    from .client import GoogleCalendarClient

    tolerant_stdout()  # calendar names can hold any character

    settings = load_settings(sys.argv[1] if len(sys.argv) > 1 else "config.yaml")
    cdir = settings.calendar.credentials_dir
    try:
        run_consent(cdir)
    except CalendarAuthError as e:
        sys.exit(str(e))
    print(f"Token saved to {cdir / TOKEN_FILE}")

    async def show() -> None:
        client = GoogleCalendarClient(TokenProvider(cdir), settings.calendar.calendars)
        for c in await client.calendar_list():
            flags = " (primary)" if c.primary else ""
            flags += "" if c.selected else " (not selected)"
            print(f"- {c.name}{flags}\n  id: {c.id}")

    asyncio.run(show())
    if not settings.calendar.enabled:
        print("Set calendar.enabled: true in config.yaml, then restart the assistant.")
