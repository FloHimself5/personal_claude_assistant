"""View models for the person pages (one instance, in tabs) and the permissions form.

Built only from the same counts-only ``/ops/summary`` rows as ``views.py``; the lists of models and tools the
form offers come from the instance's own permission settings (``summary.control.perms``) and the fixed list
of tool groups a user instance denies (``delegation.registry.USER_DENIED_TOOLS``)."""

from __future__ import annotations

from typing import Any

from . import automations, views

TABS = (
    ("status", "Status"),
    ("features", "Features"),
    ("permissions", "Permissions"),
    ("automations", "Automations"),
    ("connections", "Connections"),
    ("secrets", "Secrets"),
    ("phone", "Phone & app"),
)
TOOL_HELP = {
    "Bash": "Shell commands",
    "BashOutput": "Read shell output",
    "KillBash": "Stop shell commands",
    "KillShell": "Stop shells",
    "NotebookEdit": "Edit notebooks",
}


def find(rows: list[dict[str, Any]], name: str) -> dict[str, Any] | None:
    return next((r for r in rows if r.get("name") == name), None)


def tool_options() -> list[str]:
    from ..delegation.registry import USER_DENIED_TOOLS

    return list(USER_DENIED_TOOLS)


def tool_label(pattern: str) -> str:
    if pattern in TOOL_HELP:
        return TOOL_HELP[pattern]
    core = pattern.removeprefix("mcp__").strip("*")
    return f"MCP tools with “{core}” in the name" if pattern.startswith("mcp__") else pattern


def perm_options(row: dict[str, Any]) -> dict[str, Any]:
    """What the permissions form offers for one instance: known model aliases, the tool groups a user instance
    denies (plus any custom patterns already enabled), and the current and pending values."""
    c = views._control(row)
    perms = c.get("perms") if isinstance(c.get("perms"), dict) else None
    over = c.get("overrides") or {}
    cur = perms or {}

    def value(key: str) -> Any:
        return over[key] if key in over else cur.get(views.PERM_FIELDS[key])

    models = sorted({*(cur.get("models") or []), *(cur.get("user_models") or [])})
    known = tool_options()
    tools_now = list(value("delegation.user_enabled_tools") or [])
    return {
        "known": perms is not None,
        "models": models,
        "tools": [{"pattern": t, "label": tool_label(t)} for t in known],
        "user_models": list(value("agent.user_models") or []),
        "user_enabled_tools": [t for t in tools_now if t in known],
        "custom_tools": [t for t in tools_now if t not in known],
        "daily_budget_usd": value("agent.daily_budget_usd"),
        "max_concurrent": value("delegation.max_concurrent"),
        "pending": {k: views.shown(v) for k, v in over.items() if k in views.PERM_FIELDS},
        "loaded": {k: views.shown(cur.get(f)) for k, f in views.PERM_FIELDS.items()} if perms else {},
    }


def form_values(form: dict[str, Any]) -> dict[str, Any]:
    """The permissions form -> {permission key: value} (lists from checkboxes plus the custom patterns)."""
    custom = [t.strip() for t in str(form.get("custom_tools", "")).replace("\n", ",").split(",") if t.strip()]
    budget = str(form.get("daily_budget_usd", "")).strip()
    return {
        "agent.user_models": [str(m) for m in form.get("models", [])],
        "delegation.user_enabled_tools": [str(t) for t in form.get("tools", [])] + custom,
        "agent.daily_budget_usd": budget or None,
        "delegation.max_concurrent": str(form.get("max_concurrent", "")).strip(),
    }


def changed(opts: dict[str, Any], values: dict[str, Any]) -> dict[str, Any]:
    """Only the keys whose value differs from what is in effect or pending (untouched fields send nothing)."""
    from .control import parse_perm

    now = {
        "agent.user_models": opts["user_models"],
        "delegation.user_enabled_tools": opts["user_enabled_tools"] + opts["custom_tools"],
        "agent.daily_budget_usd": opts["daily_budget_usd"],
        "delegation.max_concurrent": opts["max_concurrent"],
    }
    out = {}
    for key, raw in values.items():
        try:
            new = parse_perm(key, raw)
        except ValueError:
            out[key] = raw  # let the controller refuse it with its own message
            continue
        old = now[key]
        if isinstance(new, float) and isinstance(old, int | float):
            same = abs(new - float(old)) < 0.005
        else:
            same = new == old
        if not same:
            out[key] = raw
    return out


def feature_groups(row: dict[str, Any]) -> list[dict[str, Any]]:
    """One instance's features in groups: label, on now, the state after the next restart, locked."""
    from ..instances.overrides import LOCKED_FEATURES

    feats = (row.get("summary") or {}).get("features") or {}
    over = views._control(row).get("overrides") or {}
    items = []
    for f in sorted(feats):
        pend = over.get(f"{f}.enabled")
        on = bool(feats[f])
        want = on if pend is None else bool(pend)
        items.append({"name": f, "label": views.feature_label(f), "group": views.feature_group(f), "on": on,
                      "want": want, "changes": want != on, "override": pend is not None,
                      "locked": f in LOCKED_FEATURES})  # fmt: skip
    return [
        {"group": g, "items": [i for i in items if i["group"] == g]}
        for g in views.GROUP_ORDER
        if any(i["group"] == g for i in items)
    ]


def connections_of(row: dict[str, Any]) -> list[dict[str, Any]]:
    conns = (row.get("summary") or {}).get("connections") or {}
    return [
        {"service": n, "state": c.get("state") or "off", "last_sync": c.get("last_sync")}
        for n, c in sorted(conns.items())
        if isinstance(c, dict)
    ]


def person(rows: list[dict[str, Any]], name: str) -> dict[str, Any] | None:
    row = find(rows, name)
    if row is None:
        return None
    c = views.card(row)
    jobs = next((a for a in views.agents([row])), None)
    return {
        **c,
        "pending": views.pending_changes(row) + automations.pending_items(row),
        "needs": views.attention_items([row]),
        "features": feature_groups(row),
        "perms": perm_options(row),
        "services": connections_of(row),
        "jobs": jobs,
        "health": views.security([row])[0],
    }


def jobs_table(rows: list[dict[str, Any]], person_name: str = "") -> dict[str, Any]:
    """Every instance's latest jobs in one table (newest first), optionally for one person."""
    per = views.agents(rows)
    out = []
    for a in per:
        if person_name and a["name"] != person_name:
            continue
        out += [{**j, "instance": a["name"]} for j in a["recent"]]
    out.sort(key=lambda j: str(j.get("updated_at") or j.get("created_at") or ""), reverse=True)
    totals = {k: sum(a[k] for a in per if not person_name or a["name"] == person_name)
              for k in ("running", "waiting", "queued")}  # fmt: skip
    return {"jobs": out, "totals": totals, "people": [a["name"] for a in per],
            "unknown": [a["name"] for a in per if not a["known"]]}  # fmt: skip
