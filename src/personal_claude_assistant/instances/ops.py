"""Operating instances (R07: operate, never read): a counts-only summary per instance, the admin's overview
of all instances, and restarts via ``jarvis-instances restart`` (which waits for running jobs).

The summary holds numbers, versions and times only: never chat text, memory, notes, health, money, files,
error messages or device names. Each instance serves it on ``GET /ops/summary`` (dashboard token as a
Bearer header); the admin instance reads the other instances' tokens from their folders on this machine."""

from __future__ import annotations

import asyncio
import json
import logging
import subprocess
import sys
import urllib.request
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .home import instance_dir
from .registry import Instance, load, role_of

log = logging.getLogger(__name__)

SUMMARY_PATH = "/ops/summary"
SUMMARY_KEYS = frozenset(
    {
        "name",
        "role",
        "version",
        "started_at",
        "uptime_s",
        "errors_24h",
        "error_kinds_24h",
        "budget_spent_usd",
        "budget_cap_usd",
        "jobs_active",
        "doctor_failing",
        "app_versions",
        # v2 (admin console): states, timestamps and counts only
        "features",
        "connections",
        "backup",
        "security",
        "update_check",
        "devices_count",
        "usage_7d",
        # P2: pending overrides, "restart needed", permission settings (instances/control.control_state)
        "control",
        # P3: 30-day series (spend, runs, sub-agent runs, notifications) and job metadata
        "insights",
        "jobs",
    }
)
JOB_STATUSES = frozenset({"queued", "running", "waiting", "done", "failed", "cancelled", "interrupted"})
JOB_FIELDS = ("id", "agent", "status", "mode", "created_at", "updated_at", "cost_usd", "turns", "recovery")
"""What the console sees of a job: never its task, summary, report, error or chat ids."""
JOB_RECOVERIES = frozenset({"requeued", "resumed", "rerun", "interrupted", "dropped"})
"""What a restart did with a job (delegation.store.RECOVERY_LABELS)."""
RECENT_JOBS = 12
INSIGHT_DAYS = 30
CONNECTION_STATES = frozenset({"on", "basic", "off", "needs_action", "paused", "error"})
"""Every key a summary may carry (tests assert nothing else leaks in)."""


def make_summary(
    *,
    name: str,
    role: str,
    version: str,
    started_at: datetime,
    errors: Any = None,
    usage_store: Any = None,
    budget_cap: float | None = None,
    jobs: Any = None,
    devices: Any = None,
    doctor: Any = None,
    features: Callable[[], dict[str, bool]] | None = None,
    connections: Any = None,
    backup: Any = None,
    security: Any = None,
    update_check: Any = None,
    control: Callable[[], dict[str, Any]] | None = None,
    notices: Any = None,
    clock: Callable[[], datetime] = lambda: datetime.now().astimezone(),
) -> Callable[[], dict[str, Any]]:
    """A function returning this instance's counts-only summary (each part None when unavailable).

    v2 parts: ``features`` (config section -> on), ``connections`` (ConnectionsService: only state and
    last sync time per service, never accounts or calendar names), ``backup`` (BackupService),
    ``security`` (SecurityCheck: time, files, new findings)."""

    def summary() -> dict[str, Any]:
        now = clock()
        out: dict[str, Any] = {
            "name": name,
            "role": role,
            "version": version,
            "started_at": started_at.isoformat(timespec="seconds"),
            "uptime_s": int((now - started_at).total_seconds()),
            "errors_24h": None,
            "error_kinds_24h": None,
            "budget_spent_usd": None,
            "budget_cap_usd": budget_cap,
            "jobs_active": None,
            "doctor_failing": None,
            "app_versions": [],
            "features": None,
            "connections": None,
            "backup": None,
            "security": None,
            "update_check": None,
            "devices_count": None,
            "usage_7d": None,
            "control": None,
            "insights": None,
            "jobs": None,
        }
        try:
            if errors is not None:
                groups = errors.since(now - timedelta(hours=24), limit=500)
                out["errors_24h"] = sum(int(g.count) for g in groups)
                out["error_kinds_24h"] = len(groups)
            if usage_store is not None:
                midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
                out["budget_spent_usd"] = round(float(usage_store.totals_since(midnight)["cost_usd"] or 0), 2)
            if jobs is not None:
                out["jobs_active"] = len(jobs.list(active_only=True, limit=100))
            if doctor is not None and (last := doctor.last()):
                out["doctor_failing"] = sum(1 for c in last.get("checks", []) if not c.get("ok"))
            if devices is not None:
                out["app_versions"] = [str(d["app_version"] or "?") for d in devices.app_versions()]
                out["devices_count"] = len(out["app_versions"])
            if usage_store is not None:
                out["usage_7d"] = _week(usage_store.daily(7, tz=now.tzinfo), now)
        except Exception:
            log.exception("ops summary: a count failed")
        for key, part in (
            ("features", lambda: _features(features)),
            ("connections", lambda: _connections(connections)),
            ("backup", lambda: _backup(backup)),
            ("security", lambda: _security(security)),
            ("update_check", lambda: _update_check(update_check)),
            ("control", lambda: control() if control is not None else None),
            ("insights", lambda: _insights(usage_store, notices, now)),
            ("jobs", lambda: _jobs(jobs)),
        ):
            try:
                out[key] = part()
            except Exception:
                log.exception("ops summary: %s failed", key)
        return {k: v for k, v in out.items() if k in SUMMARY_KEYS}

    return summary


