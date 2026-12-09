"""Text output for the portfolio: Discord table, briefing lines and a compact form for the model."""

from __future__ import annotations

from .calc import PositionView, Snapshot, Totals, fmt_qty

SYMBOLS = {"EUR": "€", "USD": "$", "GBP": "£"}
MINUS = "−"


def _n(v: float, digits: int = 2) -> str:
    return f"{v:,.{digits}f}".replace("-", MINUS)


def money(v: float, cur: str, signed: bool = False) -> str:
    sign = ("+" if v >= 0 else MINUS) if signed else (MINUS if v < 0 else "")
    sym = SYMBOLS.get(cur)
    body = f"{abs(v):,.2f}"
    return f"{sign}{sym}{body}" if sym else f"{sign}{body} {cur}".rstrip()


def spct(p: float | None, digits: int = 2) -> str:
    if p is None:
        return "–"
    return f"{'+' if p >= 0 else MINUS}{abs(p):.{digits}f} %"


def _arrow(p: float | None) -> str:
    return "" if p is None else ("▲ " if p >= 0 else "▼ ")


# --- briefing -----------------------------------------------------------------------------------


def _watch_line(v: PositionView, weekly: bool) -> str:
    if v.price is None:
        return f"{v.name}: unavailable"
    p, label = (v.week_pct, "over 5 days") if weekly else (v.day_pct, "vs. prev. close")
    head = f"{v.name}: {v.price:.2f} {v.currency}".rstrip()
    return head if p is None else f"{_arrow(p)}{head} ({spct(p)} {label})"


def _holding_line(v: PositionView, weekly: bool) -> str:
    if v.price is None:
        return f"{v.name}: unavailable"
    change = f"day {spct(v.day_pct)}, week {spct(v.week_pct)}" if weekly else spct(v.day_pct)
    head = f"{_arrow(v.day_pct)}{v.name}: {v.price:.2f} {v.currency}".rstrip()
    return f"{head} ({change}) · P/L {money(v.pl or 0.0, v.currency, True)} ({spct(v.pl_pct)})"


def total_line(t: Totals, weekly: bool = False, label: str = "Total") -> str:
    parts = [
        f"{label}: {money(t.value, t.currency)}",
        f"P/L {money(t.pl, t.currency, True)} ({spct(t.pl_pct)})",
        f"day {money(t.day_abs, t.currency, True)} ({spct(t.day_pct)})",
    ]
    if weekly:
        parts.append(f"week {money(t.week_abs, t.currency, True)} ({spct(t.week_pct)})")
    if t.realized:
        parts.append(f"realized {money(t.realized, t.currency, True)}")
    return " · ".join(parts)


def briefing_lines(snap: Snapshot, weekly: bool = False) -> list[str]:
    lines = [_holding_line(v, weekly) for v in snap.held]
    multi = len(snap.totals) > 1
    for t in snap.totals:
        if t.priced:
            lines.append(total_line(t, weekly, f"Total {t.currency}" if multi else "Total"))
    lines += [_watch_line(v, weekly) for v in snap.watch]
    return lines


# --- Discord table ------------------------------------------------------------------------------


def _grid(rows: list[list[str]]) -> list[str]:
    widths = [max(len(r[i]) for r in rows) for i in range(len(rows[0]))]
    out = []
    for r in rows:
        cells = [c.ljust(w) if i == 0 else c.rjust(w) for i, (c, w) in enumerate(zip(r, widths, strict=True))]
        out.append("  ".join(cells))
    return out


def _short(name: str, n: int = 14) -> str:
    return name if len(name) <= n else name[: n - 1] + "…"


def table(snap: Snapshot) -> str:
    held = snap.held
    out: list[str] = []
    if held:
        curs = {v.currency for v in held}
        sym = SYMBOLS.get(next(iter(curs)), next(iter(curs))) if len(curs) == 1 else ""
        rows = [["Name", "Qty", "Einstand", "Price", "Value", f"P/L {sym}".rstrip(), "P/L %", "Day"]]
        for v in held:
            if v.price is None:
                rows.append([_short(v.name), fmt_qty(v.quantity), _n(v.avg_cost), "n/a", "", "", "", ""])
                continue
            rows.append(
                [
                    _short(v.name),
                    fmt_qty(v.quantity),
                    _n(v.avg_cost),
                    _n(v.price),
                    _n(v.value or 0.0),
                    ("+" if (v.pl or 0) >= 0 else "") + _n(v.pl or 0.0),
                    spct(v.pl_pct, 1).replace(" ", ""),
                    spct(v.day_pct, 1).replace(" ", ""),
                ]
            )
        out.append("```\n" + "\n".join(_grid(rows)) + "\n```")
        multi = len(snap.totals) > 1
        for t in snap.totals:
            if t.priced or t.realized:
                out.append(total_line(t, label=f"Total {t.currency}" if multi else "Total"))
            if t.missing:
                out.append(f"({t.missing} position(s) without a quote left out)")
    else:
        out.append("No holdings. Add one with `/portfolio set <symbol|ISIN> <qty> <einstand>`.")
        realized = [t for t in snap.totals if t.realized]
        out += [f"Realized: {money(t.realized, t.currency, True)}" for t in realized]
    if snap.watch:
        out.append("Watchlist: " + " · ".join(_watch_line(v, False) for v in snap.watch))
    return "\n".join(out)


def compact(snap: Snapshot) -> str:
    """Token-light text for the model."""
    lines = []
    for v in snap.held:
        px = "n/a" if v.price is None else f"{v.price:.2f}"
        pl = "" if v.pl is None else f" pl={v.pl:+.2f}({(v.pl_pct or 0):+.1f}%) day={(v.day_pct or 0):+.1f}%"
        lines.append(f"{v.symbol} {v.name}: {fmt_qty(v.quantity)}@{v.avg_cost:.2f} px={px} {v.currency}{pl}")
    lines += [total_line(t) for t in snap.totals if t.priced or t.realized]
    lines += [f"watch {v.symbol}: {_watch_line(v, False)}" for v in snap.watch]
    return "\n".join(lines) or "Portfolio empty."
