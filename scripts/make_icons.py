"""Draw the app icon (the glass orb with its dot) and write every file that shows it.

Run:  nice uv run --with numpy python scripts/make_icons.py
Takes a few minutes; the .icns step needs macOS.
(numpy: the glass is ray-marched per pixel, too slow in plain Python. For this script only, not a project
dependency; pillow already is one.)

Writes: Android launcher layers per accent, themed icon and notification icon; dashboard favicon and web app
icons; Mac app icon and menu bar templates. All geometry is in dp on Android's 108 dp adaptive-icon canvas,
centre 54,54: launchers show the middle 72 dp and cut to any shape outside the 66 dp safe circle. The glass
follows kiosk/web/orbgl.js (same noise and refraction), relit for a still picture at small sizes.
"""

from __future__ import annotations

import colorsys
import subprocess
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parents[1]
MAC = ROOT / "assets" / "icons"
RES = ROOT / "android" / "app" / "src" / "main" / "res"
STATIC = ROOT / "src" / "personal_claude_assistant" / "dashboard" / "static" / "icons"

# name -> hue; the same as `Accent` in ui/Palettes.kt. Blue has no suffix: it is the app's default icon.
ACCENTS = {"blue": 197, "pink": 330, "green": 145, "purple": 270, "orange": 28, "teal": 172}
DENSITY = {"mdpi": 1.0, "hdpi": 1.5, "xhdpi": 2.0, "xxhdpi": 3.0, "xxxhdpi": 4.0}  # px per dp
CANVAS, VISIBLE, C = 108.0, 72.0, 54.0
MASTER = 1728  # px of the whole canvas, 16 per dp
WHITE = np.ones(3)


Arr = np.ndarray


def hsl(h: float, s: float, light: float) -> Arr:
    return np.array(colorsys.hls_to_rgb((h % 360) / 360, light, s))


def smooth(a: float, b: float, x: Arr) -> Arr:
    t = np.clip((x - a) / (b - a), 0, 1)
    return t * t * (3 - 2 * t)


class Canvas:
    """Premultiplied RGBA floats over a square of `span` dp centred on `centre`."""

    def __init__(self, px: int, span: float = CANVAS, centre: float = C) -> None:
        self.px, self.dp = px, span / px
        axis = (np.arange(px) + 0.5) * self.dp + centre - span / 2
        self.x, self.y = np.meshgrid(axis, axis)
        self.rgb, self.a = np.zeros((px, px, 3)), np.zeros((px, px))

    def cover(self, dist: Arr) -> Arr:
        """Anti-aliased mask of a signed distance in dp (negative = inside)."""
        return np.clip(0.5 - dist / self.dp, 0, 1)

    def over(self, colour: Arr, alpha: Arr) -> None:
        self.rgb = colour * alpha[..., None] + self.rgb * (1 - alpha[..., None])
        self.a = alpha + self.a * (1 - alpha)

    def light(self, colour: Arr, amount: Arr) -> None:
        """Add light; on a clear layer it becomes a soft, tinted coverage."""
        self.over(colour, 1 - np.exp(-np.maximum(amount, 0)))

    def cut(self, mask: Arr) -> None:
        self.rgb = self.rgb * (1 - mask[..., None])
        self.a = self.a * (1 - mask)

    def image(self) -> Image.Image:
        a = self.a[..., None]
        rgb = np.where(a > 1e-4, self.rgb / np.maximum(a, 1e-4), 0)
        out = np.concatenate([rgb * 255, a * 255], axis=2)
        return Image.fromarray(np.clip(out + 0.5, 0, 255).astype(np.uint8), "RGBA")


# --- the glass ---


def _hash(x: Arr, y: Arr, z: Arr) -> Arr:
    x, y, z = ((v * 0.3183099 + 0.1) % 1.0 * 17 for v in (x, y, z))
    return (x * y * z * (x + y + z)) % 1.0