def _iso(value: Any) -> str | None:
    if isinstance(value, datetime):
        return value.isoformat(timespec="seconds")
    if isinstance(value, int | float) and not isinstance(value, bool):
        return datetime.fromtimestamp(value).astimezone().isoformat(timespec="seconds")
    if isinstance(value, str) and value:
        try:
            return datetime.fromisoformat(value).isoformat(timespec="seconds")
        except ValueError:
            return None
    return None


def _week(rows: list[dict[str, Any]], now: datetime) -> list[float]:
    """Spend per local day for the last 7 days (oldest first, zeros for quiet days)."""
    per_day: dict[str, float] = {}
    for r in rows:
        per_day[r["date"]] = per_day.get(r["date"], 0.0) + float(r.get("cost_usd") or 0)
    days = [(now.date() - timedelta(days=i)).isoformat() for i in range(6, -1, -1)]
    return [round(per_day.get(d, 0.0), 2) for d in days]


def _features(fn: Callable[[], dict[str, bool]] | None) -> dict[str, bool] | None:
    if fn is None:
        return None
    return {str(k): bool(v) for k, v in fn().items()}


def _connections(svc: Any) -> dict[str, dict[str, Any]] | None:
    """name -> {state, last_sync}: nothing else of a connection's status leaves the instance."""
    if svc is None:
        return None
    raw = (svc.status() or {}).get("connections", {})
    out = {}
    for name, st in raw.items():
        state = str(st.get("state") or "")
        out[str(name)] = {
            "state": state if state in CONNECTION_STATES else "error",
            "last_sync": _iso(st.get("last_sync")),
        }
    return out


def _backup(svc: Any) -> dict[str, Any] | None:
    if svc is None:
        return None
    ok, _detail = svc.healthy()  # the detail line may name paths: not passed on
    out: dict[str, Any] = {"ok": bool(ok), "last_success": _iso(svc.last_success())}
    restore = (getattr(svc, "state", None) or {}).get("restore")
    if isinstance(restore, dict):  # its detail may name db files: only time and result
        out["restore"] = {"at": _iso(restore.get("at")), "ok": bool(restore.get("ok"))}
    disk = getattr(svc, "disk", None)
    if callable(disk):
        d = disk()
        if d:
            out["disk"] = {"free_gb": round(float(d["free_gb"]), 1), "min_gb": float(d["min_gb"]),
                           "low": bool(d["low"])}  # fmt: skip
    return out


def _security(svc: Any) -> dict[str, Any] | None:
    last = getattr(svc, "last", None) if svc is not None else None
    if not last:
        return None
    return {
        "at": _iso(last.get("at")),
        "files": int(last.get("files") or 0),
        "new": int(last.get("new") or 0),
        "findings": int(last["findings"]) if isinstance(last.get("findings"), int) else None,
    }


def _update_check(svc: Any) -> dict[str, Any] | None:
    last = getattr(svc, "last", None) if svc is not None else None
    if not last:
        return None
    result = str(last.get("result") or "")
    return {
        "at": _iso(last.get("at")),
        "result": result if result in ("green", "red", "none", "error") else "error",
        "packages": int(last.get("packages") or 0),
    }


