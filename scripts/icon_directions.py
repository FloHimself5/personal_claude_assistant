"""Render the candidate app icons ("directions") from code: every layer, size and accent.

Run:  nice uv run --with numpy python scripts/icon_directions.py OUT_DIR [--only glass,close] [--hues 197,330]
(numpy: the glass is ray-marched per pixel, too slow in plain Python. Used for this script only, not a project
dependency; pillow already is one.)

Nothing in the app is touched. All geometry is in dp on Android's 108 dp adaptive-icon canvas, centre 54,54:
launchers show the middle 72 dp and cut to any shape outside the 66 dp safe circle. Per direction and hue:
<name>-<hue>-{background,foreground}.png (full canvas), <name>-<hue>-{full,512,192,96,48}.png (visible part).
Per direction: <name>-mono.png (themed icon, white on clear), <name>-stat-{24,48,96}.png (notification).
The glass follows kiosk/web/orbgl.js (same noise and refraction), relit for a still picture at small sizes.
"""

from __future__ import annotations

import argparse
import colorsys
from collections.abc import Callable
from pathlib import Path

import numpy as np
from PIL import Image

CANVAS, VISIBLE, SAFE_R, C = 108.0, 72.0, 33.0, 54.0
FULL = 1024  # px of the visible part; the whole canvas is 1.5 times that
SIZES = (512, 192, 96, 48)
BLUE = 197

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
        noise = (
            np.random.default_rng(7).random((self.px, self.px, 1)) - 0.5
        )  # hides banding in dark gradients
        out = np.concatenate([rgb * 255 + noise, a * 255], axis=2)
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


