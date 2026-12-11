"""Plan-usage alerts: (dedupe key, text) pairs; the caller sends each key once."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime

from ..usage.plan import LABELS, WARN_STATUSES, PlanView, RateLimit
from .render import fmt_reset

NIGHT_ACTIVE: Callable[[], bool] | None = None
"""Set by the night shift feature: True while a night runs or waits for a usage-limit reset."""

NIGHT_SUFFIX = " — night shift resumes after reset"


def plan_alerts(
    view: PlanView,
    rate_limits: list[RateLimit],
    alert_percent: float,
    now: datetime,
    night_active: bool | None = None,
) -> list[tuple[str, str]]:
    if night_active is None:
        night_active = bool(NIGHT_ACTIVE and NIGHT_ACTIVE())
    alerts: list[tuple[str, str]] = []
    covered: set[str] = set()
    ts = now.timestamp()
    for w in view.windows:
        if w.percent is None or w.stale_window or w.percent < alert_percent:
            continue
        if w.resets_at is not None and w.resets_at <= ts:
            continue
        covered.add(w.name)
        reset = fmt_reset(w.resets_at, now)
        suffix = f" (resets {reset})" if reset else ""
        alerts.append(
            (f"{w.name}:{w.resets_at}", f"⚠️ Claude plan: {w.label} window at {w.percent:.0f}%{suffix}")
        )
    for r in rate_limits:
        if r.status not in WARN_STATUSES or r.rate_limit_type in covered:
            continue
        if r.resets_at is not None and r.resets_at <= ts:
            continue
        label = LABELS.get(r.rate_limit_type, r.rate_limit_type)
        pct = f" at {r.utilization * 100:.0f}%" if r.utilization is not None else ""
        reset = fmt_reset(r.resets_at, now)
        suffix = f" (resets {reset})" if reset else ""
        if r.status == "rejected":
            text = f"🛑 Claude plan: {label} limit reached{pct}{suffix}"
            if night_active:
                text += NIGHT_SUFFIX
        else:
            text = f"⚠️ Claude plan: {label} approaching limit{pct}{suffix}"
        alerts.append((f"rl:{r.rate_limit_type}:{r.status}:{r.resets_at}", text))
    return alerts
