"""View models for the console, built only from ``instances/ops.overview`` rows (counts-only summaries)
and the registry. Nothing here reads another instance's data directly."""

from __future__ import annotations

import zlib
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
        "jobs_active": max(k["jobs"], sum(a["running"] + a["waiting"] + a["queued"] for a in agents(rows))),
        "jobs": active_jobs(rows)[:limit],
    }


ACTIVE_JOBS = ("running", "waiting", "queued")


def active_jobs(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Running, waiting and queued jobs of every instance: id, agent, status only (for the menu bar)."""
    out = []
    for a in agents(rows):
        for j in a["recent"]:
            if j.get("status") in ACTIVE_JOBS:
                out.append({"instance": a["name"], "id": str(j.get("id") or ""),
                            "agent": str(j.get("agent") or ""), "status": str(j.get("status"))})  # fmt: skip
    order = {s: i for i, s in enumerate(ACTIVE_JOBS)}
    return sorted(out, key=lambda j: order.get(j["status"], 9))


# ---- P2 control screens (settings names, values and states only) ---------------------------------------


def _control(row: dict[str, Any]) -> dict[str, Any]:
    c = (row.get("summary") or {}).get("control")
    return c if isinstance(c, dict) else {}


def _columns(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {"name": r.get("name", ""), "role": r.get("role") or "", "status": status_of(r),
         "restart_needed": bool(_control(r).get("restart_needed")), "pending_n": len(pending_changes(r))}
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
        changed = any(
            c["known"] and c["pending"] is not None and bool(c["pending"]) != c["on"] for c in cells
        )
        out_rows.append({"feature": f, "locked": f in LOCKED_FEATURES, "cells": cells, "changed": changed,
                         "label": feature_label(f), "group": feature_group(f)})  # fmt: skip
    groups = [
        {"group": g, "rows": [r for r in out_rows if r["group"] == g]}
        for g in GROUP_ORDER
        if any(r["group"] == g for r in out_rows)
    ]
    return {"instances": _columns(rows), "rows": out_rows, "groups": groups}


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


# ---- layout: sidebar, needs-attention items, pending changes, feature groups ----------------------------

FEATURE_GROUPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Daily life", ("routines", "reminders", "kitchen", "mealplan", "lists", "notes", "ideas", "birthdays",
                    "memo", "capture", "learned", "learning", "workouts", "care", "jokes")),
    ("Money and papers", ("expenses", "contracts", "paperwork", "lidl")),
    ("Home and travel", ("smarthome", "transit", "driving", "commute", "location", "parking", "warnings",
                         "spotify")),
    ("Services", ("calendar", "connections", "mail_listener", "mail_triage", "messages", "media", "tts",
                  "library", "files", "notify", "notifications", "app", "discord_board", "desktop",
                  "device_actions", "us")),
    ("Health", ("health", "health_weekly")),
    ("Assistant", ("delegation", "context", "credits", "fastpath", "usersettings", "nightshift", "feedback",
                   "regression", "claude_login")),
    ("System", ("dashboard", "admin_console", "instance", "security", "backup", "logging", "debugger",
                "doctor", "connectivity", "update_canary")),
)  # fmt: skip
FEATURE_LABELS = {
    "routines": "Morning briefing", "kitchen": "Kitchen and shopping", "mealplan": "Meal plan",
    "smarthome": "Smart home", "transit": "Public transport", "driving": "Driving times",
    "mail_listener": "Mail listener", "mail_triage": "Mail triage", "tts": "Voice replies",
    "discord_board": "Discord board", "device_actions": "Phone actions", "health_weekly": "Weekly health",
    "usersettings": "Settings from chat", "nightshift": "Night shift", "claude_login": "Claude login",
    "update_canary": "Update canary", "admin_console": "Admin console", "warnings": "Weather warnings",
    "lidl": "Lidl receipts", "us": "Shared space", "app": "Phone app", "delegation": "Sub-agents",
    "context": "Day facts", "credits": "Credits", "fastpath": "Fast path", "notify": "Web push",
}  # fmt: skip
GROUP_ORDER = [g for g, _ in FEATURE_GROUPS] + ["Plugins", "Other"]


def feature_label(name: str) -> str:
    if name.startswith("plugins."):
        return f"Plugin: {name.split('.', 1)[1].replace('_', ' ')}"
    return FEATURE_LABELS.get(name) or name.replace("_", " ").capitalize()


def feature_group(name: str) -> str:
    if name.startswith("plugins."):
        return "Plugins"
    return next((g for g, names in FEATURE_GROUPS if name in names), "Other")


def shown(v: Any) -> str:
    """A setting value as text (lists joined, None as "none")."""
    if isinstance(v, bool):
        return "on" if v else "off"
    if isinstance(v, list):
        return ", ".join(str(x) for x in v) or "none"
    return "none" if v is None else str(v)


PERM_FIELDS = {
    "agent.user_models": "user_models",
    "delegation.user_enabled_tools": "user_enabled_tools",
    "agent.daily_budget_usd": "daily_budget_usd",
    "delegation.max_concurrent": "max_concurrent",
}
PERM_NAMES = {
    "agent.user_models": "Models",
    "delegation.user_enabled_tools": "Sub-agent tools",
    "agent.daily_budget_usd": "Daily budget",
    "delegation.max_concurrent": "Sub-agents at once",
}


def pending_changes(row: dict[str, Any]) -> list[dict[str, Any]]:
    """Overrides that differ from what the running instance loaded: they apply at the next restart."""
    c = _control(row)
    feats = (row.get("summary") or {}).get("features") or {}
    perms = c.get("perms") if isinstance(c.get("perms"), dict) else {}
    out = []
    for key, value in sorted((c.get("overrides") or {}).items()):
        if key.endswith(".enabled"):
            name = key[: -len(".enabled")]
            if name in feats and bool(feats[name]) == bool(value):
                continue
            out.append({"key": key, "label": feature_label(name), "to": shown(value), "kind": "feature"})
        elif key in PERM_FIELDS:
            if perms and perms.get(PERM_FIELDS[key]) == value:
                continue
            out.append({"key": key, "label": PERM_NAMES[key], "to": shown(value), "kind": "perm"})
    return out


def attention_items(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """ "Needs you" rows with where to go: issues first, then restarts waiting for the admin."""
    out = []
    for r in rows:
        name = str(r.get("name", ""))
        person = f"/admin/people/{name}"
        for line in issues(r):
            if line.startswith("connection "):
                href, go = f"{person}/connections", "Open connections"
            elif line.startswith(("backup", "restore", "low disk", "security")):
                href, go = "/admin/system/health", "Open health"
            else:
                href, go = person, f"Open {name}"
            tone = "bad" if line == "not responding" or "fail" in line or "error" in line else "warn"
            out.append({"name": name, "line": line, "href": href, "go": go, "tone": tone})
        if _control(r).get("restart_needed"):
            n = len(pending_changes(r))
            line = (f"{n} change{'s wait' if n != 1 else ' waits'} for a restart" if n
                    else "settings changed; waits for a restart")  # fmt: skip
            out.append({"name": name, "line": line, "href": person, "go": "Review…", "tone": "warn"})
    return out


def nav(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """The sidebar: Overview, one entry per person, Compare, Activity, System (with count badges)."""
    cards = [card(r) for r in rows]
    items = attention_items(rows)
    per_person: dict[str, int] = {}
    for it in items:
        per_person[it["name"]] = per_person.get(it["name"], 0) + 1
    people = [
        {"key": f"people/{c['name']}", "label": c["name"], "href": f"/admin/people/{c['name']}",
         "person": True, "sub": "admin" if c["role"] == "admin" else "",
         "badge": per_person.get(c["name"], 0), "tone": "warn", "badge_title": "needs attention",
         "status": c["status"]}
        for c in cards
    ]  # fmt: skip
    needs_action = sum(n for c in cards for s, n in c["connections"].items() if s in NEEDS_ACTION)
    jobs = sum(c["jobs_active"] for c in cards)
    health = sum(1 for it in items if it["href"] == "/admin/system/health")

    def item(
        key: str, label: str, ico: str, badge: int = 0, tone: str = "", title: str = ""
    ) -> dict[str, Any]:
        return {"key": key, "label": label, "href": f"/admin/{key}", "icon": ico, "badge": badge,
                "tone": tone, "badge_title": title, "person": False, "sub": ""}  # fmt: skip

    overview_item = item("overview", "Overview", "overview", len(items), "warn", "need you")
    overview_item["href"] = "/admin"
    return {
        "groups": [
            {"title": "", "items": [overview_item]},
            {"title": "People", "items": people},
            {
                "title": "Compare",
                "items": [
                    item("compare/features", "Features", "features"),
                    item("compare/permissions", "Permissions", "permissions"),
                    item(
                        "compare/connections",
                        "Connections",
                        "connections",
                        needs_action,
                        "warn",
                        "need action",
                    ),
                ],
            },
            {
                "title": "Activity",
                "items": [
                    item("activity/jobs", "Jobs", "jobs", jobs, "acc", "active"),
                    item("activity/usage", "Usage", "usage"),
                    item("activity/audit", "Audit log", "audit"),
                ],
            },
            {
                "title": "System",
                "items": [
                    item("system/health", "Health", "health", health, "bad", "problems"),
                    item("system/updates", "Updates", "updates"),
                    item("system/devices", "This Mac & devices", "devices"),
                ],
            },
        ],  # fmt: skip
        "attention": len(items),
    }


def when(iso: Any, now: float | None = None) -> str:
    """ISO time -> short local time: "today 10:00", "yesterday 08:15", "1 Dec 10:00", "1 Dec 2025"."""
    from datetime import datetime

    if not iso:
        return "–"
    try:
        t = datetime.fromisoformat(str(iso))
    except ValueError:
        return str(iso)[:16].replace("T", " ")
    if t.tzinfo is not None:
        t = t.astimezone()
    today = datetime.fromtimestamp(now).date() if now is not None else datetime.now().date()
    if len(str(iso)) <= 10:  # a date only
        return f"{t.day} {t.strftime('%b')}" + (f" {t.year}" if t.year != today.year else "")
    hm = t.strftime("%H:%M")
    days = (today - t.date()).days
    if days == 0:
        return f"today {hm}"
    if days == 1:
        return f"yesterday {hm}"
    if t.year != today.year:
        return f"{t.day} {t.strftime('%b')} {t.year}"
    return f"{t.day} {t.strftime('%b')} {hm}"


def hue(name: Any) -> int:
    """A stable avatar colour (1-5) per name."""
    return zlib.crc32(str(name).encode()) % 5 + 1
