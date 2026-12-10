"""Render every app icon from the SVG sources in assets/icons/.

Run:  uv run --with resvg-py --with pillow python scripts/make_icons.py
(resvg-py: pure-wheel SVG renderer, no system cairo needed. macOS only for the .icns step.)
Writes: Android legacy mipmaps, dashboard PWA icons + favicon, Mac .icns, menu-bar template PNGs.
The Android adaptive-icon vectors (res/drawable/ic_launcher_*.xml) are hand-written to match the SVGs.
"""

from __future__ import annotations

import io
import shutil
import subprocess
import tempfile
from pathlib import Path

import resvg_py
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "assets" / "icons"
RES = ROOT / "android" / "app" / "src" / "main" / "res"
STATIC = ROOT / "src" / "personal_claude_assistant" / "dashboard" / "static" / "icons"
DENSITY = {"mdpi": 48, "hdpi": 72, "xhdpi": 96, "xxhdpi": 144, "xxxhdpi": 192}


def render(svg: str, px: int) -> Image.Image:
    data = resvg_py.svg_to_bytes(svg_string=svg, width=px, height=px)
    return Image.open(io.BytesIO(bytes(data))).convert("RGBA")


def source(name: str) -> str:
    return (SRC / f"{name}.svg").read_text()


def maskable(svg: str) -> str:
    """Full-bleed plate (the launcher masks it) with the art pulled into the safe zone."""
    return svg.replace('rx="22"', 'rx="0"').replace("translate(5 5) scale(.9)", "translate(19 19) scale(.62)")


def masked(img: Image.Image, circle: bool) -> Image.Image:
    px = img.width
    mask = Image.new("L", (px * 4, px * 4), 0)
    d = ImageDraw.Draw(mask)
    box = (0, 0, px * 4 - 1, px * 4 - 1)
    d.ellipse(box, fill=255) if circle else d.rounded_rectangle(box, radius=px * 4 * 0.22, fill=255)
    out = img.copy()
    out.putalpha(mask.resize((px, px), Image.LANCZOS))
    return out


def android() -> None:
    for colour, suffix in (("cyan", ""), ("rose", "_rose")):
        svg = maskable(source(f"n02_{colour}"))
        for dens, px in DENSITY.items():
            d = RES / f"mipmap-{dens}"
            d.mkdir(exist_ok=True)
            base = render(svg, px)
            masked(base, circle=False).save(d / f"ic_launcher{suffix}.png")
            masked(base, circle=True).save(d / f"ic_launcher{suffix}_round.png")


def dashboard() -> None:
    svg = source("n02_cyan")
    STATIC.mkdir(parents=True, exist_ok=True)
    render(svg, 192).save(STATIC / "icon-192.png")
    render(svg, 512).save(STATIC / "icon-512.png")
    render(maskable(svg), 512).save(STATIC / "icon-512-maskable.png")
    render(maskable(svg), 180).convert("RGB").save(STATIC / "apple-touch-icon.png")
    render(svg, 32).save(STATIC / "favicon-32.png")
    render(svg, 256).save(STATIC / "favicon.ico", sizes=[(16, 16), (32, 32), (48, 48), (64, 64)])
    shutil.copy(SRC / "n02_cyan.svg", STATIC / "favicon.svg")


def mac() -> None:
    svg = source("n02_mac_glossy")
    render(svg, 1024).save(SRC / "jarvis_1024.png")
    with tempfile.TemporaryDirectory() as tmp:
        iconset = Path(tmp) / "Jarvis.iconset"
        iconset.mkdir()
        for base in (16, 32, 128, 256, 512):
            render(svg, base).save(iconset / f"icon_{base}x{base}.png")
            render(svg, base * 2).save(iconset / f"icon_{base}x{base}@2x.png")
        subprocess.run(["iconutil", "-c", "icns", str(iconset), "-o", str(SRC / "jarvis.icns")], check=True)
    for px, name in ((18, "jarvisMenuTemplate.png"), (36, "jarvisMenuTemplate@2x.png")):
        render(source("n02_mono"), px).save(SRC / name)
    dot = source("n02_mono").replace("</svg>", '<circle cx="19" cy="5" r="4.2" fill="#000"/></svg>')
    for px, name in ((18, "jarvisMenuBusyTemplate.png"), (36, "jarvisMenuBusyTemplate@2x.png")):
        render(dot, px).save(SRC / name)


if __name__ == "__main__":
    android()
    dashboard()
    mac()
