"""View models for the console, built only from ``instances/ops.overview`` rows (counts-only summaries)
and the registry. Nothing here reads another instance's data directly."""

from __future__ import annotations

from typing import Any

from ..instances.ops import _uptime

NEEDS_ACTION = ("needs_action", "error")


def _num(v: Any) -> float:
    return float(v) if isinstance(v, int | float) and not isinstance(v, bool) else 0.0


def ago(ts: float | None, now: float) -> str:
    if not ts:
        return "never"
    s = max(0, int(now - ts))
    for unit, n in (("d", 86400), ("h", 3600), ("min", 60)):
        if s >= n:
            return f"{s // n} {unit} ago"
    return "just now"


def status_of(row: dict[str, Any]) -> str:
    if not row.get("enabled", True):
        return "disabled"
    return "up" if row.get("up") else "down"


def issues(row: dict[str, Any]) -> list[str]:
    """Short lines for "Needs attention" (counts, states and service names only)."""
    s = row.get("summary") or {}
    out: list[str] = []
    if status_of(row) == "down":
        out.append("not responding")
    errors = int(_num(s.get("errors_24h")))
    if errors:
        kinds = int(_num(s.get("error_kinds_24h")))
        out.append(
            f"{errors} error{'s' if errors != 1 else ''} in 24 h ({kinds} kind{'s' if kinds != 1 else ''})"
        )
    failing = int(_num(s.get("doctor_failing")))
    if failing:
        out.append(f"{failing} self-check{'s' if failing != 1 else ''} failing")
    for name, c in sorted((s.get("connections") or {}).items()):
        if c.get("state") in NEEDS_ACTION:
            out.append(f"connection {name}: needs action")
    backup = s.get("backup")
    if backup is not None and not backup.get("ok"):
        out.append("backup is not healthy")
    sec = s.get("security") or {}
    if int(_num(sec.get("new"))):
        out.append(f"security scan: {int(_num(sec.get('new')))} new finding(s)")
    return out


def card(row: dict[str, Any]) -> dict[str, Any]:
    s = row.get("summary") or {}
    spend, cap = _num(s.get("budget_spent_usd")), s.get("budget_cap_usd")
    feats = s.get("features") or {}
    conns = s.get("connections") or {}
    states: dict[str, int] = {}
    for c in conns.values():
        states[c.get("state", "off")] = states.get(c.get("state", "off"), 0) + 1
    return {
        "name": row.get("name", ""),
        "person": row.get("person") or "",
        "role": row.get("role") or "",
        "port": row.get("port"),
        "status": status_of(row),
        "version": s.get("version") or "",
        "uptime": _uptime(s.get("uptime_s")) if s.get("uptime_s") is not None else "",
        "errors_24h": int(_num(s.get("errors_24h"))),
        "jobs_active": int(_num(s.get("jobs_active"))),
        "doctor_failing": int(_num(s.get("doctor_failing"))),
        "spend": round(spend, 2),
        "cap": cap if isinstance(cap, int | float) and cap else None,
        "budget_pct": min(100, round(spend / cap * 100)) if isinstance(cap, int | float) and cap else None,
        "devices_count": s.get("devices_count")
        if s.get("devices_count") is not None
        else len(s.get("app_versions") or []),
        "app_versions": sorted(set(s.get("app_versions") or [])),
        "features_on": sum(1 for v in feats.values() if v),
        "features_total": len(feats),
        "connections": states,
        "backup": s.get("backup"),
        "security": s.get("security"),
        "usage_7d": s.get("usage_7d") or [],
        "issues": issues(row),
    }


