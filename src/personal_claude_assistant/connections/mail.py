"""M01: IMAP login from the app. Provider presets, a login test, the password in the OS keyring (service
`jarvis-mail`; 0600 file fallback). The password is never logged and never returned."""

from __future__ import annotations

import asyncio
import json
import logging
import os
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

SERVICE = "jarvis-mail"
PRESETS: dict[str, tuple[str, int]] = {
    "gmail": ("imap.gmail.com", 993),
    "icloud": ("imap.mail.me.com", 993),
    "gmx": ("imap.gmx.net", 993),
    "webde": ("imap.web.de", 993),
    "posteo": ("posteo.de", 993),
    "mailbox.org": ("imap.mailbox.org", 993),
}
PROVIDERS = [*PRESETS, "other"]
FILE = "mail/credentials.json"

LoginTest = Callable[[str, int, str, str], None]
"""(host, port, user, password); raises on a failed login."""


class MailError(ValueError):
    pass


@dataclass(frozen=True)
class MailAccount:
    provider: str
    host: str
    port: int
    user: str


def parse(data: dict[str, Any]) -> tuple[MailAccount, str]:
    provider = str(data.get("provider") or "").strip().lower()
    if provider not in PROVIDERS:
        raise MailError(f"provider must be one of {', '.join(PROVIDERS)}")
    user = str(data.get("user") or "").strip()
    password = str(data.get("app_password") or "")
    if not user or not password:
        raise MailError("user and app_password are required")
    if provider == "other":
        host = str(data.get("host") or "").strip()
        try:
            port = int(data.get("port") or 993)
        except (TypeError, ValueError):
            raise MailError("port must be a number") from None
        if not host or not 0 < port < 65536:
            raise MailError("provider other needs host and port")
    else:
        host, port = PRESETS[provider]
    return MailAccount(provider, host, port, user), password


def imap_login_test(host: str, port: int, user: str, password: str) -> None:
    from ..mail_listener.imap import ImapSession

    s = ImapSession(host, port, user, password, timeout=15)
    s.logout()


async def test_login(test: LoginTest, acct: MailAccount, password: str) -> None:
    try:
        await asyncio.to_thread(test, acct.host, acct.port, acct.user, password)
    except Exception as e:  # noqa: BLE001 - never echo server text (it may contain the user name)
        raise MailError(f"IMAP login failed ({type(e).__name__})") from None


# -- password storage ----------------------------------------------------------------------------


def _file(data_dir: Path) -> Path:
    return data_dir / FILE


def store_password(data_dir: Path, user: str, password: str) -> str:
    """Keyring first, else a 0600 file. Returns where it went ("keyring" | "file")."""
    try:
        import keyring

        keyring.set_password(SERVICE, user, password)
        _file(data_dir).unlink(missing_ok=True)
        return "keyring"
    except Exception as e:  # noqa: BLE001 - no backend (headless Linux), locked store, ...
        log.info("mail: keyring unavailable (%s), using a 0600 file", type(e).__name__)
    p = _file(data_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump({"user": user, "password": password}, f)
    os.chmod(p, 0o600)
    return "file"


def load_password(data_dir: Path, user: str) -> str | None:
    try:
        import keyring

        if pw := keyring.get_password(SERVICE, user):
            return pw
    except Exception:  # noqa: BLE001, S110
        pass
    try:
        v = json.loads(_file(data_dir).read_text(encoding="utf-8"))
        return str(v["password"]) if v.get("user") == user else None
    except (OSError, ValueError, KeyError, AttributeError):
        return None


def delete_password(data_dir: Path, user: str) -> None:
    try:
        import keyring

        keyring.delete_password(SERVICE, user)
    except Exception:  # noqa: BLE001, S110
        pass
    _file(data_dir).unlink(missing_ok=True)


def load_saved(data_dir: Path, saved: dict[str, Any]) -> tuple[MailAccount, str] | None:
    """The account saved from the app + its password, for the mail listener; None when not connected."""
    try:
        acct = MailAccount(str(saved["provider"]), str(saved["host"]), int(saved["port"]), str(saved["user"]))
    except (KeyError, TypeError, ValueError):
        return None
    pw = load_password(data_dir, acct.user)
    return (acct, pw) if pw else None
