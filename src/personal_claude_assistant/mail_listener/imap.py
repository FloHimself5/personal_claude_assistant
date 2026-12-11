"""Thin sync IMAP session (imapclient) and password lookup. The password is never logged."""

from __future__ import annotations

import logging
import os
import subprocess
import sys
from collections.abc import Callable
from email.header import decode_header, make_header
from typing import Any, Protocol

log = logging.getLogger(__name__)
logging.getLogger("imapclient").setLevel(logging.WARNING)  # its debug log would include protocol traffic

Envelope = tuple[str, str]
"""(sender address, subject)."""


class MailSession(Protocol):
    def select(self, folder: str, readonly: bool = False) -> int:
        """Selects the folder and returns its UIDVALIDITY."""
        ...

    def uids_above(self, uid: int) -> list[int]: ...
    def max_uid(self) -> int: ...
    def idle_start(self) -> None: ...
    def idle_check(self, timeout: float) -> list[Any]: ...
    def idle_done(self) -> None: ...
    def envelopes(self, uids: list[int]) -> dict[int, Envelope]: ...
    def folders(self) -> set[str]: ...
    def fetch_raw(self, uid: int) -> bytes:
        """Full RFC 822 message, without setting \\Seen."""
        ...

    def headers(self, uids: list[int]) -> dict[int, tuple[bytes, bool]]:
        """{uid: (raw header block, seen)} without setting \\Seen (mail triage; no bodies)."""
        ...

    def mark_seen(self, uids: list[int]) -> None: ...
    def move(self, uids: list[int], folder: str) -> None: ...
    def logout(self) -> None: ...


class PasswordError(RuntimeError):
    pass


class AuthError(ConnectionError):
    """The server rejected the credentials (retrying soon would only risk a lockout)."""


def keyring_password(service: str, account: str) -> str:
    """Password from the OS secret store through ``keyring`` (extra ``secrets``): Secret Service/KWallet
    on Linux, Credential Manager on Windows."""
    try:
        import keyring
    except ImportError:
        raise PasswordError(
            "password_keychain needs the keyring package on this OS (`uv sync --extra secrets`), "
            "or use password_env"
        ) from None
    try:
        pw = keyring.get_password(service, account)
    except Exception as e:  # noqa: BLE001 - backend errors (no secret service, locked store, …)
        raise PasswordError(f"keyring lookup failed ({type(e).__name__})") from None
    if not pw:
        raise PasswordError(f"keyring item '{service}' not found")
    return pw


def resolve_password(
    cfg: Any,
    run: Callable[..., Any] = subprocess.run,
    *,
    platform: str = sys.platform,
    keyring_get: Callable[[str, str], str] = keyring_password,
) -> str:
    """Password from the OS secret store (``password_keychain``: the macOS Keychain via ``security``,
    elsewhere ``keyring``) or the ``password_env`` variable."""
    if cfg.password_keychain is not None and platform != "darwin":
        return keyring_get(cfg.password_keychain.service, cfg.password_keychain.account)
    if cfg.password_keychain is not None:
        kc = cfg.password_keychain
        try:
            out = run(
                ["security", "find-generic-password", "-s", kc.service, "-a", kc.account, "-w"],
                capture_output=True,
                text=True,
                timeout=30,
            )
        except (OSError, subprocess.SubprocessError) as e:
            raise PasswordError(f"keychain lookup failed ({type(e).__name__})") from None
        if out.returncode != 0 or not out.stdout.strip():
            raise PasswordError(f"keychain item '{kc.service}' not found (exit {out.returncode})")
        return out.stdout.rstrip("\n")
    if cfg.password_env and (pw := os.environ.get(cfg.password_env)):
        return pw
    raise PasswordError("no mail password: set mail_listener.password_keychain or password_env")


def _text(v: bytes | str | None) -> str:
    if v is None:
        return ""
    s = v.decode("utf-8", "replace") if isinstance(v, bytes) else v
    try:
        return str(make_header(decode_header(s)))
    except Exception:
        return s


class ImapSession:
    """MailSession over imapclient (implicit TLS)."""

    def __init__(self, host: str, port: int, user: str, password: str, timeout: float = 60) -> None:
        from imapclient import IMAPClient

        self.client = IMAPClient(host, port=port, ssl=True, timeout=timeout)
        try:
            self.client.login(user, password)
        except Exception as e:
            self.logout()
            raise AuthError(f"IMAP login failed ({type(e).__name__})") from None

    def select(self, folder: str, readonly: bool = False) -> int:
        info = self.client.select_folder(folder, readonly=readonly)
        return int(info.get(b"UIDVALIDITY", 0))

    def uids_above(self, uid: int) -> list[int]:
        return [u for u in self.client.search(["UID", f"{uid + 1}:*"]) if u > uid]

    def max_uid(self) -> int:
        return max(self.client.search(["ALL"]), default=0)

    def idle_start(self) -> None:
        self.client.idle()

    def idle_check(self, timeout: float) -> list[Any]:
        return self.client.idle_check(timeout=timeout)

    def idle_done(self) -> None:
        self.client.idle_done()

    def envelopes(self, uids: list[int]) -> dict[int, Envelope]:
        out: dict[int, Envelope] = {}
        for uid, data in self.client.fetch(uids, ["ENVELOPE"]).items():
            env = data.get(b"ENVELOPE")
            if env is None:
                continue
            sender = ""
            if env.from_:
                a = env.from_[0]
                sender = f"{_text(a.mailbox)}@{_text(a.host)}".lower()
            out[uid] = (sender, _text(env.subject))
        return out

    def fetch_raw(self, uid: int) -> bytes:
        data = self.client.fetch([uid], ["BODY.PEEK[]"]).get(uid, {})
        return bytes(data.get(b"BODY[]", b""))

    def headers(self, uids: list[int]) -> dict[int, tuple[bytes, bool]]:
        if not uids:
            return {}
        out: dict[int, tuple[bytes, bool]] = {}
        for uid, data in self.client.fetch(uids, ["FLAGS", "BODY.PEEK[HEADER]"]).items():
            flags = {(f if isinstance(f, bytes) else str(f).encode()).lower() for f in data.get(b"FLAGS", ())}
            out[uid] = (bytes(data.get(b"BODY[HEADER]", b"")), b"\\seen" in flags)
        return out

    def mark_seen(self, uids: list[int]) -> None:
        from imapclient import SEEN

        self.client.add_flags(uids, [SEEN])

    def folders(self) -> set[str]:
        return {name for _flags, _delim, name in self.client.list_folders()}

    def move(self, uids: list[int], folder: str) -> None:
        if self.client.has_capability("MOVE"):
            self.client.move(uids, folder)
            return
        # Fallback: copy + flag only these UIDs; expunge only them (UIDPLUS), never the whole folder.
        from imapclient import DELETED

        self.client.copy(uids, folder)
        self.client.add_flags(uids, [DELETED])
        if self.client.has_capability("UIDPLUS"):
            self.client.uid_expunge(uids)

    def logout(self) -> None:
        try:
            self.client.logout()
        except Exception:
            try:
                self.client.shutdown()
            except Exception:
                pass