def _insights(usage_store: Any, notices: Any, now: datetime) -> dict[str, Any] | None:
    """30-day series, oldest first: spend, all runs, sub-agent runs, notifications sent/held (+ kind and
    tier totals). Numbers only."""
    if usage_store is None and notices is None:
        return None
    days = [(now.date() - timedelta(days=i)).isoformat() for i in range(INSIGHT_DAYS - 1, -1, -1)]
    out: dict[str, Any] = {"days": days}
    if usage_store is not None:
        spend, runs, agent = (dict.fromkeys(days, 0.0), dict.fromkeys(days, 0), dict.fromkeys(days, 0))
        for r in usage_store.daily(INSIGHT_DAYS, tz=now.tzinfo):
            d = r["date"]
            if d not in spend:
                continue
            spend[d] += float(r.get("cost_usd") or 0)
            runs[d] += int(r.get("runs") or 0)
            if r.get("source") == "agent":
                agent[d] += int(r.get("runs") or 0)
        out.update(spend=[round(spend[d], 2) for d in days], runs=[runs[d] for d in days],
                   agent_runs=[agent[d] for d in days])  # fmt: skip
    if notices is not None:
        n = notices.daily(INSIGHT_DAYS)
        out.update(notices_sent=[int(x) for x in n["sent"]], notices_held=[int(x) for x in n["held"]],
                   notices_by_kind={str(k): int(v) for k, v in n["by_kind"].items()},
                   notices_by_tier={str(k): int(v) for k, v in n["by_tier"].items()})  # fmt: skip
    return out


def _jobs(store: Any) -> dict[str, Any] | None:
    """Counts by active state + the most recent jobs' metadata (no task text, no results, no errors)."""
    if store is None:
        return None
    counts = {"queued": 0, "running": 0, "waiting": 0}
    for j in store.list(active_only=True, limit=200):
        if j.status in counts:
            counts[j.status] += 1
    recent = []
    for j in store.list(limit=RECENT_JOBS):
        row = {k: getattr(j, k, None) for k in JOB_FIELDS}
        row["status"] = row["status"] if row["status"] in JOB_STATUSES else "other"
        row["recovery"] = row["recovery"] if row["recovery"] in JOB_RECOVERIES else None
        row["cost_usd"] = round(float(row["cost_usd"] or 0), 2)
        row["turns"] = int(row["turns"] or 0)
        recent.append(row)
    return {**counts, "recent": recent}


def feature_flags(settings: Any) -> dict[str, bool]:
    """Every top-level config section with an ``enabled`` switch -> its value (names only)."""
    out: dict[str, bool] = {}
    for name in type(settings).model_fields:
        v = getattr(settings, name, None)
        if isinstance(getattr(v, "enabled", None), bool):
            out[name] = v.enabled
    for name, raw in (getattr(settings, "plugins", None) or {}).items():
        if isinstance(raw, dict):
            out[f"plugins.{name}"] = bool(raw.get("enabled", False))
    return out


# ---- the admin's overview -----------------------------------------------------------------------


def _token(inst: Instance, root: Path | None) -> str:
    try:
        return (
            (instance_dir(inst.name, root) / "data" / "dashboard_token").read_text(encoding="utf-8").strip()
        )
    except OSError:
        return ""


def fetch_summary(inst: Instance, root: Path | None = None, timeout: float = 3) -> dict[str, Any] | None:
    """Another instance's summary over its local dashboard port; None when down or not reachable."""
    req = urllib.request.Request(f"http://127.0.0.1:{inst.port}{SUMMARY_PATH}")
    if tok := _token(inst, root):
        req.add_header("Authorization", f"Bearer {tok}")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 - fixed local URL
            data = json.loads(r.read().decode())
    except (OSError, ValueError):
        return None
    return {k: v for k, v in data.items() if k in SUMMARY_KEYS} if isinstance(data, dict) else None