def noise3(p: Arr) -> Arr:
    i = np.floor(p)
    f = p - i
    f = f**3 * (f * (f * 6 - 15) + 10)
    x, y, z = i[..., 0], i[..., 1], i[..., 2]
    fx, fy, fz = f[..., 0], f[..., 1], f[..., 2]

    def edge(dy: int, dz: int) -> Arr:
        return _hash(x, y + dy, z + dz) * (1 - fx) + _hash(x + 1, y + dy, z + dz) * fx

    near = edge(0, 0) * (1 - fy) + edge(1, 0) * fy
    return near * (1 - fz) + (edge(0, 1) * (1 - fy) + edge(1, 1) * fy) * fz


def _turn(q: Arr, i: int, j: int, angle: float) -> None:
    c, s = np.cos(angle), np.sin(angle)
    q[..., i], q[..., j] = c * q[..., i] + s * q[..., j], -s * q[..., i] + c * q[..., j]


FLOW, FOLD, WINDOW = 6.5, 0.35, (-0.42, -0.52)  # which moment of the moving light; where the highlight sits


def glass(
    cv: Canvas,
    centre: tuple[float, float],
    radius: float,
    hue: float,
    lamp: tuple[float, float, float],
) -> None:
    """Glass sphere with folded light inside, lit from the upper left; `lamp` is a dot (dp) shining on it."""
    dx, dy = (cv.x - centre[0]) / radius, (cv.y - centre[1]) / radius
    r2 = dx * dx + dy * dy
    hit = r2 < 1.0
    n = np.stack([dx[hit], dy[hit], np.sqrt(1 - r2[hit])], axis=-1)
    a, b = hsl(hue + 5, 0.86, 0.5), hsl(hue + 18, 0.88, 0.54)
    hi, deep = hsl(hue, 0.95, 0.87), hsl(hue + 10, 0.8, 0.075)

    key = np.array([-0.5, -0.68, 0.6]) / np.linalg.norm([-0.5, -0.68, 0.6])
    lit = n @ key * 0.5 + 0.5
    eta, cos = 0.76, n[:, 2]
    k = np.sqrt(np.maximum(0, 1 - eta**2 * (1 - cos**2)))
    ray = np.array([0, 0, -eta]) + (eta * cos - k)[:, None] * n

    inner, through = np.zeros_like(n), 1.0
    for i in range(9):  # the same march as the shader, finer
        q = n + ray * (0.08 + i * 0.19)
        _turn(q, 0, 2, FLOW * 0.21)
        _turn(q, 0, 1, 0.4)
        wx = noise3(q * 1.1 + FLOW * 0.17)
        warp = np.stack([wx, noise3(q * 1.1 + 7 - FLOW * 0.13), noise3(q * 1.1 + 13)], axis=-1)
        p = q * np.array([0.8, 1.68, 0.8]) + 1.7 * warp + np.array([0, FLOW * 0.1, 0])
        f = (noise3(p) * 0.5 + noise3(p * 2.03 + np.array([1.7, 9.2, 3.1])) * 0.21) / 0.71
        c = a + (b - a) * smooth(0.3, 0.7, wx)[:, None]
        # silk: folded sheets of light, wide enough to survive 48 px; the shader's finer veins would not
        inner += through * c * smooth(0.47, 0.72, f)[:, None] * 0.13
        if i in (1, 5):  # two curtains at different depths: a bright edge that fades to one side
            t = (q[:, 1] * 0.62 + 0.3 * np.sin(q[:, 0] * 1.9 + FOLD * 2) + 0.75 * wx + 0.09 * i + FOLD) % 1.0
            silk = smooth(0, 0.07, t) * np.exp(-t * 3.4) * (1 - smooth(0.8, 1, t))
            inner += through * (c * 0.75 + hi * 0.25) * silk[:, None]
        through *= 0.86

    col = deep * 0.7 + (a * 0.44 - deep * 0.7) * (lit**3.0)[:, None]
    col += inner * (0.35 + 1.1 * lit * lit)[:, None]
    fresnel = (1 - n[:, 2]) ** 2.6
    col += (a + (hi - a) * 0.45) * (fresnel * (0.12 + 0.75 * lit**2))[:, None]
    # light that entered at the upper left gathers opposite, inside the edge: it makes a ball read as glass
    rho = np.sqrt(r2[hit])
    away = np.maximum(0, (n[:, 0] * 0.6 + n[:, 1] * 0.8) / np.maximum(rho, 1e-3))
    pool = np.exp(-(((rho - 0.8) / 0.13) ** 2)) * away**5
    col += (b * 0.75 + hi * 0.25) * (0.8 * pool + 0.5 * fresnel * away**3)[:, None]
    # window: one crisp highlight with a soft halo
    u0, v0 = n[:, 0] - WINDOW[0], n[:, 1] - WINDOW[1]
    turn = np.arctan2(-WINDOW[0], -WINDOW[1])
    u, v = u0 * np.cos(turn) - v0 * np.sin(turn), u0 * np.sin(turn) + v0 * np.cos(turn)
    v = v + 0.55 * u * u  # bend it along the ball
    spot = 1 - smooth(0.55, 1.25, np.sqrt((u / 0.27) ** 2 + (v / 0.105) ** 2))
    halo = np.exp(-((u / 0.42) ** 2) - (v / 0.3) ** 2)
    col += (hi * 0.4 + 0.6) * (1.1 * spot + 0.16 * halo)[:, None]
    to = np.array([(lamp[0] - centre[0]) / radius, (lamp[1] - centre[1]) / radius, lamp[2] / radius]) - n
    d2 = np.sum(to * to, axis=-1)
    facing = np.maximum(0, np.sum(n * to, axis=-1) / np.sqrt(d2))
    col += (a * 0.55 + hi * 0.45) * (facing / (0.25 + 2.4 * d2) * 0.6)[:, None]

    col = (1 - np.exp(-col * 1.6)) ** 1.25  # the power keeps the valleys between the folds dark
    grey = col @ np.array([0.3, 0.59, 0.11])
    col = np.clip(grey[:, None] + (col - grey[:, None]) * 1.2, 0, 1)
    layer = np.zeros_like(cv.rgb)
    layer[hit] = col
    # the outermost pixels sit just outside the sphere: give them the edge colour instead of black
    edge = (~hit) & (r2 < (1 + 2 * cv.dp / radius) ** 2)
    layer[edge] = hsl(hue, 0.8, 0.35)
    cv.over(layer, cv.cover((np.sqrt(r2) - 1) * radius))


