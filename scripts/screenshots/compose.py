#!/usr/bin/env python3
"""Step 3: turn the raw captures in build/screens/raw/ into the README images in docs/images/.

    uv run --with pillow python scripts/screenshots/compose.py

Per-screen images (rounded corners, soft shadow, no bezel, 640 px wide), the hero, the dashboard shot, the
social preview and the demo GIF (gifski + ffmpeg). PNGs are optimised with oxipng/pngquant when installed.
The Inter font (OFL) is downloaded into build/ at run time; a system font is the fallback. Nothing but the
generated images ends up in the repo. Demo data only: every raw capture is from the fictional demo."""

from __future__ import annotations

import shutil
import subprocess
import urllib.request
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "build/screens/raw"
OUT = ROOT / "docs/images"
BUILD = ROOT / "build"
FONT_URL = "https://github.com/google/fonts/raw/main/ofl/inter/Inter%5Bopsz%2Cwght%5D.ttf"
FALLBACKS = ("/System/Library/Fonts/Helvetica.ttc", "/System/Library/Fonts/SFNS.ttf")
ICON = ROOT / "src/personal_claude_assistant/dashboard/static/icons/icon-512.png"
NAVY_TOP, NAVY_BOTTOM = (11, 16, 32), (26, 35, 64)

SCREENS = {  # output name -> raw file
    "app-chat": "chat",
    "app-today": "today",
    "app-home": "home",
    "app-kitchen": "kitchen",
    "app-learn": "learn",
    "app-widgets": "widgets-home",
}


def font(size: int, weight: int = 700) -> ImageFont.FreeTypeFont:
    path = BUILD / "Inter.ttf"
    if not path.exists():
        try:
            BUILD.mkdir(exist_ok=True)
            urllib.request.urlretrieve(FONT_URL, path)
        except OSError:
            path = next((Path(p) for p in FALLBACKS if Path(p).exists()), path)
    try:
        f = ImageFont.truetype(str(path), size)
        try:
            f.set_variation_by_axes([14, weight])  # Inter variable: opsz, wght
        except (OSError, AttributeError, ValueError):
            pass
        return f
    except OSError:
        return ImageFont.load_default(size)


def clean_dock(im: Image.Image, top: int = 1860) -> Image.Image:
    """Home screenshots: paint over the launcher dock/search bar with the wallpaper colour."""
    im = im.convert("RGB")
    w, h = im.size
    if h < top + 100:
        return im
    px = im.load()
    for y in range(top, h):
        # wallpaper colour sampled from the empty strip just above the dock, per row from that strip
        col = px[w - 8, top - 30]
        for x in range(w):
            px[x, y] = col
    return im


def rounded(im: Image.Image, radius: int) -> Image.Image:
    im = im.convert("RGBA")
    mask = Image.new("L", im.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, im.width - 1, im.height - 1), radius, fill=255)
    out = Image.new("RGBA", im.size, (0, 0, 0, 0))
    out.paste(im, (0, 0), mask)
    return out


