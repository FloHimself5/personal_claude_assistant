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
    }
)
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
    clock: Callable[[], datetime] = lambda: datetime.now().astimezone(),
) -> Callable[[], dict[str, Any]]:
    """A function returning this instance's counts-only summary (each part None when unavailable)."""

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
        except Exception:
            log.exception("ops summary: a count failed")
        return {k: v for k, v in out.items() if k in SUMMARY_KEYS}

    return summary


# ---- the admin's overview -----------------------------------------------------------------------


def _token(inst: Instance, root: Path | None) -> str:
    try:
        return (instance_dir(inst.name, root) / "data" / "dashboard_token").read_text().strip()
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


def spawn_restart(name: str, root: Path | None = None, popen: Callable[..., Any] = subprocess.Popen) -> str:
    """Start ``jarvis-instances restart <name>`` detached (it waits for running jobs, then restarts)."""
    names = {i.name for i in load(root)}
    if name not in names:
        return f"Unknown instance {name!r}."
    args = [sys.executable, "-c", RESTART_CODE]
    if root is not None:
        args += ["--root", str(root)]
    args += ["restart", name]
    try:
        popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError as e:
        return f"{name}: restart failed to start ({e})."
    log.info("restart of instance %s requested", name)
    return f"Restarting {name} (waits for running jobs first)…"


# ---- chat commands (admin-only, see core/router.ADMIN_COMMANDS) -----------------------------------


def instances_command(own: str, local: Callable[[], dict[str, Any]] | None, root: Path | None = None):
    async def handle(_msg: Any, _arg: str) -> str:
        return format_overview(await overview(own, local, root))

    return handle


def restart_command(own: str, root: Path | None = None, popen: Callable[..., Any] = subprocess.Popen):
    async def handle(_msg: Any, arg: str) -> str:
        name = arg.strip() or own
        return spawn_restart(name, root, popen)

    return handle
