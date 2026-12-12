# ruff: noqa: E501  (generated XML/SVG templates read better on one line)
"""Generate the Android orb launcher icons: one adaptive-icon set per accent (stdlib only).

Run:  python3 scripts/make_orb_icons.py [--preview DIR]
Writes res/drawable/ic_orb_<id>_{background,foreground}.xml, ic_orb_monochrome.xml and
res/mipmap-anydpi-v26/ic_orb_<id>[_round].xml. The classic cyan/rose icons are not touched.
A still frame of the chat orb: radial-gradient body, soft glow, faint ring, three orbiting dots.
With --preview it also writes an SVG per accent (render with any SVG tool) for a quick look.
"""

from __future__ import annotations

import colorsys
import math
import sys
from pathlib import Path

RES = Path(__file__).resolve().parents[1] / "android/app/src/main/res"
# id -> hue; mirrors ui/Palettes.kt `Accent`.
ACCENTS = {"blue": 197, "pink": 330, "green": 145, "purple": 270, "orange": 28, "teal": 172}
C = 54.0  # canvas centre (108dp canvas, 66dp safe zone -> radius 33)
RING_R = 25.0
DOTS = [(-60, 3.0, 1.0), (60, 2.4, 0.85), (185, 2.0, 0.7)]  # angle deg, radius, alpha

HEAD = (
    '<?xml version="1.0" encoding="utf-8"?>\n<vector xmlns:android="http://schemas.android.com/apk/res/android" '
    'xmlns:aapt="http://schemas.android.com/aapt"\n    android:width="108dp" android:height="108dp" '
    'android:viewportWidth="108" android:viewportHeight="108">\n'
)


def hexc(h: float, s: float, light: float, a: float = 1.0) -> str:
    r, g, b = colorsys.hls_to_rgb(h / 360, light, s)
    return f"#{round(a * 255):02X}{round(r * 255):02X}{round(g * 255):02X}{round(b * 255):02X}"


def pal(hue: float) -> dict[str, str]:
    return {
        "bg_in": hexc(hue, 0.55, 0.16),
        "bg_out": hexc(hue, 0.40, 0.04),
        "glow": hexc(hue, 0.90, 0.55, 0.38),
        "glow0": hexc(hue, 0.90, 0.55, 0.0),
        "core": hexc(hue, 1.0, 0.92),
        "mid": hexc(hue, 0.90, 0.62),
        "edge": hexc(hue, 0.80, 0.38),
        "ring": hexc(hue, 0.9, 0.7, 0.28),
        "dot": hexc(hue, 1.0, 0.88),
    }


def circle(cx: float, cy: float, r: float) -> str:
    return f"M{cx:.2f},{cy:.2f}m{-r:.2f},0a{r:.2f},{r:.2f} 0,1 1,{2 * r:.2f},0a{r:.2f},{r:.2f} 0,1 1,{-2 * r:.2f},0"


def grad(cx: float, cy: float, r: float, stops: list[tuple[float, str]]) -> str:
    items = "".join(f'<item android:offset="{o}" android:color="{c}"/>' for o, c in stops)
    return (
        f'<aapt:attr name="android:fillColor"><gradient android:type="radial" android:centerX="{cx}" '
        f'android:centerY="{cy}" android:gradientRadius="{r}">{items}</gradient></aapt:attr>'
    )


def dot_pos(deg: float) -> tuple[float, float]:
    return C + RING_R * math.cos(math.radians(deg)), C + RING_R * math.sin(math.radians(deg))


def background(p: dict[str, str]) -> str:
    return (
        HEAD
        + '    <path android:pathData="M0,0h108v108h-108z">'
        + grad(C, 46, 90, [(0, p["bg_in"]), (1, p["bg_out"])])
        + "</path>\n</vector>\n"
    )


def foreground(p: dict[str, str]) -> str:
    out = [
        HEAD,
        "    <!-- orb still frame: glow, ring, body, orbiting dots (inside the 66dp safe zone) -->\n",
    ]
    out.append(
        f'    <path android:pathData="{circle(C, C, 33)}">'
        + grad(C, C, 33, [(0.3, p["glow"]), (1, p["glow0"])])
        + "</path>\n"
    )
    out.append(
        f'    <path android:strokeColor="{p["ring"]}" android:strokeWidth="0.9" android:pathData="{circle(C, C, RING_R)}"/>\n'
    )
    out.append(
        f'    <path android:pathData="{circle(C, C, 15)}">'
        + grad(C - 4, C - 5, 17, [(0, p["core"]), (0.45, p["mid"]), (1, p["edge"])])
        + "</path>\n"
    )
    for deg, r, a in DOTS:
        x, y = dot_pos(deg)
        col = p["dot"][:1] + f"{round(a * 255):02X}" + p["dot"][3:]
        out.append(f'    <path android:fillColor="{col}" android:pathData="{circle(x, y, r)}"/>\n')
    out.append("</vector>\n")
    return "".join(out)


