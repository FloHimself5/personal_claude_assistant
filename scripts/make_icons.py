"""Render every app icon from the SVG sources in assets/icons/.

Run:  uv run --with resvg-py --with pillow python scripts/make_icons.py
(resvg-py: pure-wheel SVG renderer, no system cairo needed. macOS only for the .icns step.)
Writes: Android legacy mipmaps, dashboard PWA icons + favicon, Mac .icns, menu-bar template PNGs.
Also (re)writes the D09 "Breath" SVG sources and the Android vector drawables from the geometry below
(the fading trail is N stepped-alpha arc segments, since vector drawables have no per-segment fade).
"""

# ruff: noqa: E501  (SVG/XML template strings)

from __future__ import annotations

import io
import math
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

PAL = {
    "cyan": dict(c="4cc9f0", hi="d4f8ff", lo="135a78", a="16384f", b="04080d"),
    "rose": dict(c="e879a6", hi="ffe3ef", lo="7a2a50", a="3d1b2f", b="0a0508"),
}
A0, A1, SEGS, R, SW = -12, 272, 48, 32, 7  # arc in a 100-unit box, centre 50,50
DOT = (70.6, 25.5, 8)  # head orb, floats ahead of the arc head across the gap


def _pt(cx: float, cy: float, r: float, deg: float) -> tuple[float, float]:
    return cx + r * math.cos(math.radians(deg)), cy + r * math.sin(math.radians(deg))


def _arc(cx: float, cy: float, r: float, a0: float, a1: float) -> str:
    (x0, y0), (x1, y1) = _pt(cx, cy, r, a0), _pt(cx, cy, r, a1)
    return f"M{x0:.2f} {y0:.2f}A{r} {r} 0 {1 if a1 - a0 > 180 else 0} 1 {x1:.2f} {y1:.2f}"


def _segments() -> list[tuple[float, float, float, bool]]:
    d = (A1 - A0) / SEGS
    return [
        (A0 + i * d, A0 + (i + 1) * d + 0.15, 0.1 + 0.9 * (i / (SEGS - 1)) ** 1.35, i > SEGS - 8)
        for i in range(SEGS)
    ]


def art_svg(P: dict, uid: str = "") -> str:
    """The D09 artwork in a 100-unit box (gradient ids: orb{uid}, blur{uid})."""
    out = [
        f'<circle cx="50" cy="50" r="{R}" fill="none" stroke="#{P["c"]}" stroke-width="{SW}" opacity=".08"/>'
    ]
    for a0, a1, op, hi in _segments():
        col = P["hi"] if hi else P["c"]
        out.append(
            f'<path d="{_arc(50, 50, R, a0, a1)}" fill="none" stroke="#{col}" stroke-width="{SW}" opacity="{op:.2f}"/>'
        )
    x, y, r = DOT
    out.append(
        f'<circle cx="{x}" cy="{y + 2}" r="{r * 1.1:.1f}" fill="#{P["c"]}" opacity=".7" filter="url(#blur{uid})"/>'
    )
    out.append(f'<circle cx="{x}" cy="{y}" r="{r}" fill="url(#orb{uid})"/>')
    return "\n".join(out)


def _defs(P: dict, uid: str = "") -> str:
    return (
        f'<radialGradient id="orb{uid}" cx=".35" cy=".3" r=".8"><stop offset="0" stop-color="#{P["hi"]}"/>'
        f'<stop offset=".45" stop-color="#{P["c"]}"/><stop offset="1" stop-color="#{P["lo"]}"/></radialGradient>\n'
        f'<radialGradient id="plate" cx=".5" cy=".28" r=".95"><stop offset="0" stop-color="#{P["a"]}"/>'
        f'<stop offset="1" stop-color="#{P["b"]}"/></radialGradient>\n'
        f'<filter id="blur{uid}" x="-60%" y="-60%" width="220%" height="220%"><feGaussianBlur stdDeviation="3.6"/></filter>'
    )