# --- shapes ---


def disc(cv: Canvas, x: float, y: float, r: float) -> Arr:
    return cv.cover(np.hypot(cv.x - x, cv.y - y) - r)


class Orbit:
    """A tilted ring: half-axes rx, ry in dp, turned by `rot`; nearer parts are thicker."""

    def __init__(
        self, rx: float, ry: float, rot: float, width: float, centre: tuple[float, float] = (C, C)
    ) -> None:
        self.rx, self.ry, self.rot, self.width, self.centre = rx, ry, rot, width, centre

    def at(self, t: float) -> tuple[float, float]:
        x, y = self.rx * np.cos(t), self.ry * np.sin(t)
        c, s = np.cos(self.rot), np.sin(self.rot)
        return float(self.centre[0] + c * x - s * y), float(self.centre[1] + s * x + c * y)

    def trail(
        self, cv: Canvas, head: float, length: float, extra: float = 0.0, soft: float = 0.0
    ) -> tuple[Arr, Arr]:
        """`length` radians behind the dot at `head`: mask (thin tail) and strength 0..1 towards the head."""
        best, run = np.full_like(cv.x, 1e9), np.zeros_like(cv.x)
        ts = np.linspace(head, head + length, 160)
        pts = np.array([self.at(t) for t in ts])
        for i in range(len(ts) - 1):
            (ax, ay), (bx, by) = pts[i], pts[i + 1] - pts[i]
            h = np.clip(((cv.x - ax) * bx + (cv.y - ay) * by) / (bx * bx + by * by), 0, 1)
            left = 1 - (i + h) / (len(ts) - 1)
            d = (
                np.hypot(cv.x - ax - h * bx, cv.y - ay - h * by)
                - self.width / 2 * left**0.6
                - extra * left**0.2
            )
            closer = d < best
            best, run = np.where(closer, d, best), np.where(closer, left, run)
        return (np.exp(-((np.maximum(best, 0) / soft) ** 2)) if soft else cv.cover(best)), run