def monochrome() -> str:
    out = [
        HEAD,
        f'    <path android:fillColor="#FFFFFFFF" android:pathData="{circle(C, C, 15)}"/>\n',
        f'    <path android:strokeColor="#80FFFFFF" android:strokeWidth="1.2" android:pathData="{circle(C, C, RING_R)}"/>\n',
    ]
    for deg, r, _ in DOTS:
        x, y = dot_pos(deg)
        out.append(f'    <path android:fillColor="#FFFFFFFF" android:pathData="{circle(x, y, r + 0.6)}"/>\n')
    out.append("</vector>\n")
    return "".join(out)


def adaptive(name: str) -> str:
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n<adaptive-icon xmlns:android="http://schemas.android.com/apk/res/android">\n'
        f'    <background android:drawable="@drawable/ic_orb_{name}_background" />\n'
        f'    <foreground android:drawable="@drawable/ic_orb_{name}_foreground" />\n'
        '    <monochrome android:drawable="@drawable/ic_orb_monochrome" />\n</adaptive-icon>\n'
    )


def svg(p: dict[str, str]) -> str:
    def c(h: str) -> tuple[str, float]:
        return "#" + h[3:], int(h[1:3], 16) / 255

    def stop(o: float, h: str) -> str:
        col, a = c(h)
        return f'<stop offset="{o}" stop-color="{col}" stop-opacity="{a:.2f}"/>'

    s = [
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 108 108" width="432" height="432"><defs>',
        f'<radialGradient id="b" cx="{C}" cy="46" r="90" gradientUnits="userSpaceOnUse">{stop(0, p["bg_in"])}{stop(1, p["bg_out"])}</radialGradient>',
        f'<radialGradient id="g" cx="{C}" cy="{C}" r="33" gradientUnits="userSpaceOnUse">{stop(0.3, p["glow"])}{stop(1, p["glow0"])}</radialGradient>',
        f'<radialGradient id="o" cx="{C - 4}" cy="{C - 5}" r="17" gradientUnits="userSpaceOnUse">{stop(0, p["core"])}{stop(0.45, p["mid"])}{stop(1, p["edge"])}</radialGradient>',
        '</defs><rect width="108" height="108" fill="url(#b)"/>',
        f'<circle cx="{C}" cy="{C}" r="33" fill="url(#g)"/>',
    ]
    col, a = c(p["ring"])
    s.append(
        f'<circle cx="{C}" cy="{C}" r="{RING_R}" fill="none" stroke="{col}" stroke-opacity="{a:.2f}" stroke-width="0.9"/>'
    )
    s.append(f'<circle cx="{C}" cy="{C}" r="15" fill="url(#o)"/>')
    for deg, r, al in DOTS:
        x, y = dot_pos(deg)
        s.append(f'<circle cx="{x:.2f}" cy="{y:.2f}" r="{r}" fill="{c(p["dot"])[0]}" fill-opacity="{al}"/>')
    return "".join(s) + "</svg>"


def main() -> None:
    (RES / "drawable/ic_orb_monochrome.xml").write_text(monochrome(), encoding="utf-8")
    preview = Path(sys.argv[sys.argv.index("--preview") + 1]) if "--preview" in sys.argv else None
    for name, hue in ACCENTS.items():
        p = pal(hue)
        (RES / f"drawable/ic_orb_{name}_background.xml").write_text(background(p), encoding="utf-8")
        (RES / f"drawable/ic_orb_{name}_foreground.xml").write_text(foreground(p), encoding="utf-8")
        for rnd in ("", "_round"):
            (RES / f"mipmap-anydpi-v26/ic_orb_{name}{rnd}.xml").write_text(adaptive(name), encoding="utf-8")
        if preview:
            preview.mkdir(parents=True, exist_ok=True)
            (preview / f"{name}.svg").write_text(svg(p), encoding="utf-8")


if __name__ == "__main__":
    main()
