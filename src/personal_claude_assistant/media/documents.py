"""Turn photos and PDFs into what the model can read: image content blocks and text."""

from __future__ import annotations

import base64
import io
import logging
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps

log = logging.getLogger(__name__)

MAX_EDGE = 1568
"""Longer images are downscaled (the model would do it anyway; saves tokens and upload size)."""
MAX_IMAGE_BYTES = 3_700_000
"""Stays under the 5 MB limit for base64-encoded images."""


def _encode(img: Image.Image, prefer_png: bool) -> tuple[bytes, str]:
    if prefer_png:
        buf = io.BytesIO()
        img.save(buf, "PNG", optimize=True)
        if buf.tell() <= MAX_IMAGE_BYTES:
            return buf.getvalue(), "image/png"
    rgb = img.convert("RGB")
    for quality in (85, 70, 50):
        buf = io.BytesIO()
        rgb.save(buf, "JPEG", quality=quality)
        if buf.tell() <= MAX_IMAGE_BYTES:
            break
    return buf.getvalue(), "image/jpeg"


def image_to_block(img: Image.Image, prefer_png: bool = False) -> dict[str, Any]:
    """An Anthropic `image` content block (base64), upright and at most MAX_EDGE px on the long side."""
    img = ImageOps.exif_transpose(img) or img
    img.thumbnail((MAX_EDGE, MAX_EDGE))
    if img.mode not in ("RGB", "RGBA", "L", "LA"):
        img = img.convert("RGBA" if "A" in img.getbands() else "RGB")
    data, media_type = _encode(img, prefer_png)
    return {
        "type": "image",
        "source": {"type": "base64", "media_type": media_type, "data": base64.b64encode(data).decode()},
    }


def image_block(path: Path) -> dict[str, Any]:
    """Image file -> content block. Raises on unreadable images."""
    with Image.open(path) as img:
        img.load()
        return image_to_block(img, prefer_png=img.format == "PNG")


def pdf_text(path: Path, max_chars: int = 30_000) -> str:
    """Extracted text of a PDF (empty for scans); truncated to `max_chars`."""
    from pypdf import PdfReader

    reader = PdfReader(path)
    parts: list[str] = []
    total = 0
    for i, page in enumerate(reader.pages, 1):
        text = (page.extract_text() or "").strip()
        if text:
            parts.append(f"[page {i}]\n{text}")
            total += len(text)
        if total >= max_chars:
            break
    out = "\n\n".join(parts)
    return out if len(out) <= max_chars else out[:max_chars] + "\n[… truncated]"


def pdf_scan_images(path: Path, max_pages: int = 3) -> list[dict[str, Any]]:
    """For scanned PDFs: the largest embedded image of each of the first pages, as image blocks."""
    from pypdf import PdfReader

    blocks: list[dict[str, Any]] = []
    for page in PdfReader(path).pages[:max_pages]:
        try:
            images = [im.image for im in page.images if im.image is not None]
        except Exception:
            log.warning("could not extract images from %s", path.name)
            continue
        if images:
            biggest = max(images, key=lambda im: im.width * im.height)
            blocks.append(image_to_block(biggest))
    return blocks
