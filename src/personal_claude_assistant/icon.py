"""The app logo ("Pulse orb": a glowing dot with signal arcs on a dark radial gradient).

Shared by the macOS app, the dashboard PWA/favicon and the Discord avatar. Everything is drawn with
Pillow at 4x supersampling and downscaled with LANCZOS.
"""

from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageDraw

BG_CENTER, BG_EDGE = (0x16, 0x32, 0x4A), (0x0A, 0x16, 0x24)
ACCENT = (0x3E, 0xE0, 0xC5)
SS = 4  # supersampling factor
# (radius, stroke width, opacity) in the 100-unit design space; arcs span +-45 degrees
ARCS = ((20, 5, 1.0), (34, 4, 0.5))
DOT_R = 9
SMALL = 64  # at or below this size strokes get thicker so the logo stays legible


def _art(px: int, scale: float = 1.0) -> Image.Image:
    """Full-bleed square RGBA logo, `px` wide; the artwork is scaled by `scale` about the center."""
    s = px * SS
    k = s / 100 * scale  # design units -> pixels
    boost = 1.4 if px <= SMALL else 1.0
    # radial gradient: centre (50, 45), radius 70 units
    grad = Image.radial_gradient("L").resize((round(140 * s / 100),) * 2, Image.BILINEAR)
    mask = Image.new("L", (s, s), 255)
    mask.paste(grad, (round(s * 0.5 - grad.width / 2), round(s * 0.45 - grad.height / 2)))
    img = Image.composite(
        Image.new("RGBA", (s, s), (*BG_EDGE, 255)), Image.new("RGBA", (s, s), (*BG_CENTER, 255)), mask
    )

    def pt(v: float) -> float:
        return s / 2 + (v - 50) * k

    for radius, width, opacity in ARCS:
        r, w = radius * k, width * boost * k
        layer = Image.new("RGBA", (s, s), (0, 0, 0, 0))
        d = ImageDraw.Draw(layer)
        box = (s / 2 - r - w / 2, s / 2 - r - w / 2, s / 2 + r + w / 2, s / 2 + r + w / 2)
        for start, end in ((135, 225), (-45, 45)):
            d.arc(box, start, end, fill=(*ACCENT, 255), width=round(w))
        for ang in (135, 225, -45, 45):  # round caps
            cx = s / 2 + r * math.cos(math.radians(ang))
            cy = s / 2 + r * math.sin(math.radians(ang))
            d.ellipse((cx - w / 2, cy - w / 2, cx + w / 2, cy + w / 2), fill=(*ACCENT, 255))
        if opacity < 1:
            layer.putalpha(layer.getchannel("A").point(lambda a, o=opacity: round(a * o)))
        img.alpha_composite(layer)
    dr = DOT_R * (1.15 if px <= SMALL else 1.0) * k
    ImageDraw.Draw(img).ellipse((pt(50) - dr, pt(50) - dr, pt(50) + dr, pt(50) + dr), fill=(*ACCENT, 255))
    return img.resize((px, px), Image.LANCZOS)


def draw_logo(size: int = 512) -> Image.Image:
    """Full-bleed square logo (PWA "any" icons, favicon, Discord avatar)."""
    return _art(size)


def draw_icon(size: int = 1024, maskable: bool = False) -> Image.Image:
    """macOS app icon: rounded tile with transparent corners. `maskable`: full-bleed square with the
    artwork scaled to 80% (inside the safe zone; the OS applies its own mask)."""
    if maskable:
        return _art(size, 0.8)
    inset = round(size * 0.05)
    tile = size - 2 * inset
    art = _art(tile)
    mask = Image.new("L", (tile * SS, tile * SS), 0)
    big = tile * SS
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, big - 1, big - 1), radius=big * 0.22, fill=255)
    art.putalpha(mask.resize((tile, tile), Image.LANCZOS))
    out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    out.paste(art, (inset, inset))
    return out


def write_pwa_icons(dest: Path) -> list[Path]:
    """icon-192/512, icon-512-maskable, apple-touch-icon (180), favicon.ico (16/32/48), favicon-32.png."""
    dest.mkdir(parents=True, exist_ok=True)
    out = []
    for name, img in (
        ("icon-192.png", draw_logo(192)),
        ("icon-512.png", draw_logo(512)),
        ("icon-512-maskable.png", draw_icon(512, maskable=True)),
        ("apple-touch-icon.png", draw_icon(180, maskable=True)),
        ("favicon-32.png", draw_logo(32)),
    ):
        img.save(dest / name)
        out.append(dest / name)
    ico = dest / "favicon.ico"
    sizes = [(16, 16), (32, 32), (48, 48)]
    draw_logo(48).save(ico, sizes=sizes, append_images=[draw_logo(16), draw_logo(32)])
    return [*out, ico]


if __name__ == "__main__":
    for p in write_pwa_icons(Path(__file__).parent / "dashboard" / "static" / "icons"):
        print(p)
