"""Portable secret store: macOS Keychain (``security``) or a 0600 JSON file (Linux default).

Interface: ``get/set/delete(service, account)``. The backend is picked by ``secrets.backend``
(``auto|keychain|file``; auto = keychain on macOS, file elsewhere) and configured once at startup via
``configure``. Values are never logged and never appear in error messages (``mask``).
Stdlib only. An ``age`` backend is deliberately not offered (see docs/platforms.md)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

Runner = Callable[..., Any]
FILE_NAME = "secrets.json"


class SecretError(RuntimeError):
    """A secret could not be read or written. The message never contains a secret value."""


def mask(text: str, *values: str) -> str:
    """``text`` with every secret value (len >= 1) replaced by ``***``."""
    for v in values:
        if v:
            text = text.replace(v, "***")
    return text


_state: dict[str, Any] = {"backend": "auto", "path": None}


def configure(backend: str = "auto", path: Path | None = None) -> None:
    _state["backend"] = backend
    _state["path"] = path


def default_path(env: dict[str, str] | None = None) -> Path:
    env = os.environ if env is None else env
    base = Path(env["XDG_CONFIG_HOME"]) if env.get("XDG_CONFIG_HOME") else Path.home() / ".config"
    return base / "personal-claude-assistant" / FILE_NAME


def resolve_backend(backend: str | None = None, platform: str | None = None) -> str:
    """``keychain`` or ``file``."""
    b = backend or _state["backend"]
    if b in ("keychain", "file"):
        return b
    return "keychain" if (platform or sys.platform) == "darwin" else "file"


def _path(path: Path | None) -> Path:
    return path or _state["path"] or default_path()


# --- file backend -------------------------------------------------------------------------------------


def _load(path: Path) -> dict[str, str]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        raise SecretError(f"secrets file unreadable ({type(e).__name__})") from None
    return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}


def _save(path: Path, data: dict[str, str]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".secrets-")
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f)
            os.replace(tmp, path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
    except OSError as e:
        raise SecretError(f"secrets file not writable ({type(e).__name__})") from None


def _key(service: str, account: str) -> str:
    return f"{service}\x1f{account}"


# --- public API ---------------------------------------------------------------------------------------


def get(
    service: str,
    account: str,
    *,
    backend: str | None = None,
    platform: str | None = None,
    run: Runner = subprocess.run,
    path: Path | None = None,
) -> str:
    if resolve_backend(backend, platform) == "keychain":
        try:
            r = run(
                ["security", "find-generic-password", "-s", service, "-a", account, "-w"],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
        except (OSError, subprocess.SubprocessError) as e:
            raise SecretError(f"keychain lookup failed ({type(e).__name__})") from None
        if r.returncode != 0 or not r.stdout.strip():
            raise SecretError(f"keychain item '{service}' not found (exit {r.returncode})")
        return r.stdout.rstrip("\n")
    value = _load(_path(path)).get(_key(service, account))
    if not value:
        raise SecretError(f"secret '{service}' not found in the secrets file")
    return value


def set(  # noqa: A001 - the interface name
    service: str,
    account: str,
    value: str,
    *,
    backend: str | None = None,
    platform: str | None = None,
    run: Runner = subprocess.run,
    path: Path | None = None,
) -> None:
    if resolve_backend(backend, platform) == "keychain":
        try:
            r = run(
                ["security", "add-generic-password", "-U", "-s", service, "-a", account, "-w", value],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
        except (OSError, subprocess.SubprocessError) as e:
            raise SecretError(mask(f"keychain write failed ({type(e).__name__})", value)) from None
        if r.returncode != 0:
            raise SecretError(f"keychain write failed (exit {r.returncode})")
        return
    p = _path(path)
    data = _load(p)
    data[_key(service, account)] = value
    _save(p, data)


def delete(
    service: str,
    account: str,
    *,
    backend: str | None = None,
    platform: str | None = None,
    run: Runner = subprocess.run,
    path: Path | None = None,
) -> bool:
    """True when something was removed."""
    if resolve_backend(backend, platform) == "keychain":
        try:
            r = run(
                ["security", "delete-generic-password", "-s", service, "-a", account],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
        except (OSError, subprocess.SubprocessError) as e:
            raise SecretError(f"keychain delete failed ({type(e).__name__})") from None
        return r.returncode == 0
    p = _path(path)
    data = _load(p)
    if data.pop(_key(service, account), None) is None:
        return False
    _save(p, data)
    return True


def file_problem(path: Path | None = None) -> str | None:
    """Doctor hint for the file backend: None when fine or absent, else what is wrong."""
    p = _path(path)
    try:
        st = p.stat()
    except OSError:
        return None
    if st.st_mode & 0o077:
        return f"secrets file is accessible to others (mode {st.st_mode & 0o777:o}); run chmod 600 on it"
    return None


def migrate_from_keychain(
    items: list[tuple[str, str]],
    *,
    run: Runner = subprocess.run,
    path: Path | None = None,
) -> tuple[int, list[str]]:
    """Copy Keychain items into the file store. Returns ``(copied, failure messages)``; never values."""
    copied, failed = 0, []
    for service, account in items:
        try:
            value = get(service, account, backend="keychain", run=run)
            set(service, account, value, backend="file", path=path)
            copied += 1
        except SecretError as e:
            failed.append(f"{service}/{account}: {e}")
    return copied, failed


def main(argv: list[str] | None = None) -> int:
    """``python -m personal_claude_assistant.util.secrets [config.yaml]``: run on the Mac, copies the
    Keychain items named in the config into the secrets file. Prints counts only, never values."""
    args = sys.argv[1:] if argv is None else argv
    from ..config import load_settings

    s = load_settings(args[0] if args else "config.yaml")
    items: list[tuple[str, str]] = []
    ml = getattr(s, "mail_listener", None)
    if ml is not None and ml.password_keychain is not None:
        items.append((ml.password_keychain.service, ml.password_keychain.account))
    off = getattr(getattr(s, "backup", None), "offsite", None)
    for k in (getattr(off, "recipient_keychain", None), getattr(off, "identity_keychain", None)):
        if k is not None:
            items.append((k.service, k.account))
    target = s.data_dir / FILE_NAME
    copied, failed = migrate_from_keychain(items, path=target)
    print(f"copied {copied} of {len(items)} secret(s) to {target}")
    for f in failed:
        print(f"  failed: {f}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
