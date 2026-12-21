"""Briefing collectors for the sectioned brief's `parcels` and `money` sections. Both read a feature
service from `ctx.extra` (set in wiring: `mail_auto`, `contracts`); with the feature off they return None
and the section stays out of the brief."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from .collectors import CollectCtx, collector

MAX_PARCELS = 4
MAX_MONEY = 3
CONTRACT_DAYS = 14
"""Notice deadlines further away than this are not brief material."""


def _when(expected: str, today: date) -> str:
    if not expected:
        return "expected date unknown"
    d = date.fromisoformat(expected)
    if d == today:
        return "arrives today"
    if d == today + timedelta(days=1):
        return "arrives tomorrow"
    return f"arrives {d:%a} {d.day}."


def parcel_lines(rows: list[dict[str, Any]], today: date) -> list[str]:
    """One line per open parcel, due today first, then by day, undated last; capped with "and N more"."""
    today_iso = today.isoformat()

    def order(r: dict[str, Any]) -> tuple[int, str]:
        e = r.get("expected") or ""
        return (0 if e == today_iso else 2 if not e else 1, e)

    rows = sorted(rows, key=order)
    lines = [f"{r['shop']} — {_when(r.get('expected') or '', today)}" for r in rows[:MAX_PARCELS]]
    if len(rows) > MAX_PARCELS:
        lines.append(f"and {len(rows) - MAX_PARCELS} more")
    return lines


@collector("parcels")
async def parcels(ctx: CollectCtx, kind: str) -> Any:
    svc = ctx.extra.get("mail_auto")
    if svc is None:
        return None
    svc.expire()
    return parcel_lines(svc.store.open_deliveries(), ctx.now.date()) or None


def contract_lines(views: list[dict[str, Any]], days: int = CONTRACT_DAYS) -> list[str]:
    out = []
    for v in sorted(views, key=lambda v: v.get("notice_by") or ""):
        left = v.get("days_left")
        if v.get("cancelled_for") or v.get("ended") or not v.get("notice_by") or left is None or left > days:
            continue
        when = "today" if left <= 0 else "tomorrow" if left == 1 else f"in {left} days"
        out.append(f"Cancel {v['name']} by {v['notice_by']} ({when}) or it renews")
    return out


@collector("eat_soon")
async def eat_soon(ctx: CollectCtx, kind: str) -> Any:
    """One line for the `eatsoon` section: fridge items near or past their best-before (kitchen)."""
    svc = ctx.extra.get("kitchen")
    line = svc.eat_soon_line() if svc is not None else None
    return [line] if line else None


@collector("money")
async def money(ctx: CollectCtx, kind: str) -> Any:
    """Alerts only: contracts whose notice deadline is near (max 3 lines)."""
    lines: list[str] = []
    svc = ctx.extra.get("contracts")
    if svc is not None:
        lines += contract_lines(svc.views())
    return lines[:MAX_MONEY] or None
