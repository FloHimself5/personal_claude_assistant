"""What one instance needs, read from its config. Runs as an own process (``python -m ...update.probe`` with
``JARVIS_HOME`` set) and prints one JSON object: loading a config changes process-wide state, and the
updater asks the old and the new code the same question."""

from __future__ import annotations

import json
import sys
from typing import Any

from ...util.osinfo import is_apple_silicon, os_name

FROM_CONFIG = ("voice", "voice-mlx", "wake", "secrets", "speakers")
NOT_FROM_CONFIG = {
    "voice-mac": "the same package is a default dependency on Apple Silicon",
    "desktop": "a window started by hand, not a server feature",
    "dev": "installed by default as a dependency group",
}
"""Extras no config setting asks for (kept when installed). Every extra of pyproject.toml belongs here or
in `needed_extras` (checked in tests/test_instances_update.py)."""


def needed_extras(settings: Any, platform: str = sys.platform, machine: str | None = None) -> dict[str, str]:
    """extra -> the enabled feature that needs it."""
    from ...doctor.platform import secrets_has
    from ...util.secrets import FILE_NAME

    silicon = is_apple_silicon(platform, machine)
    out: dict[str, str] = {}
    media = settings.media
    if media.enabled and (
        media.stt_backend == "faster-whisper" or (media.stt_backend == "auto" and not silicon)
    ):
        out["voice"] = "voice messages (media)"
    if settings.kiosk.wake_word.enabled and os_name(platform) == "linux":
        out["wake"] = "wake word (kiosk.wake_word)"
    if settings.tts.enabled and settings.tts.engine == "qwen3" and silicon:
        out["voice-mlx"] = "spoken replies (tts.engine: qwen3)"
    keys = []
    if settings.mail_listener.enabled:
        keys.append(settings.mail_listener.password_keychain)
    if settings.backup.enabled and (off := settings.backup.offsite) is not None:
        keys += [off.recipient_keychain, off.identity_keychain]
    file = settings.data_dir / FILE_NAME
    if os_name(platform) != "macos" and any(k and not secrets_has(file, k.service, k.account) for k in keys):
        out["secrets"] = "passwords in the system keyring"
    if settings.spotify.enabled and any(s.kind == "ue_ble_wake" for s in settings.spotify.speakers):
        out["speakers"] = "speaker power-on (spotify.speakers)"
    return out


def report(settings: Any) -> dict[str, Any]:
    dash, backup = settings.dashboard, settings.backup
    return {
        "needs": needed_extras(settings),
        "data_dir": str(settings.data_dir),
        "registry": str(settings.delegation.registry),
        "log_dir": str(settings.logging.dir),
        "port": dash.port if dash.enabled else 0,
        # without the start check line in the log the updater falls back to the port and the service state
        "start_check": bool(
            backup.enabled and backup.smoke_test and settings.logging.level in ("DEBUG", "INFO")
        ),
        "start_check_delay": float(backup.smoke_delay_seconds),
    }


def _reason(e: Exception) -> str:
    """Field names and rule names of a config error, never the values."""
    errors = getattr(e, "errors", None)
    if callable(errors):
        found = [f"{'.'.join(str(p) for p in x['loc'])} ({x['type']})" for x in errors()[:3]]
        return "config not accepted: " + ", ".join(found)
    return f"{type(e).__name__}: {str(e)[:200]}"


def main() -> int:
    from ...config import load_settings
    from ..home import active_home

    home = active_home()
    if home is None or not home.is_dir():
        print("JARVIS_HOME is not an instance folder", file=sys.stderr)
        return 2
    try:
        out = report(load_settings())
    except Exception as e:  # noqa: BLE001 - reported to the updater, which stops or rolls back
        print(_reason(e), file=sys.stderr)
        return 1
    print(json.dumps(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
