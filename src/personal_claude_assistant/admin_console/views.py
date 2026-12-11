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
    if backup is not None and (backup.get("restore") or {}).get("ok") is False:
        out.append("restore test failed")
    if backup is not None and (backup.get("disk") or {}).get("low"):
        out.append(f"low disk space ({_num(backup['disk'].get('free_gb')):.1f} GB free)")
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
        "restart_needed": bool(_control(row).get("restart_needed")),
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
                "restart_needed": c["restart_needed"],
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


# ---- P3 monitor screens (numbers, states and job metadata only) -----------------------------------------

CHART_W, CHART_H = 600, 120


def _series(s: dict[str, Any], key: str, days: int) -> list[float]:
    v = (s.get("insights") or {}).get(key)
    return [_num(x) for x in v[-days:]] if isinstance(v, list) else []


def _add(total: list[float], part: list[float]) -> list[float]:
    if not part:
        return total
    if not total:
        return list(part)
    n = min(len(total), len(part))
    return [total[-n + i] + part[-n + i] for i in range(n)]


def bars(values: list[float], days: list[str], unit: str = "") -> dict[str, Any]:
    """Inline-SVG bar geometry for one series (one bar per day, a tooltip per bar)."""
    n = len(values)
    top = max(values, default=0) or 1.0
    slot = CHART_W / max(n, 1)
    width = max(2.0, slot - 2)  # a 2px gap between bars
    out = []
    for i, v in enumerate(values):
        h = 0 if v <= 0 else max(2.0, v / top * (CHART_H - 4))
        label = f"${v:.2f}" if unit == "$" else f"{int(v)}"
        out.append({"x": round(i * slot + 1, 1), "y": round(CHART_H - h, 1), "w": round(width, 1),
                    "h": round(h, 1), "tip": f"{days[i] if i < len(days) else ''}: {label}"})  # fmt: skip
    return {"bars": out, "w": CHART_W, "h": CHART_H, "max": top, "total": sum(values),
            "first": days[0] if days else "", "last": days[-1] if days else ""}  # fmt: skip


def insights(rows: list[dict[str, Any]], days: int = 7) -> dict[str, Any]:
    """Spend, runs, sub-agent runs and notifications per instance over the last `days` days."""
    days = 30 if days >= 30 else 7
    per = []
    total_spend: list[float] = []
    total_agent: list[float] = []
    total_sent: list[float] = []
    dates: list[str] = []
    for r in rows:
        s = r.get("summary") or {}
        ins = s.get("insights") or {}
        if isinstance(ins.get("days"), list) and len(ins["days"]) > len(dates):
            dates = [str(d) for d in ins["days"]]
        spend = _series(s, "spend", days) or [_num(x) for x in (s.get("usage_7d") or [])][-days:]
        runs, agent = _series(s, "runs", days), _series(s, "agent_runs", days)
        sent, held = _series(s, "notices_sent", days), _series(s, "notices_held", days)
        total_spend, total_agent, total_sent = (
            _add(total_spend, spend),
            _add(total_agent, agent),
            _add(total_sent, sent),
        )
        per.append({
            "name": r.get("name", ""), "role": r.get("role") or "", "status": status_of(r),
            "has_data": bool(ins) or bool(spend),
            "spend": round(sum(spend), 2), "avg": round(sum(spend) / len(spend), 2) if spend else 0.0,
            "runs": int(sum(runs)), "agent_runs": int(sum(agent)),
            "sent": int(sum(sent)), "held": int(sum(held)),
            "by_kind": sorted(((k, int(_num(v))) for k, v in (ins.get("notices_by_kind") or {}).items()),
                              key=lambda kv: -kv[1]),
        })  # fmt: skip
    dates = dates[-days:]
    return {
        "days": days,
        "instances": per,
        "spend": bars(total_spend, dates, "$"),
        "agent_runs": bars(total_agent, dates),
        "notices": bars(total_sent, dates),
    }


def agents(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Per instance: queued / running / waiting counts and the latest jobs' metadata (never content)."""
    from ..instances.ops import JOB_FIELDS

    out = []
    for r in rows:
        j = (r.get("summary") or {}).get("jobs")
        j = j if isinstance(j, dict) else None
        recent = [
            {k: x.get(k) for k in JOB_FIELDS} for x in (j or {}).get("recent") or [] if isinstance(x, dict)
        ]
        out.append({
            "name": r.get("name", ""), "role": r.get("role") or "", "status": status_of(r),
            "known": j is not None,
            "queued": int(_num((j or {}).get("queued"))), "running": int(_num((j or {}).get("running"))),
            "waiting": int(_num((j or {}).get("waiting"))), "recent": recent,
        })  # fmt: skip
    return out


def security(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Per instance: last security scan, backup, restore test and disk watch (states and times only)."""
    out = []
    for r in rows:
        s = r.get("summary") or {}
        sec = s.get("security") if isinstance(s.get("security"), dict) else None
        b = s.get("backup") if isinstance(s.get("backup"), dict) else None
        out.append({
            "name": r.get("name", ""), "role": r.get("role") or "", "status": status_of(r),
            "scan": sec, "backup": b, "update": s.get("update_check"),
            "restore": (b or {}).get("restore"), "disk": (b or {}).get("disk"),
        })  # fmt: skip
    return out


SECRET_FIELDS = ("name", "group", "kind", "set", "changed")


def secrets(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Per instance: which keys / credential files are set, with their last-changed time. Only the known
    fields are copied (and ``set`` is forced to a bool), so a value can never travel through this view."""
    out = []
    for e in entries:
        reply = e.get("reply") if isinstance(e.get("reply"), dict) else None
        items = []
        for it in (reply or {}).get("items") or []:
            if not isinstance(it, dict):
                continue
            row = {k: it.get(k) for k in SECRET_FIELDS}
            row["set"] = bool(row["set"])
            row["changed"] = str(row["changed"])[:25] if row["changed"] else None
            for k in ("name", "group", "kind"):
                row[k] = str(row[k] or "")[:60]
            items.append(row)
        out.append({
            "name": str(e.get("name", "")), "role": str(e.get("role", "")), "error": str(e.get("error", "")),
            "known": reply is not None, "entries": items,
            "missing": [str(m)[:120] for m in (reply or {}).get("missing") or []],
        })  # fmt: skip
    return out


def audit(entries: list[Any], q: str = "", actor: str = "", action: str = "") -> dict[str, Any]:
    """Audit rows filtered by free text (target/result), actor prefix and action prefix."""
    q, actor, action = q.strip().lower(), actor.strip().lower(), action.strip().lower()
    rows = []
    for e in entries:
        d = e.as_dict() if hasattr(e, "as_dict") else dict(e)
        if actor and not str(d["actor"]).lower().startswith(actor):
            continue
        if action and not str(d["action"]).lower().startswith(action):
            continue
        if q and q not in f"{d['target']} {d['result']} {d['detail']}".lower():
            continue
        rows.append(d)
    all_rows = [e.as_dict() if hasattr(e, "as_dict") else dict(e) for e in entries]
    return {
        "entries": rows,
        "actors": sorted({str(d["actor"]).split(":")[0] for d in all_rows}),
        "actions": sorted({str(d["action"]) for d in all_rows}),
    }
