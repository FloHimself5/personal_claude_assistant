"""Server-rendered inline SVG charts (themed via CSS classes, no JS)."""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence

from markupsafe import Markup, escape

W, H = 700, 230
LEFT, RIGHT, TOP, BOTTOM = 52, 8, 10, 28


def _nice_max(v: float) -> float:
    if v <= 0:
        return 1.0
    mag = 10 ** math.floor(math.log10(v))
    for m in (1, 2, 2.5, 5, 10):
        if v <= m * mag * (1 + 1e-9):
            return m * mag
    return 10 * mag


def stacked_bars(
    days: Sequence[str],
    series: Sequence[str],
    values: dict[tuple[str, str], float],
    fmt: Callable[[float], str],
    label: str,
) -> Markup:
    """Stacked bar per day. `days` are ISO dates; colours come from CSS classes `.c0`..`.c5`."""
    totals = {d: sum(values.get((d, s), 0.0) for s in series) for d in days}
    top = _nice_max(max(totals.values(), default=0.0))
    pw, ph = W - LEFT - RIGHT, H - TOP - BOTTOM
    step = pw / max(len(days), 1)
    bw = step * 0.64
    parts = [
        f'<svg class="chart" width="{W}" height="{H}" viewBox="0 0 {W} {H}" '
        f'role="img" aria-label="{escape(label)}" preserveAspectRatio="xMidYMid meet">'
    ]
    for frac in (0, 0.5, 1):
        y = TOP + ph * (1 - frac)
        parts.append(f'<line class="grid" x1="{LEFT}" x2="{W - RIGHT}" y1="{y:.1f}" y2="{y:.1f}"/>')
        parts.append(
            f'<text class="axis" x="{LEFT - 6}" y="{y + 4:.1f}" text-anchor="end">'
            f"{escape(fmt(top * frac))}</text>"
        )
    for i, d in enumerate(days):
        x = LEFT + i * step + (step - bw) / 2
        y = TOP + ph
        for si, s in enumerate(series):
            v = values.get((d, s), 0.0)
            if v <= 0:
                continue
            h = ph * v / top
            y -= h
            parts.append(
                f'<rect class="seg c{si % 6}" x="{x:.1f}" y="{y:.1f}" width="{bw:.1f}" height="{h:.1f}">'
                f"<title>{escape(d)} · {escape(s)}: {escape(fmt(v))}</title></rect>"
            )
        if len(days) <= 7 or i % 2 == (len(days) - 1) % 2:
            parts.append(
                f'<text class="axis" x="{x + bw / 2:.1f}" y="{H - 10}" text-anchor="middle">'
                f"{escape(d[8:10])}.{escape(d[5:7])}.</text>"
            )
    if not any(totals.values()):
        parts.append(f'<text class="axis" x="{W / 2}" y="{H / 2}" text-anchor="middle">No data</text>')
    parts.append("</svg>")
    return Markup("".join(parts))


def line_chart(days: Sequence[str], points: dict[str, float], label: str) -> Markup:
    """Percent (0..100) line over days; missing days leave a gap."""
    w, h, pad = 700, 90, 8
    n = max(len(days) - 1, 1)
    xy = [
        (pad + (w - 2 * pad) * i / n, h - pad - (h - 2 * pad) * min(max(points[d], 0), 100) / 100, d)
        for i, d in enumerate(days)
        if d in points
    ]
    parts = [
        f'<svg class="chart line" width="{w}" height="{h}" viewBox="0 0 {w} {h}" '
        f'role="img" aria-label="{escape(label)}" preserveAspectRatio="xMidYMid meet">',
        f'<line class="grid" x1="{pad}" x2="{w - pad}" y1="{h - pad}" y2="{h - pad}"/>',
    ]
    if len(xy) > 1:
        pts = " ".join(f"{x:.1f},{y:.1f}" for x, y, _ in xy)
        parts.append(f'<polyline class="trend" points="{pts}"/>')
    for x, y, d in xy:
        parts.append(
            f'<circle class="dot" cx="{x:.1f}" cy="{y:.1f}" r="3">'
            f"<title>{escape(d)}: {points[d]:.0f}%</title></circle>"
        )
    if not xy:
        parts.append(f'<text class="axis" x="{w / 2}" y="{h / 2}" text-anchor="middle">No data</text>')
    parts.append("</svg>")
    return Markup("".join(parts))


def trend_chart(
    days: Sequence[str], points: dict[str, float], label: str, fmt: Callable[[float], str]
) -> Markup:
    """Value line over days on an auto-scaled axis (min..max of the data); missing days leave no dot."""
    w, h, left, pad = 700, 160, 52, 10
    vals = [points[d] for d in days if d in points]
    parts = [
        f'<svg class="chart trendc" width="{w}" height="{h}" viewBox="0 0 {w} {h}" '
        f'role="img" aria-label="{escape(label)}" preserveAspectRatio="xMidYMid meet">'
    ]
    if not vals:
        parts.append(f'<text class="axis" x="{w / 2}" y="{h / 2}" text-anchor="middle">No data</text></svg>')
        return Markup("".join(parts))
    lo, hi = min(vals), max(vals)
    span = (hi - lo) or max(abs(hi) * 0.1, 1.0)
    lo, hi = lo - span * 0.1, hi + span * 0.1
    n = max(len(days) - 1, 1)

    def y_of(v: float) -> float:
        return pad + (h - 2 * pad) * (1 - (v - lo) / (hi - lo))

    for v in (lo + (hi - lo) * f for f in (0.1, 0.5, 0.9)):
        y = y_of(v)
        parts.append(f'<line class="grid" x1="{left}" x2="{w - pad}" y1="{y:.1f}" y2="{y:.1f}"/>')
        parts.append(
            f'<text class="axis" x="{left - 6}" y="{y + 4:.1f}" text-anchor="end">{escape(fmt(v))}</text>'
        )
    xy = [(left + (w - left - pad) * i / n, y_of(points[d]), d) for i, d in enumerate(days) if d in points]
    if len(xy) > 1:
        parts.append(f'<polyline class="trend" points="{" ".join(f"{x:.1f},{y:.1f}" for x, y, _ in xy)}"/>')
    for x, y, d in xy:
        parts.append(
            f'<circle class="dot" cx="{x:.1f}" cy="{y:.1f}" r="2.5">'
            f"<title>{escape(d)}: {escape(fmt(points[d]))}"
            "</title></circle>"
        )
    for i in (0, len(days) - 1):
        x = left + (w - left - pad) * i / n
        anchor = "start" if i == 0 else "end"
        parts.append(
            f'<text class="axis" x="{x:.1f}" y="{h - 1}" text-anchor="{anchor}">{escape(days[i])}</text>'
        )
    parts.append("</svg>")
    return Markup("".join(parts))