def glass(
    cv: Canvas,
    centre: tuple[float, float],
    radius: float,
    hue: float,
    *,
    flow: float = 4.0,
    veil: float = 1.0,
    freq: float = 0.8,
    fold: float = 0.6,
    curtain: float = 0.75,
    body: float = 1.0,
    window: float = 1.0,
    window_size: float = 1.0,
    window_at: tuple[float, float] = (-0.42, -0.52),
    caustic: float = 1.0,
    lamp: tuple[float, float, float] | None = None,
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
        _turn(q, 0, 2, flow * 0.21)
        _turn(q, 0, 1, 0.4)
        wx = noise3(q * 1.1 + flow * 0.17)
        warp = np.stack([wx, noise3(q * 1.1 + 7 - flow * 0.13), noise3(q * 1.1 + 13)], axis=-1)
        p = q * np.array([freq, freq * 2.1, freq]) + 1.7 * warp + np.array([0, flow * 0.1, 0])
        f = (noise3(p) * 0.5 + noise3(p * 2.03 + np.array([1.7, 9.2, 3.1])) * 0.21) / 0.71
        c = a + (b - a) * smooth(0.3, 0.7, wx)[:, None]
        # silk: folded sheets of light, wide enough to survive 48 px; the shader's finer veins would not
        inner += through * c * smooth(0.47, 0.72, f)[:, None] * 0.13
        if i in (1, 5):  # two curtains at different depths: a bright edge that fades to one side
            t = (q[:, 1] * 0.62 + 0.3 * np.sin(q[:, 0] * 1.9 + fold * 2) + 0.75 * wx + 0.09 * i + fold) % 1.0
            silk = smooth(0, 0.07, t) * np.exp(-t * 3.4) * (1 - smooth(0.8, 1, t))
            inner += through * (c * 0.75 + hi * 0.25) * silk[:, None] * curtain
        through *= 0.86

    col = deep * 0.7 + (a * 0.55 * body - deep * 0.7) * (lit**3.0)[:, None]
    col += inner * veil * (0.35 + 1.1 * lit * lit)[:, None]
    fresnel = (1 - n[:, 2]) ** 2.6
    col += (a + (hi - a) * 0.45) * (fresnel * (0.12 + 0.75 * lit**2))[:, None]
    # light that entered at the upper left gathers opposite, inside the edge: it makes a ball read as glass
    rho = np.sqrt(r2[hit])
    away = np.maximum(0, (n[:, 0] * 0.6 + n[:, 1] * 0.8) / np.maximum(rho, 1e-3))
    pool = np.exp(-(((rho - 0.8) / 0.13) ** 2)) * away**5
    col += (b * 0.75 + hi * 0.25) * (caustic * (0.8 * pool + 0.5 * fresnel * away**3))[:, None]
    # window: one crisp highlight with a soft halo
    u0, v0 = n[:, 0] - window_at[0], n[:, 1] - window_at[1]
    turn = np.arctan2(-window_at[0], -window_at[1])
    u, v = u0 * np.cos(turn) - v0 * np.sin(turn), u0 * np.sin(turn) + v0 * np.cos(turn)
    v = v + 0.55 * u * u  # bend it along the ball
    spot = 1 - smooth(0.55, 1.25, np.sqrt((u / (0.27 * window_size)) ** 2 + (v / (0.105 * window_size)) ** 2))
    halo = np.exp(-((u / 0.42) ** 2) - (v / 0.3) ** 2)
    col += (hi * 0.4 + 0.6) * (window * (1.1 * spot + 0.16 * halo))[:, None]
    if lamp:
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

    def field(self, cv: Canvas) -> tuple[Arr, Arr]:
        """Distance to the line and nearness (0 far side .. 1 near side), per pixel."""
        c, s = np.cos(self.rot), np.sin(self.rot)
        x, y = cv.x - self.centre[0], cv.y - self.centre[1]
        qx, qy = c * x + s * y, -s * x + c * y
        best, near = np.full_like(qx, 1e9), np.zeros_like(qx)
        ts = np.linspace(0, 2 * np.pi, 181)
        for t0, t1 in zip(ts[:-1], ts[1:], strict=True):  # nearest of 180 short straight pieces
            ax, ay = self.rx * np.cos(t0), self.ry * np.sin(t0)
            bx, by = self.rx * np.cos(t1) - ax, self.ry * np.sin(t1) - ay
            h = np.clip(((qx - ax) * bx + (qy - ay) * by) / (bx * bx + by * by), 0, 1)
            d = np.hypot(qx - ax - h * bx, qy - ay - h * by)
            closer = d < best
            best = np.where(closer, d, best)
            near = np.where(closer, np.sin(t0 + (t1 - t0) * h) * 0.5 + 0.5, near)
        return best, near

    def line(self, cv: Canvas, extra: float = 0.0, taper: float = 0.45) -> tuple[Arr, Arr]:
        d, near = self.field(cv)
        w = self.width * (1 - taper + taper * near) + 2 * extra
        return cv.cover(d - w / 2), near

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


def ground(
    cv: Canvas, hue: float, centre: tuple[float, float], reach: float, inner: float, outer: float
) -> None:
    """A dark, quiet surface that is a little lighter around `centre`."""
    d = np.hypot(cv.x - centre[0], cv.y - centre[1]) / reach
    k = np.exp(-d * d)[..., None]
    cv.over(hsl(hue + 6, 0.55, inner) * k + hsl(hue + 8, 0.34, outer) * (1 - k), np.ones_like(d))


# --- the directions ---
# Each has background(cv, hue), foreground(cv, hue), mono(cv) and stat(cv);
# stat draws in a 24 dp box centred on 54.

WHITE = np.ones(3)
Layer = Callable[..., None]


def _white(cv: Canvas, mask: Arr) -> None:
    cv.over(WHITE, mask)


# 1 Glass: the orb as the kiosk shows it, bigger, with one bold orbit.
GLASS_R, GLASS_T, GLASS_TRAIL = 22.5, 0.5, 2.9
GLASS_ORBIT = Orbit(29.5, 11.0, -0.42, 2.8)


def glass_bg(cv: Canvas, hue: float) -> None:
    ground(cv, hue, (C, 50), 34, 0.17, 0.055)


def glass_fg(cv: Canvas, hue: float) -> None:
    ex = np.maximum(np.hypot(cv.x - C, cv.y - C) - GLASS_R, 0)
    cv.light(hsl(hue, 0.9, 0.5), 0.32 * np.exp(-ex / 4.0) * (1 - smooth(6, 16, ex)))
    x, y = GLASS_ORBIT.at(GLASS_T)
    glass(cv, (C, C), GLASS_R, hue, flow=6.5, fold=0.35, curtain=1.0, body=0.8, lamp=(x, y, 14))
    ball = disc(cv, C, C, GLASS_R)
    wide, run = GLASS_ORBIT.trail(cv, GLASS_T, GLASS_TRAIL, soft=2.2)
    cv.over(hsl(hue + 10, 0.8, 0.07), wide * run * ball * 0.6)
    line, run = GLASS_ORBIT.trail(cv, GLASS_T, GLASS_TRAIL)
    tail, head = hsl(hue + 2, 0.95, 0.6), hsl(hue, 1.0, 0.95)
    cv.over(tail + (head - tail) * run[..., None] ** 1.4, line * np.minimum(1, run * 5))
    dot(cv, x, y, 4.3, hue)


def _glass_sign(cv: Canvas, r: float, orbit: Orbit, dot_r: float, gap: float) -> None:
    line, _ = orbit.trail(cv, GLASS_T, GLASS_TRAIL)
    clear, _ = orbit.trail(cv, GLASS_T, GLASS_TRAIL, extra=gap)
    x, y = orbit.at(GLASS_T)
    _white(cv, disc(cv, C, C, r))
    cv.cut(clear)
    _white(cv, line)
    cv.cut(disc(cv, x, y, dot_r + gap))
    _white(cv, disc(cv, x, y, dot_r))


def glass_mono(cv: Canvas) -> None:
    _glass_sign(cv, 20.0, Orbit(28.0, 10.5, -0.42, 3.8), 5.0, 2.0)


def glass_stat(cv: Canvas) -> None:
    _glass_sign(cv, 7.8, Orbit(10.2, 3.9, -0.42, 1.9), 2.2, 0.95)


# 2 Close: so near that the ball leaves the icon.
CLOSE_C, CLOSE_R, CLOSE_DOT = (41.0, 69.0), 42.0, (74.5, 34.5, 4.6)


def close_bg(cv: Canvas, hue: float) -> None:
    ground(cv, hue, (72, 38), 30, 0.17, 0.05)


def close_fg(cv: Canvas, hue: float) -> None:
    ex = np.maximum(np.hypot(cv.x - CLOSE_C[0], cv.y - CLOSE_C[1]) - CLOSE_R, 0)
    cv.light(hsl(hue, 0.9, 0.5), 0.5 * np.exp(-ex / 4.5) * (1 - smooth(8, 22, ex)))
    glass(
        cv,
        CLOSE_C,
        CLOSE_R,
        hue,
        flow=6.5,
        fold=0.25,
        curtain=1.25,
        body=0.6,
        window=0.8,
        window_size=0.68,
        window_at=(-0.24, -0.72),
        lamp=(CLOSE_DOT[0], CLOSE_DOT[1], 16),
    )
    dot(cv, *CLOSE_DOT, hue)


def close_mono(cv: Canvas) -> None:
    _white(cv, disc(cv, *CLOSE_C, 38.0))
    _white(cv, disc(cv, 73.3, 35.7, 5.6))


def close_stat(
    cv: Canvas,
) -> None:  # cropped, it turns into a leaf at 24 dp; here the ball makes room for the dot
    _white(cv, disc(cv, 52.4, 55.6, 8.9))
    cv.cut(disc(cv, 60.4, 47.6, 4.9))
    _white(cv, disc(cv, 60.4, 47.6, 3.2))


# 3 Sign: flat. The orbit is a cut through the disc and the dot travels in it.
SIGN_R, SIGN_T = 23.0, 0.75
SIGN_ORBIT = Orbit(31.0, 10.5, -0.62, 5.6)


def sign_bg(cv: Canvas, hue: float) -> None:
    cv.over(hsl(hue + 1, 0.79, 0.6), np.ones_like(cv.x))


def _sign(cv: Canvas, colour: Arr, r: float, orbit: Orbit, t: float, dot_r: float, gap: float) -> None:
    mask, near = orbit.line(cv, taper=0.75)
    cv.over(colour, disc(cv, C, C, r))
    cv.cut(mask * (near >= 0.5))
    x, y = orbit.at(t)
    cv.cut(disc(cv, x, y, dot_r + gap))
    cv.over(colour, disc(cv, x, y, dot_r))


def sign_fg(cv: Canvas, hue: float) -> None:
    _sign(cv, hsl(hue + 2, 0.7, 0.09), SIGN_R, SIGN_ORBIT, SIGN_T, 5.6, 3.0)


def sign_mono(cv: Canvas) -> None:
    _sign(cv, WHITE, 21.5, Orbit(29, 9.8, -0.62, 5.4), SIGN_T, 5.4, 2.8)


def sign_stat(cv: Canvas) -> None:
    _sign(cv, WHITE, 9.0, Orbit(11.7, 4.0, -0.62, 2.3), SIGN_T, 2.4, 1.2)


# 4 Day: the ball stands on a light surface and throws its own light on it.
DAY_C, DAY_R, DAY_FLOOR = (C, 49.0), 22.0, 73.5


def day_bg(cv: Canvas, hue: float) -> None:
    k = smooth(20, 90, cv.y)[..., None]
    cv.over(hsl(hue + 4, 0.6, 0.97) * (1 - k) + hsl(hue + 6, 0.5, 0.86) * k, np.ones_like(cv.x))


def day_fg(cv: Canvas, hue: float) -> None:
    def pool(x: float, y: float, w: float, h: float) -> Arr:
        return np.exp(-(((cv.x - x) / w) ** 2) - ((cv.y - y) / h) ** 2)

    cv.over(hsl(hue + 12, 0.6, 0.34), 0.62 * pool(C + 3, DAY_FLOOR, 19, 4.6))
    cv.over(hsl(hue + 2, 0.95, 0.72), 0.95 * pool(C + 6, DAY_FLOOR + 1.2, 10, 2.4))
    glass(cv, DAY_C, DAY_R, hue, flow=4.0, fold=0.1, curtain=1.0, body=0.9, caustic=1.6)


def _day_sign(cv: Canvas, r: float, up: float, floor: float, half: float, thick: float) -> None:
    _white(cv, disc(cv, C, C - up, r))
    d = np.hypot(np.maximum(np.abs(cv.x - C) - half, 0), cv.y - C - floor) - thick
    _white(cv, cv.cover(d))


def day_mono(cv: Canvas) -> None:
    _day_sign(cv, 19, 6, 21, 11, 2.2)


def day_stat(cv: Canvas) -> None:
    _day_sign(cv, 7.6, 2.4, 8.8, 4.6, 1.0)


DIRECTIONS: dict[str, tuple[Layer, Layer, Layer, Layer]] = {
    "glass": (glass_bg, glass_fg, glass_mono, glass_stat),
    "close": (close_bg, close_fg, close_mono, close_stat),
    "sign": (sign_bg, sign_fg, sign_mono, sign_stat),
    "day": (day_bg, day_fg, day_mono, day_stat),
}


def visible(layer: Image.Image) -> Image.Image:
    edge = round(layer.width * (CANVAS - VISIBLE) / 2 / CANVAS)
    return layer.crop((edge, edge, layer.width - edge, layer.height - edge))


def render(out: Path, name: str, hues: list[float], full: int = FULL) -> None:
    bg, fg, mono, stat = DIRECTIONS[name]
    px = full * 3 // 2
    for hue in hues:
        layers = []
        for part, paint in (("background", bg), ("foreground", fg)):
            cv = Canvas(px)
            paint(cv, hue)
            layers.append(cv.image())
            layers[-1].save(out / f"{name}-{hue:g}-{part}.png")
        flat = visible(Image.alpha_composite(*layers)).convert("RGB")
        flat.save(out / f"{name}-{hue:g}-full.png")
        for size in SIZES:
            flat.resize((size, size), Image.Resampling.LANCZOS).save(out / f"{name}-{hue:g}-{size}.png")
    cv = Canvas(px)
    mono(cv)
    cv.image().save(out / f"{name}-mono.png")
    big = Canvas(96 * 8, span=24)
    stat(big)
    for size in (24, 48, 96):
        big.image().resize((size, size), Image.Resampling.BOX).save(out / f"{name}-stat-{size}.png")


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("out", type=Path)
    ap.add_argument("--only", default=",".join(DIRECTIONS), help="comma-separated directions")
    ap.add_argument("--hues", default=str(BLUE), help="comma-separated accent hues")
    ap.add_argument("--full", type=int, default=FULL, help="px of the visible part")
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    for name in args.only.split(","):
        render(args.out, name, [float(h) for h in args.hues.split(",")], args.full)


if __name__ == "__main__":
    main()
