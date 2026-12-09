"""The app icon (a "J" on a gradient tile), shared by the macOS app and the dashboard PWA."""

from __future__ import annotations

from pathlib import Path


def draw_icon(size: int = 1024, maskable: bool = False):
    """Rounded-tile icon with transparent corners. `maskable`: full-bleed square with the glyph inside
    the safe zone (the OS applies its own mask)."""
    from PIL import Image, ImageDraw, ImageFont

    top, bottom = (88, 101, 242), (24, 28, 60)
    grad = Image.new("RGB", (size, size))
    px = grad.load()
    for y in range(size):
        t = y / (size - 1)
        c = tuple(round(a + (b - a) * t) for a, b in zip(top, bottom, strict=True))
        for x in range(size):
            px[x, y] = c
    if maskable:
        img = grad.convert("RGBA")
        glyph = 0.62 * 0.62  # keep the glyph well inside the central 80% safe zone
    else:
        mask = Image.new("L", (size, size), 0)
        ImageDraw.Draw(mask).rounded_rectangle(
            (size * 0.05, size * 0.05, size * 0.95, size * 0.95), radius=size * 0.22, fill=255
        )
        img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        img.paste(grad, (0, 0), mask)
        glyph = 0.62
    d = ImageDraw.Draw(img)
    font = None
    for cand in ("/System/Library/Fonts/Helvetica.ttc", "/System/Library/Fonts/SFNS.ttf"):
        try:
            font = ImageFont.truetype(cand, int(size * glyph))
            break
        except OSError:
            continue
    font = font or ImageFont.load_default(int(size * glyph))
    try:
        font.set_variation_by_name("Bold")
    except Exception:  # noqa: BLE001 - not a variable font
        pass
    d.text((size / 2, size * 0.52), "J", font=font, fill=(255, 255, 255, 255), anchor="mm")
    return img


def write_pwa_icons(dest: Path) -> list[Path]:
    """icon-192.png, icon-512.png, icon-512-maskable.png and a 180px apple-touch-icon."""
    dest.mkdir(parents=True, exist_ok=True)
    big, mask = draw_icon(1024), draw_icon(1024, maskable=True)
    out = []
    for name, img, px in (
        ("icon-192.png", big, 192),
        ("icon-512.png", big, 512),
        ("icon-512-maskable.png", mask, 512),
        ("apple-touch-icon.png", mask, 180),
    ):
        path = dest / name
        img.resize((px, px)).save(path)
        out.append(path)
    return out


if __name__ == "__main__":
    for p in write_pwa_icons(Path(__file__).parent / "dashboard" / "static" / "icons"):
        print(p)
