"""Daily usage chart (PNG, phone-readable): 14-day stacked bars by source + plan bars. Pillow only."""

from __future__ import annotations

import io
from datetime import date, datetime, timedelta
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from ..usage.plan import PlanView

W, H = 1000, 600
BG, FG, MUTED, GRID, TRACK = "#1e1f22", "#f2f3f5", "#9ea3ab", "#3a3c41", "#34363b"
SOURCES = (
    ("jarvis", "Jarvis", "#5b8def"),
    ("agent", "Agents", "#f0a030"),
    ("summary", "Summaries", "#4cc38a"),
)
_FONTS = (
    "/System/Library/Fonts/Helvetica.ttc",
    "/System/Library/Fonts/SFNS.ttf",
    "/Library/Fonts/Arial.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    # bare names: Pillow searches the OS font folders itself (C:\Windows\Fonts; the XDG font folders,
    # which covers distributions that keep DejaVu somewhere else than Debian does)
    "segoeui.ttf",
    "arial.ttf",
    "DejaVuSans.ttf",
)


def _font(size: int) -> Any:
    for path in _FONTS:
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    try:
        return ImageFont.load_default(size)
    except TypeError:  # very old Pillow
        return ImageFont.load_default()


def _pct_color(p: float) -> str:
    return "#e5534b" if p >= 90 else "#f0a030" if p >= 70 else "#4cc38a"


def make_chart(daily: list[dict[str, Any]], plan: PlanView, today: date, days: int = 14) -> bytes:
    """`daily` as from UsageStore.daily(); `today` is the local date of the last bar."""
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    f_title, f_mid, f_small = _font(34), _font(26), _font(22)

    dates = [today - timedelta(days=days - 1 - i) for i in range(days)]
    per: dict[str, dict[str, float]] = {x.isoformat(): {} for x in dates}
    for r in daily:
        if r["date"] in per:
            per[r["date"]][r["source"]] = per[r["date"]].get(r["source"], 0.0) + float(r["cost_usd"])
    totals = [sum(per[x.isoformat()].values()) for x in dates]
    top = max(max(totals), 0.01)
    step = next((s for s in (0.5, 1, 2, 5, 10, 20, 50, 100, 200, 500, 1000) if top / s <= 4), 1000)
    ymax = step * -(-top // step)

    d.text((30, 18), "Usage, API-equivalent $ / day", fill=FG, font=f_title)
    d.text((820, 26), f"14d: ${sum(totals):.2f}", fill=MUTED, font=f_mid)
    x0, x1, y0, y1 = 100, 970, 80, 360
    for i in range(0, 5):
        v = ymax * i / 4
        y = y1 - (y1 - y0) * i / 4
        d.line([(x0, y), (x1, y)], fill=GRID, width=1)
        d.text((x0 - 8, y), f"${v:g}" if v >= 10 else f"${v:.2f}", fill=MUTED, font=f_small, anchor="rm")
    slot = (x1 - x0) / days
    bw = slot * 0.7
    for i, x in enumerate(dates):
        bx = x0 + slot * i + (slot - bw) / 2
        y = y1
        for key, _, color in SOURCES:
            h = (y1 - y0) * per[x.isoformat()].get(key, 0.0) / ymax
            if h >= 1:
                d.rectangle([bx, y - h, bx + bw, y], fill=color)
                y -= h
        if i % 2 == days % 2 or i == days - 1:
            d.text((bx + bw / 2, y1 + 6), f"{x.day}.{x.month}.", fill=MUTED, font=f_small, anchor="ma")
    lx = x0
    for _, label, color in SOURCES:
        d.rectangle([lx, 402, lx + 18, 420], fill=color)
        d.text((lx + 26, 400), label, fill=FG, font=f_small)
        lx += 40 + int(d.textlength(label, font=f_small)) + 20

    y = 450
    for w in plan.windows:
        label = "5h" if w.name == "five_hour" else "7d"
        d.text((30, y), label, fill=FG, font=f_mid)
        d.rounded_rectangle([100, y + 2, 760, y + 38], radius=8, fill=TRACK)
        if w.percent is not None:
            p = max(0.0, min(100.0, w.percent))
            if p > 0:
                d.rounded_rectangle([100, y + 2, 100 + 660 * p / 100, y + 38], radius=8, fill=_pct_color(p))
            d.text((780, y), f"{p:.0f}%", fill=FG, font=f_mid)
            if w.resets_at:
                reset = datetime.fromtimestamp(w.resets_at)
                fmt = "%H:%M" if reset.date() == today else "%a %H:%M"
                d.text((870, y + 4), reset.strftime(fmt), fill=MUTED, font=f_small)
        else:
            d.text((780, y), "—", fill=MUTED, font=f_mid)
        y += 60
    if not plan.has_data:
        d.text((100, 490), "no plan data", fill=MUTED, font=f_small)
    d.text((30, 565), f"Plan usage · generated {datetime.now():%d.%m. %H:%M}", fill=MUTED, font=f_small)
    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=True)
    return buf.getvalue()
