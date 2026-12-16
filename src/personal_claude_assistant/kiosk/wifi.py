"""Guest Wi-Fi QR for the kiosk (`kiosk.guest_wifi`): the standard `WIFI:` payload and an inline SVG code."""

from __future__ import annotations

import asyncio
import logging
import shutil
import sys
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from ..config import GuestWifiConfig
from ..util.qr import _matrix

log = logging.getLogger(__name__)

TIMEOUT = 5.0
# argv -> (returncode, stdout)
Runner = Callable[[list[str]], Awaitable[tuple[int, str]]]


@dataclass(frozen=True)
class WifiInfo:
    """A Wi-Fi network to show as QR code (same attributes `wifi_payload` reads from the config)."""

    ssid: str
    password: str
    security: str  # WPA | nopass
    hidden: bool = False

    def __repr__(self) -> str:  # never leak the password through logs or tracebacks
        return f"WifiInfo(ssid={self.ssid!r}, security={self.security!r}, hidden={self.hidden})"


_SPECIAL = '\\;,:"'


def _esc(text: str) -> str:
    return "".join("\\" + ch if ch in _SPECIAL else ch for ch in text)


def wifi_payload(cfg: GuestWifiConfig | WifiInfo) -> str:
    """`WIFI:T:<WPA|WEP|nopass>;S:<ssid>;P:<password>;H:true;;` with the escaping the format needs."""
    parts = [f"T:{cfg.security}", f"S:{_esc(cfg.ssid)}"]
    if cfg.security != "nopass":
        parts.append(f"P:{_esc(cfg.password)}")
    if cfg.hidden:
        parts.append("H:true")
    return "WIFI:" + ";".join(parts) + ";;"


def qr_svg(data: str, border: int = 4) -> str:
    """Self-contained SVG (attributes only: no style, script or reference): dark modules on a white
    background that includes the quiet zone, so it scans on a dark page."""
    rows = _matrix(data, border=border)
    size = len(rows)
    path = "".join(f"M{x} {y}h1v1h-1z" for y, row in enumerate(rows) for x, dark in enumerate(row) if dark)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {size} {size}" '
        f'shape-rendering="crispEdges" role="img" aria-label="Wi-Fi QR code">'
        f'<rect width="{size}" height="{size}" fill="#ffffff"/>'
        f'<path d="{path}" fill="#000000"/></svg>'
    )


def wifi_info(cfg: GuestWifiConfig | WifiInfo) -> dict[str, Any]:
    payload = wifi_payload(cfg)
    return {
        "ssid": cfg.ssid,
        "password": cfg.password,
        "security": cfg.security,
        "hidden": cfg.hidden,
        "payload": payload,
        "qr_svg": qr_svg(payload),
    }


async def _subprocess_runner(argv: list[str]) -> tuple[int, str]:
    proc = await asyncio.create_subprocess_exec(
        *argv,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), TIMEOUT)
    except TimeoutError:
        proc.kill()
        await proc.wait()
        raise
    return proc.returncode or 0, out.decode(errors="replace")


def _split_terse(line: str) -> list[str]:
    """Split one `nmcli -t` line at unescaped colons; `\\:` and `\\\\` are unescaped."""
    fields: list[str] = []
    cur: list[str] = []
    i = 0
    while i < len(line):
        ch = line[i]
        if ch == "\\" and i + 1 < len(line):
            cur.append(line[i + 1])
            i += 2
            continue
        if ch == ":":
            fields.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
        i += 1
    fields.append("".join(cur))
    return fields


def _active_wifi_uuid(out: str) -> str | None:
    for line in out.splitlines():
        f = _split_terse(line)
        if len(f) == 3 and f[2] == "802-11-wireless" and f[1]:
            return f[1]
    return None


async def current_wifi(runner: Runner | None = None) -> WifiInfo | None:
    """The Wi-Fi the host is connected to right now, read from NetworkManager (`nmcli`, Linux only).

    Reading the password works without root from the user's own session (systemd user service). Fixed argv,
    no shell, 5 s timeouts; the password and nmcli output are never logged. Any failure -> None."""
    if not sys.platform.startswith("linux"):
        return None
    run = runner
    if run is None:
        if shutil.which("nmcli") is None:
            return None
        run = _subprocess_runner
    try:
        code, out = await run(["nmcli", "-t", "-f", "NAME,UUID,TYPE", "connection", "show", "--active"])
        uuid = _active_wifi_uuid(out) if code == 0 else None
        if uuid is None:
            return None
        code, out = await run(
            [
                "nmcli",
                "-s",
                "-g",
                "802-11-wireless.ssid,802-11-wireless-security.key-mgmt,"
                "802-11-wireless.hidden,802-11-wireless-security.psk",
                "connection",
                "show",
                "uuid",
                uuid,
            ]
        )
    except (OSError, TimeoutError) as e:
        log.debug("current wifi unavailable: %s", type(e).__name__)
        return None
    if code != 0:
        return None
    lines = (out.split("\n") + ["", "", "", ""])[:4]
    ssid, key_mgmt, hidden, psk = (x.strip("\r") for x in lines)
    if not 1 <= len(ssid) <= 32:
        return None
    is_hidden = hidden.strip().lower() in ("yes", "true")
    if key_mgmt in ("", "none") and not psk:
        return WifiInfo(ssid, "", "nopass", is_hidden)
    if key_mgmt == "none" or not psk:  # WEP (out of scope) or secured network without a readable password
        return None
    if not 8 <= len(psk) <= 63:
        return None
    return WifiInfo(ssid, psk, "WPA", is_hidden)
