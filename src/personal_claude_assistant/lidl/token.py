"""The Lidl refresh token: OS keyring (extra `secrets`) first, else a 0600 file in the data dir.
Same pattern as connections/mail.py. Never logged, never printed."""

from __future__ import annotations

import hashlib
import logging
import os
from pathlib import Path

log = logging.getLogger("assistant")

SERVICE = "jarvis-lidl"
ACCOUNT = "refresh_token"
FILE = "lidl_token"


def _file(data_dir: Path) -> Path:
    return data_dir / FILE


def _account(data_dir: Path) -> str:
    """One keyring entry per instance: several instances on one machine must not share a token."""
    return f"{ACCOUNT}:{hashlib.sha256(str(data_dir.resolve()).encode()).hexdigest()[:12]}"


def save_token(data_dir: Path, token: str) -> str:
    """Returns where it went ("keyring" | "file")."""
    try:
        import keyring

        keyring.set_password(SERVICE, _account(data_dir), token)
        _file(data_dir).unlink(missing_ok=True)
        return "keyring"
    except Exception as e:  # noqa: BLE001 - not installed, no backend, locked store, ...
        log.info("lidl: keyring unavailable (%s), using a 0600 file", type(e).__name__)
    p = _file(data_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(token)
    os.chmod(p, 0o600)
    return "file"


def load_token(data_dir: Path) -> str | None:
    try:
        import keyring

        if tok := keyring.get_password(SERVICE, _account(data_dir)):
            return tok
    except Exception:  # noqa: BLE001, S110
        pass
    try:
        return _file(data_dir).read_text(encoding="utf-8").strip() or None
    except OSError:
        return None


def delete_token(data_dir: Path) -> None:
    try:
        import keyring

        keyring.delete_password(SERVICE, _account(data_dir))
    except Exception:  # noqa: BLE001, S110
        pass
    _file(data_dir).unlink(missing_ok=True)