async def overview(
    own: str,
    local: Callable[[], dict[str, Any]] | None,
    root: Path | None = None,
    fetch: Callable[[Instance, Path | None], dict[str, Any] | None] = fetch_summary,
) -> list[dict[str, Any]]:
    """One row per registered instance: {name, port, enabled, role, up, summary}."""
    rows = []
    for inst in load(root):
        summary = local() if inst.name == own and local is not None else None
        if summary is None and inst.enabled:
            summary = await asyncio.to_thread(fetch, inst, root)
        rows.append(
            {
                "name": inst.name,
                "person": inst.display_name,
                "port": inst.port,
                "enabled": inst.enabled,
                "role": role_of(inst.name, root),
                "up": summary is not None,
                "summary": summary or {},
            }
        )
    return rows


def _uptime(seconds: Any) -> str:
    if not isinstance(seconds, int):
        return "?"
    d, rest = divmod(seconds, 86400)
    return f"{d} d" if d else f"{rest // 3600} h" if rest >= 3600 else f"{rest // 60} min"


def row_line(row: dict[str, Any]) -> str:
    s = row["summary"]
    if not row["up"]:
        return f"✗ {row['name']} ({row['role']}): {'down' if row['enabled'] else 'disabled'}"
    budget = s.get("budget_spent_usd")
    cap = s.get("budget_cap_usd")
    money = "" if budget is None else f" · ${budget:.2f}" + (f" of ${cap:.2f}" if cap else "")
    apps = ", ".join(s.get("app_versions") or []) or "no app"
    errs = s.get("errors_24h")
    return (
        f"✓ {row['name']} ({row['role']}) · {s.get('version', '?')} · up {_uptime(s.get('uptime_s'))}"
        f" · errors 24 h {errs if errs is not None else '?'}{money} · app {apps}"
    )


def format_overview(rows: list[dict[str, Any]]) -> str:
    if not rows:
        return "No instances in instances.yaml."
    return "**Instances**\n" + "\n".join(row_line(r) for r in rows)


# ---- restarts -------------------------------------------------------------------------------------

RESTART_CODE = "from personal_claude_assistant.instances.cli import run; run()"


RestartHook = Callable[[str, str], None]
"""(instance name, result line) after a restart was requested: the admin console's audit log."""


def spawn_restart(
    name: str,
    root: Path | None = None,
    popen: Callable[..., Any] = subprocess.Popen,
    on_request: RestartHook | None = None,
) -> str:
    """Start ``jarvis-instances restart <name>`` detached (it waits for running jobs, then restarts)."""
    line = _spawn_restart(name, root, popen)
    if on_request is not None:
        try:
            on_request(name, line)
        except Exception:
            log.exception("restart hook failed")
    return line


def detach_kwargs(platform: str = sys.platform) -> dict[str, Any]:
    """``Popen`` arguments that let the helper outlive this process: an own session on POSIX; on Windows
    no console, an own process group and out of the service's job (Task Scheduler ends a task's whole job,
    which would stop the helper before it starts the task again). Where the job forbids leaving it, the
    start fails and the caller reports that instead of stopping without a restart."""
    if platform != "win32":
        return {"start_new_session": True}
    detached = getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
    group = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
    breakaway = getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0x01000000)
    return {"creationflags": detached | group | breakaway}


def _spawn_restart(name: str, root: Path | None, popen: Callable[..., Any]) -> str:
    names = {i.name for i in load(root)}
    if name not in names:
        return f"Unknown instance {name!r}."
    args = [sys.executable, "-c", RESTART_CODE]
    if root is not None:
        args += ["--root", str(root)]
    args += ["restart", name]
    try:
        popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **detach_kwargs())
    except OSError as e:
        return f"{name}: restart failed to start ({e})."
    log.info("restart of instance %s requested", name)
    return f"Restarting {name} (waits for running jobs first)…"


# ---- chat commands (admin-only, see core/router.ADMIN_COMMANDS) -----------------------------------


def instances_command(own: str, local: Callable[[], dict[str, Any]] | None, root: Path | None = None):
    async def handle(_msg: Any, _arg: str) -> str:
        return format_overview(await overview(own, local, root))

    return handle


def restart_command(
    own: str,
    root: Path | None = None,
    popen: Callable[..., Any] = subprocess.Popen,
    on_request: RestartHook | None = None,
):
    async def handle(_msg: Any, arg: str) -> str:
        name = arg.strip() or own
        return spawn_restart(name, root, popen, on_request)

    return handle