def with_shadow(card: Image.Image, margin: int, blur: int, dy: int, alpha: int = 150) -> Image.Image:
    """Card on a transparent canvas with a soft drop shadow."""
    canvas = Image.new("RGBA", (card.width + 2 * margin, card.height + 2 * margin), (0, 0, 0, 0))
    shadow = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    a = card.getchannel("A").point(lambda v: v * alpha // 255)
    shadow.paste((0, 0, 0, 255), (margin, margin + dy), a)
    shadow = shadow.filter(ImageFilter.GaussianBlur(blur))
    canvas = Image.alpha_composite(canvas, shadow)
    canvas.alpha_composite(card, (margin, margin))
    return canvas


def phone(src: Path, width: int, radius_pct: float = 0.06, margin: int = 0, blur: int = 14) -> Image.Image:
    im = Image.open(src)
    if "widgets" in src.name:
        im = clean_dock(im)
    im = im.convert("RGB")
    inner = width - 2 * margin
    im = im.resize((inner, round(im.height * inner / im.width)), Image.LANCZOS)
    card = rounded(im, round(inner * radius_pct))
    return with_shadow(card, margin, blur, dy=max(4, blur // 2)) if margin else card


def save_png(img: Image.Image, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, optimize=True)  # fresh save: no metadata carried over
    if shutil.which("oxipng"):
        subprocess.run(["oxipng", "-q", "--strip", "all", "-o", "4", str(path)], check=False)
    if path.stat().st_size > 500_000 and shutil.which("pngquant"):
        subprocess.run(
            ["pngquant", "--quality", "80-95", "--force", "--output", str(path), str(path)], check=False
        )
        if shutil.which("oxipng"):
            subprocess.run(["oxipng", "-q", "--strip", "all", str(path)], check=False)
    print(f"{path.relative_to(ROOT)}  {Image.open(path).size}  {path.stat().st_size // 1024} KB")


def gradient(size: tuple[int, int]) -> Image.Image:
    w, h = size
    base = Image.new("RGB", size)
    px = base.load()
    for y in range(h):
        for x in range(w):
            t = min(1.0, (0.7 * y / h) + (0.3 * x / w))
            px[x, y] = tuple(round(a + (b - a) * t) for a, b in zip(NAVY_TOP, NAVY_BOTTOM, strict=True))
    return base


def per_screen() -> None:
    for name, raw in SCREENS.items():
        src = RAW / f"{raw}.png"
        if src.exists():
            save_png(phone(src, 640, margin=24, blur=14), OUT / f"{name}.png")
    ask = RAW / "widgets-ask.png"
    if ask.exists():
        save_png(phone(ask, 640, margin=24, blur=14), OUT / "app-widgets-ask.png")


def hero() -> None:
    W, H = 1600, 900
    img = gradient((W, H)).convert("RGBA")
    d = ImageDraw.Draw(img)
    if ICON.exists():
        icon = Image.open(ICON).convert("RGBA").resize((56, 56), Image.LANCZOS)
        img.alpha_composite(rounded(icon, 14), (56, 44))
    d.text((126, 72), "Jarvis", font=font(34, 700), fill=(236, 242, 255), anchor="lm")
    d.text((126, 104), "self-hosted personal assistant (demo data)", font=font(16, 500), fill=(139, 158, 199))
    shots = [
        ("app-chat", "chat", "Chat with live cards"),
        ("app-widgets", "widgets-home", "Home screen widgets"),
        ("app-today", "today", "Your day at a glance"),
    ]
    ph_w = 460
    xs = [140, 570, 1000]  # slightly overlapping; the last one is drawn on top
    ys = [210, 250, 150]
    for (_, raw, caption), x, y in zip(shots, xs, ys, strict=True):
        p = phone(RAW / f"{raw}.png", ph_w, margin=36, blur=22)
        p = p.crop((0, 0, p.width, min(p.height, H - y + 36)))  # phones run off the bottom edge
        img.alpha_composite(p, (x - 36, y - 36))
        tw = d.textlength(caption, font=font(24, 600))
        d.text((x + ph_w / 2 - tw / 2, y - 44), caption, font=font(24, 600), fill=(236, 242, 255))
    save_png(img.convert("RGB"), OUT / "hero.png")


def dashboard() -> None:
    src = RAW / "dashboard.png"
    if not src.exists():
        return
    im = Image.open(src).convert("RGB")
    w = 1400
    m = 40
    inner = w - 2 * m
    im = im.resize((inner, round(im.height * inner / im.width)), Image.LANCZOS)
    card = rounded(im, 18)
    border = Image.new("RGBA", card.size, (0, 0, 0, 0))
    ImageDraw.Draw(border).rounded_rectangle(
        (0, 0, card.width - 1, card.height - 1), 18, outline=(120, 140, 190, 160), width=2
    )
    card = Image.alpha_composite(card, border)
    save_png(with_shadow(card, m, 22, 10), OUT / "dashboard.png")


def social() -> None:
    W, H = 1280, 640
    img = gradient((W, H)).convert("RGBA")
    d = ImageDraw.Draw(img)
    if ICON.exists():
        icon = Image.open(ICON).convert("RGBA").resize((120, 120), Image.LANCZOS)
        img.alpha_composite(rounded(icon, 28), (80, 90))
    d.text((80, 270), "Jarvis", font=font(96, 800), fill=(236, 242, 255), anchor="lm")
    d.text((80, 350), "A self-hosted, privacy-first personal", font=font(34, 500), fill=(190, 203, 232))
    d.text((80, 398), "assistant built on the Claude Agent SDK", font=font(34, 500), fill=(190, 203, 232))
    d.text((80, 560), "with a native Android companion app", font=font(24, 500), fill=(139, 158, 199))
    for raw, x, y in (("chat", 800, 70), ("today", 1010, 150)):
        p = phone(RAW / f"{raw}.png", 250, margin=30, blur=18)
        img.alpha_composite(p.crop((0, 0, p.width, H - y + 30)), (x - 30, y - 30))
    save_png(img.convert("RGB"), OUT / "social-preview.png")


def gif() -> None:
    mp4 = RAW / "demo.mp4"
    if not mp4.exists() or not shutil.which("ffmpeg") or not shutil.which("gifski"):
        print("skip demo.gif (needs build/screens/raw/demo.mp4, ffmpeg and gifski)")
        return
    frames = BUILD / "gif-frames"
    shutil.rmtree(frames, ignore_errors=True)
    frames.mkdir(parents=True)
    subprocess.run(
        ["ffmpeg", "-v", "error", "-ss", "1.6", "-t", "11", "-i", str(mp4),
         "-vf", "setpts=PTS/1.4,fps=14,scale=640:-1:flags=lanczos", str(frames / "f%04d.png")],
        check=True,
    )  # fmt: skip
    out = OUT / "demo.gif"
    for quality in (90, 80, 70):
        subprocess.run(
            ["gifski", "--quiet", "--fps", "14", "--width", "640", "--quality", str(quality), "-o", str(out),
             *sorted(map(str, frames.glob("f*.png")))],
            check=True,
        )  # fmt: skip
        if out.stat().st_size < 5_000_000:
            break
    print(f"{out.relative_to(ROOT)}  {out.stat().st_size // 1024} KB (quality {quality})")


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    per_screen()
    hero()
    dashboard()
    social()
    gif()


if __name__ == "__main__":
    main()