def mono_svg(closed: bool = False) -> str:
    path = (
        '<circle cx="12" cy="12" r="8.5" fill="none" stroke="#000" stroke-width="2.4"/>'
        if closed
        else f'<path d="{_arc(12, 12, 8.5, A0, A1)}" fill="none" stroke="#000" stroke-width="2.4" stroke-linecap="round"/>'
    )
    x, y = _pt(12, 12, 8.5, -50)
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" width="24" height="24">\n'
        f'{path}\n<circle cx="{x:.2f}" cy="{y:.2f}" r="{3.3 if closed else 2.9}" fill="#000"/>\n</svg>\n'
    )


def write_sources() -> None:
    for name, P in PAL.items():
        (SRC / f"d09_{name}.svg").write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100" width="1024" height="1024">\n'
            f"<defs>\n{_defs(P)}\n</defs>\n"
            '<rect id="plate-bg" width="100" height="100" rx="22" fill="url(#plate)"/>\n'
            f'<g id="art" transform="translate(5 5) scale(.9)">\n{art_svg(P)}\n</g>\n</svg>\n',
            encoding="utf-8",
        )
    P = PAL["cyan"]
    (SRC / "d09_mac.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1024 1024" width="1024" height="1024">\n'
        f"<defs>\n{_defs(P)}\n"
        '<filter id="shadow" x="-20%" y="-20%" width="140%" height="150%"><feDropShadow dx="0" dy="16" stdDeviation="14" flood-color="#000" flood-opacity=".5"/></filter>\n'
        '<linearGradient id="sheen" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#fff" stop-opacity=".26"/><stop offset=".55" stop-color="#fff" stop-opacity="0"/><stop offset="1" stop-color="#000" stop-opacity=".22"/></linearGradient>\n'
        '<linearGradient id="gloss" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#fff" stop-opacity=".42"/><stop offset="1" stop-color="#fff" stop-opacity=".03"/></linearGradient>\n'
        '<clipPath id="clip"><rect x="100" y="100" width="824" height="824" rx="185"/></clipPath>\n</defs>\n'
        '<rect x="100" y="100" width="824" height="824" rx="185" fill="url(#plate)" filter="url(#shadow)"/>\n'
        '<g clip-path="url(#clip)">\n<rect x="100" y="100" width="824" height="824" fill="url(#sheen)"/>\n'
        '<path d="M100 290a190 190 0 0 1 190-190h444a190 190 0 0 1 190 190v90c-210 100-614 100-824 0z" fill="url(#gloss)"/>\n'
        f'<g transform="translate(212 212) scale(6)">\n{art_svg(P)}\n</g>\n</g>\n'
        '<rect x="102" y="102" width="820" height="820" rx="183" fill="none" stroke="#fff" stroke-opacity=".16" stroke-width="4"/>\n</svg>\n',
        encoding="utf-8",
    )
    (SRC / "d09_mono.svg").write_text(mono_svg(), encoding="utf-8")
    (SRC / "d09_mono_busy.svg").write_text(mono_svg(closed=True), encoding="utf-8")


def _argb(hexrgb: str, alpha: float) -> str:
    return f"#{round(alpha * 255):02X}{hexrgb.upper()}"


