"""Guest Wi-Fi QR for the kiosk (`kiosk.guest_wifi`): the standard `WIFI:` payload and an inline SVG code."""

from __future__ import annotations

from typing import Any

from ..config import GuestWifiConfig
from ..util.qr import _matrix

_SPECIAL = '\\;,:"'


def _esc(text: str) -> str:
    return "".join("\\" + ch if ch in _SPECIAL else ch for ch in text)


def wifi_payload(cfg: GuestWifiConfig) -> str:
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


def wifi_info(cfg: GuestWifiConfig) -> dict[str, Any]:
    payload = wifi_payload(cfg)
    return {
        "ssid": cfg.ssid,
        "password": cfg.password,
        "security": cfg.security,
        "hidden": cfg.hidden,
        "payload": payload,
        "qr_svg": qr_svg(payload),
    }