def dot(cv: Canvas, x: float, y: float, r: float, hue: float, glow: float = 1.0) -> None:
    d = np.hypot(cv.x - x, cv.y - y)
    reach = np.maximum(0, 1 - d / (r * 4.2)) ** 2
    cv.light(hsl(hue, 0.95, 0.66), glow * 1.1 * reach / (0.35 + (d / r) ** 2 * 0.55))
    white, tint = hsl(hue, 1.0, 0.97), hsl(hue, 0.95, 0.8)
    fall = np.clip(d / r, 0, 1)[..., None] ** 2.5
    cv.over(white * (1 - fall) + tint * fall, disc(cv, x, y, r))


# --- the icon ---

ORB_R, ORB_T, ORB_TRAIL = 22.5, 0.5, 2.9
ORB_ORBIT = Orbit(29.5, 11.0, -0.42, 2.8)


def foreground(cv: Canvas, hue: float) -> None:
    ex = np.maximum(np.hypot(cv.x - C, cv.y - C) - ORB_R, 0)
    cv.light(hsl(hue, 0.9, 0.5), 0.32 * np.exp(-ex / 4.0) * (1 - smooth(6, 16, ex)))
    x, y = ORB_ORBIT.at(ORB_T)
    glass(cv, (C, C), ORB_R, hue, (x, y, 14))
    ball = disc(cv, C, C, ORB_R)
    wide, run = ORB_ORBIT.trail(cv, ORB_T, ORB_TRAIL, soft=2.2)
    cv.over(hsl(hue + 10, 0.8, 0.07), wide * run * ball * 0.6)
    line, run = ORB_ORBIT.trail(cv, ORB_T, ORB_TRAIL)
    tail, head = hsl(hue + 2, 0.95, 0.6), hsl(hue, 1.0, 0.95)
    cv.over(tail + (head - tail) * run[..., None] ** 1.4, line * np.minimum(1, run * 5))
    dot(cv, x, y, 4.3, hue)


def _sign(cv: Canvas, r: float, orbit: Orbit, dot_r: float, gap: float) -> None:
    """The same ball, trail and dot in one flat colour, kept apart by `gap`."""
    line, _ = orbit.trail(cv, ORB_T, ORB_TRAIL)
    clear, _ = orbit.trail(cv, ORB_T, ORB_TRAIL, extra=gap)
    x, y = orbit.at(ORB_T)
    cv.over(WHITE, disc(cv, C, C, r))
    cv.cut(clear)
    cv.over(WHITE, line)
    cv.cut(disc(cv, x, y, dot_r + gap))
    cv.over(WHITE, disc(cv, x, y, dot_r))


def mono(cv: Canvas) -> None:
    _sign(cv, 20.0, Orbit(28.0, 10.5, -0.42, 3.8), 5.0, 2.0)


def stat(cv: Canvas, busy: bool = False) -> None:
    """Status bar and menu bar, in a 24 dp box; busy: a second dot at the end of the trail."""
    orbit = Orbit(10.2, 3.9, -0.42, 1.9)
    _sign(cv, 7.8, orbit, 2.2, 0.95)
    if busy:
        x, y = orbit.at(ORB_T + ORB_TRAIL - 0.2)
        cv.cut(disc(cv, x, y, 3.0))
        cv.over(WHITE, disc(cv, x, y, 2.0))