def write_android_vectors() -> None:
    drawable = RES / "drawable"
    head = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<vector xmlns:android="http://schemas.android.com/apk/res/android" xmlns:aapt="http://schemas.android.com/aapt"\n'
        '    android:width="{w}dp" android:height="{w}dp" android:viewportWidth="{w}" android:viewportHeight="{w}">\n'
    )
    k, off = 0.8, 54 - 40  # 100-unit art -> 108 viewport; dot edge stays inside the 66dp safe zone
    for name, P in PAL.items():
        suffix = "" if name == "cyan" else "_rose"
        x = [
            head.format(w=108).replace(
                "<vector",
                "<!-- D09 Breath: stepped-alpha trail, glow, orb dot. Inside the 66dp safe zone. -->\n<vector",
                1,
            )
        ]
        x.append(
            f'    <path android:strokeColor="{_argb(P["c"], 0.08)}" android:strokeWidth="{SW * k:.2f}" '
            f'android:pathData="{_ring(54, 54, R * k)}" />\n'
        )
        for a0, a1, op, hi in _segments():
            col = P["hi"] if hi else P["c"]
            seg = _arc_tf(a0, a1, k, off)
            x.append(
                f'    <path android:strokeColor="{_argb(col, op)}" android:strokeWidth="{SW * k:.2f}" android:pathData="{seg}" />\n'
            )
        dx, dy, dr = DOT[0] * k + off, DOT[1] * k + off, DOT[2] * k
        x.append(
            f'    <path android:pathData="{_ring(dx, dy + 1.6, dr * 2.0)}">\n        <aapt:attr name="android:fillColor">\n'
            f'            <gradient android:type="radial" android:centerX="{dx:.2f}" android:centerY="{dy + 1.6:.2f}" android:gradientRadius="{dr * 2.0:.2f}"\n'
            f'                android:startColor="{_argb(P["c"], 0.7)}" android:endColor="{_argb(P["c"], 0)}"/>\n        </aapt:attr>\n    </path>\n'
            f'    <path android:pathData="{_ring(dx, dy, dr)}">\n        <aapt:attr name="android:fillColor">\n'
            f'            <gradient android:type="radial" android:centerX="{dx - dr * 0.3:.2f}" android:centerY="{dy - dr * 0.4:.2f}" android:gradientRadius="{dr * 1.6:.2f}"\n'
            f'                android:startColor="#FF{P["hi"].upper()}" android:centerColor="#FF{P["c"].upper()}" android:endColor="#FF{P["lo"].upper()}"/>\n'
            "        </aapt:attr>\n    </path>\n</vector>\n"
        )
        (drawable / f"ic_launcher{suffix}_foreground.xml").write_text("".join(x), encoding="utf-8")
        (drawable / f"ic_launcher{suffix}_background.xml").write_text(
            head.format(w=108).replace("<vector", "<!-- D09 plate: radial navy to near-black -->\n<vector", 1)
            + '    <path android:pathData="M0,0h108v108h-108z">\n        <aapt:attr name="android:fillColor">\n'
            '            <gradient android:type="radial" android:centerX="54" android:centerY="30" android:gradientRadius="103"\n'
            f'                android:startColor="#FF{P["a"].upper()}" android:centerColor="#FF{P["a"].upper()}" android:endColor="#FF{P["b"].upper()}"/>\n'
            "        </aapt:attr>\n    </path>\n</vector>\n",
            encoding="utf-8",
        )

    # monochrome layer + notification glyph: bold arc and dot in white (24-unit mono geometry)
    def mono_xml(w: int, scale: float, cx: float, sw: float, dotr: float) -> str:
        d = _arc(cx, cx, 8.5 * scale, A0, A1)
        px, py = _pt(cx, cx, 8.5 * scale, -50)
        return (
            head.format(w=w)
            + f'    <path android:strokeColor="#FFFFFFFF" android:strokeWidth="{sw}" android:strokeLineCap="round" android:pathData="{d}" />\n'
            + f'    <path android:fillColor="#FFFFFFFF" android:pathData="{_ring(px, py, dotr)}" />\n</vector>\n'
        )

    (drawable / "ic_launcher_monochrome.xml").write_text(mono_xml(108, 2.6, 54, 7.2, 8.4), encoding="utf-8")
    (drawable / "ic_stat_jarvis.xml").write_text(mono_xml(24, 1.0, 12, 2.4, 2.9), encoding="utf-8")
    (drawable / "ic_widget_orb.xml").write_text(
        head.format(w=32).replace('android:width="32dp"', 'android:width="32dp"', 1)
        + "".join(
            f'    <path android:strokeColor="{_argb(P["c"] if not hi else P["hi"], op)}" android:strokeWidth="4.2" '
            f'android:pathData="{_arc_tf(a0, a1, 0.4, 16 - 20, 16)}" />\n'
            for a0, a1, op, hi in _segments()
            for P in (PAL["cyan"],)
        )
        + f'    <path android:pathData="{_ring(16 + 0.4 * (DOT[0] - 50), 16 + 0.4 * (DOT[1] - 50), 3.4)}">\n        <aapt:attr name="android:fillColor">\n'
        f'            <gradient android:type="radial" android:centerX="{16 + 0.4 * (DOT[0] - 50) - 1:.2f}" android:centerY="{16 + 0.4 * (DOT[1] - 50) - 1.3:.2f}" android:gradientRadius="5.4"\n'
        '                android:startColor="#FFD4F8FF" android:centerColor="#FF4CC9F0" android:endColor="#FF135A78" />\n'
        "        </aapt:attr>\n    </path>\n</vector>\n",
        encoding="utf-8",
    )


