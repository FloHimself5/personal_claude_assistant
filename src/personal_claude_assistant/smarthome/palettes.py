"""Colours that lamps glide through: the party's and those of the everyday "Colour glide" (glide.py)."""

from __future__ import annotations

from dataclasses import dataclass

from .service import rgb_to_xy

RGB = tuple[int, int, int]
XY = tuple[float, float]


@dataclass(frozen=True)
class Palette:
    id: str
    en: str
    de: str
    rgb: tuple[RGB, ...]
    """In the order of the glide; the last one glides back to the first."""
    words: tuple[str, ...]
    """What it is called in a phrase or by the model, as `norm` writes it."""

    @property
    def xy(self) -> list[XY]:
        return [rgb_to_xy(*c) for c in self.rgb]

    @property
    def hex(self) -> list[str]:
        return ["#{:02x}{:02x}{:02x}".format(*c) for c in self.rgb]


PALETTES: dict[str, Palette] = {
    p.id: p
    for p in (
        Palette(
            "candle",
            "Candle-warm",
            "Kerzenwarm",
            ((255, 130, 30), (255, 95, 10), (255, 145, 40), (255, 70, 5), (255, 115, 20)),
            ("candle warm", "kerzen warm", "kerzenwarm", "candle", "kerzen", "kerze", "warm"),
        ),
        Palette(
            "sunset",
            "Sunset",
            "Sonnenuntergang",
            ((255, 120, 0), (255, 60, 30), (255, 30, 90), (190, 40, 170), (255, 40, 70)),
            ("sonnen untergang", "sonnenuntergang", "sunset", "abendrot"),
        ),
        Palette(
            "ocean",
            "Ocean",
            "Ozean",
            ((0, 70, 255), (0, 150, 255), (0, 220, 200), (0, 190, 120), (0, 120, 230)),
            ("ocean", "ozean", "meer", "sea"),
        ),
        Palette(
            "forest",
            "Forest",
            "Wald",
            ((20, 200, 40), (130, 220, 20), (210, 190, 10), (90, 210, 30), (0, 170, 90)),
            ("forest", "wald"),
        ),
        Palette(
            "party",
            "Party",
            "Party",
            ((255, 0, 0), (0, 60, 255), (255, 130, 0), (160, 0, 255), (0, 255, 40), (255, 0, 130)),
            ("party", "bunt", "colourful", "colorful"),
        ),
    )
}


@dataclass(frozen=True)
class Speed:
    id: str
    en: str
    de: str
    seconds: float
    """From one colour to the next."""
    words: tuple[str, ...]


SPEEDS: dict[str, Speed] = {
    s.id: s
    for s in (
        Speed("slow", "Slow", "Langsam", 30.0, ("slow", "slowly", "langsam", "ruhig", "calm")),
        Speed("medium", "Medium", "Mittel", 8.0, ("medium", "mittel", "normal")),
        Speed("lively", "Lively", "Lebhaft", 2.5, ("lively", "lebhaft", "fast", "schnell")),
    )
}
DEFAULT_PALETTE, DEFAULT_SPEED = "candle", "slow"

Gamut = tuple[XY, XY, XY]
GAMUT_C: Gamut = ((0.6915, 0.3083), (0.17, 0.7), (0.1532, 0.0475))
"""What current colour lamps can show, for one that does not say."""


def along(p: XY, a: XY, b: XY) -> tuple[float, float]:
    """(how far along a -> b the point nearest to p lies, 0..1; its distance to p)."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    length = dx * dx + dy * dy
    t = 0.0 if length == 0 else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / length))
    return t, ((p[0] - a[0] - t * dx) ** 2 + (p[1] - a[1] - t * dy) ** 2) ** 0.5


def clamp(p: XY, gamut: Gamut = GAMUT_C) -> XY:
    """The nearest colour the lamp can show: the bridge reports that one, not the one it was asked for."""
    sides = [(gamut[i], gamut[(i + 1) % 3]) for i in range(3)]
    turns = [(b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0]) for a, b in sides]
    if all(t >= 0 for t in turns) or all(t <= 0 for t in turns):
        return round(p[0], 4), round(p[1], 4)
    a, b = min(sides, key=lambda s: along(p, *s)[1])
    t, _ = along(p, a, b)
    return round(a[0] + t * (b[0] - a[0]), 4), round(a[1] + t * (b[1] - a[1]), 4)