# --- the surface behind it ---

GROUND_AT, GROUND_REACH, GROUND_END = (C, 50.0), 34.0, 85.0


def ground_colour(hue: float, dist: float) -> Arr:
    """Dark and quiet, a little lighter behind the ball; `dist` in dp from GROUND_AT."""
    k = np.exp(-((dist / GROUND_REACH) ** 2))
    return hsl(hue + 6, 0.55, 0.17) * k + hsl(hue + 8, 0.34, 0.055) * (1 - k)


def background(cv: Canvas, hue: float) -> None:
    ts = np.linspace(0, GROUND_END, 200)
    ramp = np.array([ground_colour(hue, t) for t in ts])
    d = np.hypot(cv.x - GROUND_AT[0], cv.y - GROUND_AT[1])
    cv.over(np.stack([np.interp(d, ts, ramp[:, i]) for i in range(3)], axis=-1), np.ones_like(d))


# --- files ---


def suffix(accent: str) -> str:
    return "" if accent == "blue" else f"_{accent}"


def background_xml(hue: float) -> str:
    steps = 16
    items = "\n".join(
        '                <item android:offset="{}" android:color="#FF{:02X}{:02X}{:02X}" />'.format(
            i / steps, *(round(v * 255) for v in ground_colour(hue, GROUND_END * i / steps))
        )
        for i in range(steps + 1)
    )
    return f"""<?xml version="1.0" encoding="utf-8"?>
<!-- written by scripts/make_icons.py -->
<vector xmlns:android="http://schemas.android.com/apk/res/android" xmlns:aapt="http://schemas.android.com/aapt"
    android:width="108dp" android:height="108dp" android:viewportWidth="108" android:viewportHeight="108">
    <path android:pathData="M0,0h108v108h-108z">
        <aapt:attr name="android:fillColor">
            <gradient android:type="radial" android:gradientRadius="{GROUND_END}"
                android:centerX="{GROUND_AT[0]}" android:centerY="{GROUND_AT[1]}">
{items}
            </gradient>
        </aapt:attr>
    </path>
</vector>
"""


def adaptive_xml(accent: str) -> str:
    return f"""<?xml version="1.0" encoding="utf-8"?>
<!-- written by scripts/make_icons.py -->
<adaptive-icon xmlns:android="http://schemas.android.com/apk/res/android">
    <background android:drawable="@drawable/ic_launcher{suffix(accent)}_background" />
    <foreground android:drawable="@mipmap/ic_launcher{suffix(accent)}_foreground" />
    <monochrome android:drawable="@mipmap/ic_launcher_monochrome" />
</adaptive-icon>
"""


def scaled(img: Image.Image, px: int) -> Image.Image:
    return img.resize((px, px), Image.Resampling.LANCZOS)


def middle(img: Image.Image, dp: float) -> Image.Image:
    edge = round(img.width * (CANVAS - dp) / 2 / CANVAS)
    return img.crop((edge, edge, img.width - edge, img.height - edge))


def painted(paint, px: int, *args, span: float = CANVAS) -> Image.Image:
    cv = Canvas(px, span)
    paint(cv, *args)
    return cv.image()


def sign(px: int, busy: bool = False) -> Image.Image:
    return painted(stat, 768, busy, span=24).resize((px, px), Image.Resampling.BOX)


def tile(img: Image.Image, px: int, radius: float) -> Image.Image:
    """`img` at `px`, cut to a rounded square (`radius` as a part of the side)."""
    mask = Image.new("L", (px * 4, px * 4), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, px * 4 - 1, px * 4 - 1), radius=px * 4 * radius, fill=255)
    out = scaled(img, px).convert("RGBA")
    out.putalpha(scaled(mask, px))
    return out


