"""QR codes for device setup links: PNG bytes (chat attachments) and terminal text (CLI setup tools)."""

from __future__ import annotations

import io

import qrcode
from qrcode.constants import ERROR_CORRECT_M

# (top module dark, bottom module dark) -> half-block character; dark modules are drawn as spaces so the
# code reads correctly on the usual dark terminal background (invert=True for light backgrounds).
_HALF = {(False, False): "█", (False, True): "▀", (True, False): "▄", (True, True): " "}


def _matrix(data: str, border: int = 2) -> list[list[bool]]:
    qr = qrcode.QRCode(error_correction=ERROR_CORRECT_M, border=border)
    qr.add_data(data)
    qr.make(fit=True)
    return qr.get_matrix()


def qr_png(data: str, box_size: int = 8, border: int = 4) -> bytes:
    """PNG image of `data` as a QR code."""
    qr = qrcode.QRCode(error_correction=ERROR_CORRECT_M, box_size=box_size, border=border)
    qr.add_data(data)
    qr.make(fit=True)
    buf = io.BytesIO()
    qr.make_image().save(buf, format="PNG")
    return buf.getvalue()


def qr_text(data: str, invert: bool = False) -> str:
    """`data` as a QR code made of Unicode half blocks (two module rows per text line)."""
    rows = _matrix(data)
    if invert:
        rows = [[not v for v in r] for r in rows]
    if len(rows) % 2:
        rows.append([False] * len(rows[0]))
    lines = []
    for top, bottom in zip(rows[::2], rows[1::2], strict=True):
        lines.append("".join(_HALF[(t, b)] for t, b in zip(top, bottom, strict=True)))
    return "\n".join(lines)
