"""Doctor check "Platform": which OS this runs on, which configured features are macOS-only and therefore
inactive here, and which helper tools/packages are missing for the enabled ones (docs/platforms.md)."""

from __future__ import annotations

import shutil
import sys
from collections.abc import Callable
from datetime import UTC, datetime, timedelta, tzinfo
from importlib.util import find_spec
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from ..util import secrets
from ..util.osinfo import in_container, is_apple_silicon, os_name
from .checks import Check

DOCS_HINT = "see docs/platforms.md"


def _has_module(name: str) -> bool:
    try:
        return find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def secrets_has(path: Path, service: str, account: str) -> bool:
    try:
        return bool(secrets.get(service, account, backend="file", path=path))
    except secrets.SecretError:
        return False


def _offset(dt: datetime) -> str:
    minutes = int((dt.utcoffset() or timedelta()).total_seconds() // 60)
    sign = "-" if minutes < 0 else "+"
    return f"UTC{sign}{abs(minutes) // 60:02d}:{abs(minutes) % 60:02d}"


def clock_mismatch(
    zone: str | None, now: datetime | None = None, machine: tzinfo | None = None
) -> str | None:
    """A problem text when ``routines.timezone`` is set and this machine's own time zone is at another
    UTC offset right now (a fresh Raspberry Pi or server image is often on UTC). Much of the app reads
    the machine's local time, so the two must agree. ``machine=None``: the system's zone."""
    if not zone:
        return None
    try:
        want = ZoneInfo(zone)
    except (ZoneInfoNotFoundError, ValueError):
        return None
    now = now or datetime.now(UTC)
    local = now.astimezone(machine)
    if now.astimezone(want).utcoffset() == local.utcoffset():
        return None
    return (
        f"this machine's clock is on {_offset(local)} but routines.timezone is {zone} "
        f"({_offset(now.astimezone(want))}): set the machine's time zone "
        f"(Linux: `sudo timedatectl set-timezone {zone}`, Docker: `TZ={zone}`)"
    )


def linux_service_notes(
    unit_dir: Path | None = None, run: Callable[..., Any] | None = None, linger: bool | None = None
) -> list[str]:
    """Notes when systemd user units of this app exist but linger is off or a unit is not enabled."""
    import os
    import subprocess

    from ..instances.systemd import _default_unit_dir, linger_enabled

    udir = unit_dir or _default_unit_dir()
    units = sorted(p.name for p in udir.glob("personal-claude-assistant*.service")) if udir.is_dir() else []
    if not units:
        return []
    run = run or subprocess.run
    notes: list[str] = []
    if (linger if linger is not None else linger_enabled(run=run)) is False:
        notes.append(f"systemd linger is off: run `loginctl enable-linger {os.environ.get('USER', '$USER')}`")
    for u in units:
        try:
            r = run(["systemctl", "--user", "is-enabled", u], capture_output=True, text=True)
        except OSError:
            break
        if r.returncode:
            notes.append(f"{u} is not enabled: `systemctl --user enable {u}`")
    return notes


def platform_report(
    settings: Any,
    *,
    platform: str = sys.platform,
    apple_silicon: bool | None = None,
    container: bool | None = None,
    which: Callable[[str], str | None] = shutil.which,
    has_module: Callable[[str], bool] = _has_module,
    exists: Callable[[Path], bool] = Path.exists,
    now: datetime | None = None,
    machine_tz: tzinfo | None = None,
    service_notes: Callable[[], list[str]] = linux_service_notes,
) -> tuple[str, list[str], list[str]]:
    """``(where, inactive, problems)``: ``inactive`` are configured macOS-only features that switch
    themselves off here; ``problems`` are enabled features that can't work until something is installed."""
    name = os_name(platform)
    container = in_container() if container is None else container
    silicon = is_apple_silicon(platform) if apple_silicon is None else apple_silicon
    where = f"{name} (container)" if container else name
    inactive: list[str] = []
    problems: list[str] = []
    mac = name == "macos"

    sp = getattr(settings, "spotify", None)
    if not mac and sp is not None and getattr(sp, "enabled", False) and getattr(sp, "speakers", None):
        if name != "linux":
            inactive.append("Bluetooth speakers (macOS/Linux only)")
        elif container:
            inactive.append("Bluetooth speakers (no Bluetooth in the container)")
        elif which("bluetoothctl") is None:
            problems.append("Bluetooth speakers need bluetoothctl (install BlueZ: `apt install bluez`)")
    if not mac and getattr(getattr(settings, "library", None), "finder_link", None) is not None:
        inactive.append("library Finder link/open buttons (macOS only)")
    lib = getattr(settings, "library", None)
    if not mac and lib is not None and getattr(lib, "enabled", False) and which("pdftoppm") is None:
        # macOS falls back to QuickLook; scans (an embedded image) need neither
        inactive.append("library thumbnails of text PDFs (no pdftoppm: install poppler-utils)")
    dbg = getattr(settings, "debugger", None)
    if container and dbg is not None and getattr(dbg, "enabled", False):
        inactive.append("debugger self-fixes (no git checkout or service manager in the container)")
    elif name not in ("macos", "linux", "windows") and dbg is not None and getattr(dbg, "enabled", False):
        inactive.append("debugger restart after an applied fix (no service manager here: restart by hand)")
    cc = getattr(settings, "connectivity", None)
    if cc is not None and getattr(cc, "enabled", False):
        if name == "windows":
            inactive.append("Tailscale watchdog (macOS/Linux only)")
        elif (
            not exists(Path(cc.tailscale_cli))
            and which("tailscale") is None
            and not exists(Path.home() / ".local" / "bin" / "tailscale")
        ):
            inactive.append("Tailscale watchdog (CLI not found)")
    if name == "windows" and getattr(getattr(settings, "security", None), "enabled", False):
        inactive.append("security check: file permission checks (Windows keeps access rules in ACLs)")

    sec = getattr(settings, "secrets", None)
    sec_backend = secrets.resolve_backend(getattr(sec, "backend", "auto"), platform)
    sec_file = getattr(settings, "data_dir", Path(".")) / secrets.FILE_NAME
    if name == "linux" and sec_backend == "file" and (msg := secrets.file_problem(sec_file)):
        problems.append(msg)

    ml = getattr(settings, "mail_listener", None)
    if ml is not None and getattr(ml, "enabled", False):
        if not mac and ml.password_keychain is not None and not has_module("keyring"):
            if not secrets_has(sec_file, ml.password_keychain.service, ml.password_keychain.account):
                problems.append(
                    f"mail password_keychain: not in the secrets file {sec_file.name} "
                    "(`python -m personal_claude_assistant.util.secrets` on the Mac), keyring "
                    "(`uv sync --extra secrets`) or password_env"
                )
        if ml.imap_via == "system_python" and which(ml.system_python) is None:
            problems.append(f"mail imap_via system_python: {ml.system_python} not found")

    bk = getattr(settings, "backup", None)
    off = getattr(bk, "offsite", None)
    if off is not None and getattr(bk, "enabled", False):
        if which("age") is None:
            problems.append("off-machine backup needs the age tool (brew/apt `age`, winget FiloSottile.age)")
        if not mac and (off.recipient_keychain or off.identity_keychain) and not has_module("keyring"):
            missing = [
                k
                for k in (off.recipient_keychain, off.identity_keychain)
                if k and not secrets_has(sec_file, k.service, k.account)
            ]
            if missing:
                problems.append(
                    "off-machine backup *_keychain: not in the secrets file, or keyring "
                    "(`uv sync --extra secrets`)"
                )

    media = getattr(settings, "media", None)
    if media is not None and getattr(media, "enabled", False):
        backend = media.stt_backend
        if backend == "auto":
            backend = "mlx" if silicon else "faster-whisper"
        if backend == "mlx" and not silicon:
            problems.append("voice memos: stt_backend mlx needs Apple Silicon (use auto or faster-whisper)")
        elif backend == "mlx" and not has_module("mlx_whisper"):
            problems.append("voice memos: mlx-whisper is not installed (`uv sync`)")
        elif backend == "mlx" and which("ffmpeg") is None:
            problems.append("voice memos: ffmpeg is not installed")
        elif backend == "faster-whisper" and not has_module("faster_whisper"):
            problems.append("voice memos: faster-whisper is not installed (`uv sync --extra voice`)")
    ww = getattr(getattr(settings, "kiosk", None), "wake_word", None)
    if name == "linux" and ww is not None and getattr(ww, "enabled", False):
        if which(ww.command[0]) is None:
            problems.append(f"kiosk wake word: the capture command {ww.command[0]!r} is not installed")
        elif not has_module("openwakeword"):
            problems.append("kiosk wake word: openwakeword is not installed (`uv sync --extra wake`)")
    tts = getattr(settings, "tts", None)
    if tts is not None and getattr(tts, "enabled", False):
        if which("ffmpeg") is None:
            inactive.append("Opus spoken replies (no ffmpeg: WAV instead)")
        if getattr(tts, "engine", "piper") == "qwen3":
            if not silicon:
                inactive.append("Qwen3 voice (Apple Silicon only: Piper speaks instead)")
            elif not has_module("mlx_audio"):
                inactive.append(
                    "Qwen3 voice (mlx-audio missing, `uv sync --extra voice-mlx`: Piper speaks instead)"
                )
    if name == "linux" and not container:
        inactive.extend(service_notes())
    zone = getattr(getattr(settings, "routines", None), "timezone", None)
    if clock := clock_mismatch(zone, now, machine_tz):
        problems.append(clock)
    return where, inactive, problems


async def check_platform(settings: Any, **kw: Any) -> Check:
    """Fails only when an enabled feature can't work here; inactive macOS-only features are just listed."""
    where, inactive, problems = platform_report(settings, **kw)
    if problems:
        return Check("Platform", False, f"{where}: " + "; ".join(problems), DOCS_HINT)
    plat = kw.get("platform", sys.platform)
    if os_name(plat) == "linux":
        sec = getattr(settings, "secrets", None)
        where += f"; secrets: {secrets.resolve_backend(getattr(sec, 'backend', 'auto'), plat)}"
    detail = where + (f"; inactive here: {', '.join(inactive)}" if inactive else "")
    return Check("Platform", True, detail)
