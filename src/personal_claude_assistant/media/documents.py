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
METADATA_KEYS = ("exif", "comment", "xmp", "XML:com.adobe.xmp", "photoshop", "icc_profile")
"""What a photo file says besides its pixels (GPS position, device, time, comments, editing history).
Pillow writes some of these back on save when they are still attached to the image (the JPEG comment
today), so they are dropped before encoding."""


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
    for key in METADATA_KEYS:  # only the pixels go to the model
        img.info.pop(key, None)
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


def pdf_pages_text(path: Path) -> str:
    """Full extracted text with `--- page N ---` markers; empty when no page has text (a scan)."""
    from pypdf import PdfReader

    parts: list[str] = []
    has_text = False
    for i, page in enumerate(PdfReader(path).pages, 1):
        try:
            text = (page.extract_text() or "").strip()
        except Exception:
            log.warning("could not extract text from page %d of %s", i, path.name)
            text = ""
        has_text = has_text or bool(text)
        parts.append(f"--- page {i} ---\n{text}")
    return "\n\n".join(parts) + "\n" if has_text else ""


def write_pdf_texts(folder: Path) -> tuple[list[str], list[str]]:
    """Write `<stem>.txt` next to each PDF in `folder` (top level). Returns (converted, scanned) names."""
    converted: list[str] = []
    scanned: list[str] = []
    for pdf in sorted(p for p in folder.iterdir() if p.is_file() and p.suffix.lower() == ".pdf"):
        try:
            text = pdf_pages_text(pdf)
        except Exception:
            log.warning("could not read %s", pdf.name)
            text = ""
        if text:
            pdf.with_suffix(".txt").write_text(text, encoding="utf-8")
            converted.append(pdf.name)
        else:
            scanned.append(pdf.name)
    return converted, scanned


def pdf_reading_note(converted: list[str], scanned: list[str]) -> str:
    """Instructions for an agent whose folder holds PDFs (empty when there are none)."""
    lines: list[str] = []
    if converted:
        lines.append(
            "PDFs have a text copy next to them (same name, .txt, with `--- page N ---` markers): "
            f"{', '.join(converted)}. Read the .txt version and cite its page numbers. Open the PDF itself "
            "only for specific pages when layout or figures matter (Read with the pages parameter, "
            "at most 5 pages at once)."
        )
    if scanned:
        lines.append(
            f"No extractable text (scanned): {', '.join(scanned)}. Read these PDFs only a few pages at a "
            "time (Read with the pages parameter, at most 5 pages at once)."
        )
    return "\n".join(lines)
