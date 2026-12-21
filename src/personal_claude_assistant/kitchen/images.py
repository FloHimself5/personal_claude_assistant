"""Recipe dish photos: downscale + re-encode with Pillow (drops EXIF, incl. GPS) into a full and a thumb JPEG.
Only the finished-dish photo the user sets in the app; recipe import never stores images."""

from __future__ import annotations

import io

from PIL import Image, ImageOps, UnidentifiedImageError

MAX_UPLOAD_BYTES = 15 * 1024 * 1024
FULL_EDGE = 1280
THUMB_EDGE = 320
QUALITY = 80
_FORMATS = {"JPEG", "PNG", "WEBP", "HEIF", "GIF", "BMP"}
Image.MAX_IMAGE_PIXELS = 60_000_000  # decompression-bomb guard (raises above 2x this)


def _jpeg(img: Image.Image, edge: int) -> bytes:
    im = img.copy()
    im.thumbnail((edge, edge), Image.Resampling.LANCZOS)
    out = io.BytesIO()
    im.save(out, "JPEG", quality=QUALITY, optimize=True)  # no exif= : metadata is not written
    return out.getvalue()


def process(blob: bytes) -> tuple[bytes, bytes]:
    """(full, thumb) JPEG bytes; ValueError when the blob is not a supported image."""
    try:
        with Image.open(io.BytesIO(blob)) as src:
            if src.format not in _FORMATS:
                raise ValueError("send a JPEG, PNG or WebP image")
            src.load()
            img = ImageOps.exif_transpose(src)  # bake the rotation in before EXIF is dropped
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError):
        raise ValueError("send a JPEG, PNG or WebP image") from None
    if img.mode not in ("RGB", "L"):
        bg = Image.new("RGB", img.size, (255, 255, 255))
        rgba = img.convert("RGBA")
        bg.paste(rgba, mask=rgba.getchannel("A"))
        img = bg
    return _jpeg(img, FULL_EDGE), _jpeg(img, THUMB_EDGE)