def _ring(cx: float, cy: float, r: float) -> str:
    return f"M{cx:.2f},{cy:.2f}m{-r:.2f},0a{r:.2f},{r:.2f} 0,1 1,{2 * r:.2f},0a{r:.2f},{r:.2f} 0,1 1,{-2 * r:.2f},0"


def _arc_tf(a0: float, a1: float, k: float, off: float, centre: float | None = None) -> str:
    """Arc of the 100-unit art mapped by x*k+off (or centred on `centre` when given: (x-50)*k+centre)."""
    base = off if centre is None else centre - 50 * k
    (x0, y0), (x1, y1) = _pt(50, 50, R, a0), _pt(50, 50, R, a1)
    f = lambda v: f"{v * k + base:.2f}"  # noqa: E731
    return f"M{f(x0)},{f(y0)}A{R * k:.2f},{R * k:.2f} 0 0,1 {f(x1)},{f(y1)}"


def render(svg: str, px: int) -> Image.Image:
    data = resvg_py.svg_to_bytes(svg_string=svg, width=px, height=px)
    return Image.open(io.BytesIO(bytes(data))).convert("RGBA")


def source(name: str) -> str:
    return (SRC / f"{name}.svg").read_text(encoding="utf-8")


def maskable(svg: str) -> str:
    """Full-bleed plate (the launcher masks it) with the art pulled into the safe zone."""
    return svg.replace('rx="22"', 'rx="0"').replace("translate(5 5) scale(.9)", "translate(14 14) scale(.72)")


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
        svg = maskable(source(f"d09_{colour}"))
        for dens, px in DENSITY.items():
            d = RES / f"mipmap-{dens}"
            d.mkdir(exist_ok=True)
            base = render(svg, px)
            masked(base, circle=False).save(d / f"ic_launcher{suffix}.png")
            masked(base, circle=True).save(d / f"ic_launcher{suffix}_round.png")


def dashboard() -> None:
    svg = source("d09_cyan")
    STATIC.mkdir(parents=True, exist_ok=True)
    render(svg, 192).save(STATIC / "icon-192.png")
    render(svg, 512).save(STATIC / "icon-512.png")
    render(maskable(svg), 512).save(STATIC / "icon-512-maskable.png")
    render(maskable(svg), 180).convert("RGB").save(STATIC / "apple-touch-icon.png")
    render(svg, 32).save(STATIC / "favicon-32.png")
    render(svg, 256).save(STATIC / "favicon.ico", sizes=[(16, 16), (32, 32), (48, 48), (64, 64)])
    shutil.copy(SRC / "d09_cyan.svg", STATIC / "favicon.svg")


def mac() -> None:
    svg = source("d09_mac")
    render(svg, 1024).save(SRC / "jarvis_1024.png")
    with tempfile.TemporaryDirectory() as tmp:
        iconset = Path(tmp) / "Jarvis.iconset"
        iconset.mkdir()
        for base in (16, 32, 128, 256, 512):
            render(svg, base).save(iconset / f"icon_{base}x{base}.png")
            render(svg, base * 2).save(iconset / f"icon_{base}x{base}@2x.png")
        subprocess.run(["iconutil", "-c", "icns", str(iconset), "-o", str(SRC / "jarvis.icns")], check=True)
    for px, name in ((18, "jarvisMenuTemplate.png"), (36, "jarvisMenuTemplate@2x.png")):
        render(source("d09_mono"), px).save(SRC / name)
    for px, name in ((18, "jarvisMenuBusyTemplate.png"), (36, "jarvisMenuBusyTemplate@2x.png")):
        render(source("d09_mono_busy"), px).save(SRC / name)


if __name__ == "__main__":
    write_sources()
    write_android_vectors()
    android()
    dashboard()
    mac()