def overview(rows: list[dict[str, Any]]) -> dict[str, Any]:
    cards = [card(r) for r in rows]
    running = [c for c in cards if c["status"] != "disabled"]
    backups = [c["backup"] for c in cards if c["backup"] is not None]
    scans = [c["security"] for c in cards if c["security"]]
    return {
        "kpis": {
            "up": sum(1 for c in running if c["status"] == "up"),
            "total": len(running),
            "spend": round(sum(c["spend"] for c in cards), 2),
            "cap": round(sum(c["cap"] or 0 for c in cards), 2) or None,
            "errors": sum(c["errors_24h"] for c in cards),
            "jobs": sum(c["jobs_active"] for c in cards),
            "backups_ok": all(b.get("ok") for b in backups) if backups else None,
            "security_new": sum(int(_num(s.get("new"))) for s in scans) if scans else None,
        },
        "instances": cards,
        "attention": [(c["name"], line) for c in cards for line in c["issues"]],
    }


def users(rows: list[dict[str, Any]], shared: dict[str, list[str]]) -> list[dict[str, Any]]:
    out = []
    for r in rows:
        c = card(r)
        out.append(
            {
                **{k: c[k] for k in ("name", "person", "role", "port", "status", "version", "uptime")},
                "devices_count": c["devices_count"],
                "app_versions": c["app_versions"],
                "share_points": sorted(f for f, members in shared.items() if c["name"] in members),
                "restart_needed": bool(_control(r).get("restart_needed")),
            }
        )
    return out


def menubar(rows: list[dict[str, Any]], limit: int = 5) -> dict[str, Any]:
    ov = overview(rows)
    k = ov["kpis"]
    return {
        "up": k["up"],
        "total": k["total"],
        "issues": len(ov["attention"]),
        "spend_usd": k["spend"],
        "cap_usd": k["cap"],
        "instances": [
            {
                "name": c["name"],
                "role": c["role"],
                "status": c["status"],
                "spend": c["spend"],
                "cap": c["cap"],
            }
            for c in ov["instances"]
        ],
        "needs": [f"{name}: {line}" for name, line in ov["attention"][:limit]],
    }


# ---- P2 control screens (settings names, values and states only) ---------------------------------------


def _control(row: dict[str, Any]) -> dict[str, Any]:
    c = (row.get("summary") or {}).get("control")
    return c if isinstance(c, dict) else {}


def _columns(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {"name": r.get("name", ""), "role": r.get("role") or "", "status": status_of(r),
         "restart_needed": bool(_control(r).get("restart_needed"))}
        for r in rows
    ]  # fmt: skip


def features(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Feature x instance matrix: loaded state, pending override (after restart), locked ones marked."""
    from ..instances.overrides import LOCKED_FEATURES

    names = sorted({f for r in rows for f in ((r.get("summary") or {}).get("features") or {})})
    out_rows = []
    for f in names:
        cells = []
        for r in rows:
            feats = (r.get("summary") or {}).get("features") or {}
            pending = (_control(r).get("overrides") or {}).get(f"{f}.enabled")
            cells.append({"instance": r.get("name", ""), "known": f in feats, "on": bool(feats.get(f)),
                          "pending": pending})  # fmt: skip
        out_rows.append({"feature": f, "locked": f in LOCKED_FEATURES, "cells": cells})
    return {"instances": _columns(rows), "rows": out_rows}


def permissions(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for col, r in zip(_columns(rows), rows, strict=True):
        c = _control(r)
        perms = c.get("perms") if isinstance(c.get("perms"), dict) else None
        pending = {k: v for k, v in (c.get("overrides") or {}).items() if not k.endswith(".enabled")}
        out.append({**col, "perms": perms, "pending": pending})
    return out


def connections(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Connection x instance matrix: state and last sync only (never accounts, calendars or data)."""
    names = sorted({c for r in rows for c in ((r.get("summary") or {}).get("connections") or {})})
    out_rows = []
    for n in names:
        cells = []
        for r in rows:
            conn = ((r.get("summary") or {}).get("connections") or {}).get(n)
            cells.append({"instance": r.get("name", ""), "state": conn.get("state") if conn else None,
                          "last_sync": conn.get("last_sync") if conn else None})  # fmt: skip
        out_rows.append({"service": n, "cells": cells})
    return {"instances": _columns(rows), "rows": out_rows}