def android() -> None:
    for accent, hue in ACCENTS.items():
        name = f"ic_launcher{suffix(accent)}"
        (RES / "drawable" / f"{name}_background.xml").write_text(background_xml(hue), encoding="utf-8")
        (RES / "mipmap-anydpi-v26" / f"{name}.xml").write_text(adaptive_xml(accent), encoding="utf-8")
        front = painted(foreground, MASTER, hue)
        for density, k in DENSITY.items():
            scaled(front, round(CANVAS * k)).save(
                RES / f"mipmap-{density}" / f"{name}_foreground.webp", quality=88, method=6
            )
    one = painted(mono, MASTER)
    for density, k in DENSITY.items():
        themed = RES / f"mipmap-{density}" / "ic_launcher_monochrome.webp"
        scaled(one, round(CANVAS * k)).save(themed, lossless=True, method=6)
        folder = RES / f"drawable-{density}"
        folder.mkdir(exist_ok=True)
        sign(round(24 * k)).save(folder / "ic_stat_jarvis.webp", lossless=True, method=6)


def whole() -> Image.Image:
    """Both layers in the default colour, the full 108 dp canvas."""
    hue = ACCENTS["blue"]
    return Image.alpha_composite(painted(background, MASTER, hue), painted(foreground, MASTER, hue))


def dashboard(img: Image.Image) -> None:
    shown, near = middle(img, VISIBLE), middle(img, 63)  # favicons: closer, or the ball gets too small
    tile(shown, 192, 0.22).save(STATIC / "icon-192.png", optimize=True)
    tile(shown, 512, 0.22).save(STATIC / "icon-512.png", optimize=True)
    scaled(middle(img, 80), 512).convert("RGB").save(STATIC / "icon-512-maskable.png", optimize=True)
    scaled(shown, 180).convert("RGB").save(STATIC / "apple-touch-icon.png", optimize=True)
    tile(near, 32, 0.22).save(STATIC / "favicon-32.png", optimize=True)
    icos = [tile(near, px, 0.22) for px in (16, 32, 48, 64)]
    icos[-1].save(STATIC / "favicon.ico", sizes=[i.size for i in icos], append_images=icos[:-1])
    sign(96).save(STATIC / "badge-96.png", optimize=True)


def mac(img: Image.Image) -> None:
    """Apple's grid: an 824 px tile with a soft shadow on a clear 1024 px canvas."""
    plate = Image.new("RGBA", (1024, 1024), (0, 0, 0, 0))
    plate.paste(tile(middle(img, VISIBLE), 824, 185 / 824), (100, 100))
    shadow = Image.new("RGBA", plate.size, (0, 0, 0, 0))
    shadow.putalpha(plate.getchannel("A").point(lambda a: a // 2))
    icon = Image.new("RGBA", plate.size, (0, 0, 0, 0))
    icon.paste(shadow.filter(ImageFilter.GaussianBlur(14)), (0, 14))
    icon.alpha_composite(plate)
    icon.save(MAC / "jarvis_1024.png", optimize=True)
    with tempfile.TemporaryDirectory() as tmp:
        iconset = Path(tmp) / "Jarvis.iconset"
        iconset.mkdir()
        for px in (16, 32, 128, 256, 512):
            scaled(icon, px).save(iconset / f"icon_{px}x{px}.png", optimize=True)
            scaled(icon, px * 2).save(iconset / f"icon_{px}x{px}@2x.png", optimize=True)
        subprocess.run(["iconutil", "-c", "icns", str(iconset), "-o", str(MAC / "jarvis.icns")], check=True)
    for state, busy in (("", False), ("Busy", True)):
        for px, retina in ((18, ""), (36, "@2x")):
            black = Image.new("RGBA", (px, px), (0, 0, 0, 0))
            black.putalpha(sign(px, busy).getchannel("A"))
            black.save(MAC / f"jarvisMenu{state}Template{retina}.png", optimize=True)


def main() -> None:
    android()
    img = whole()
    dashboard(img)
    mac(img)


if __name__ == "__main__":
    main()
