"""Changing instances (admin console P2): the role change shared by ``jarvis-instances role`` and the
console, each instance's ``POST /ops/control/<action>`` handler (overrides overlay, connection
pause/resume/disconnect), the admin's client for it, the summary's ``control`` part and the CLI's
audit entries.

Every instance runs its own handler: the overlay lives in its folder and a connection pause must go through
its live ``ConnectionsService``. The admin instance calls it like ``/ops/summary`` (dashboard token from the
instance's folder as Bearer), so the same console later drives instances on another machine."""

from __future__ import annotations

import asyncio
import json
import logging
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import overrides
from .home import instance_dir, jarvis_root
from .registry import ADMIN, HOUSEHOLD, ROLES, USER, Instance, load, load_admin, role_of, save

log = logging.getLogger(__name__)

CONTROL_PATH = "/ops/control"
CONNECTION_OPS = ("pause", "resume", "disconnect")


class ControlError(Exception):
    """A refused or failed control request (the message is safe to show the admin)."""


class Unreachable(ControlError):
    """The instance did not answer (down, or not listening)."""


# ---- role ---------------------------------------------------------------------------------------------


def set_role(name: str, role: str, root: Path | None = None) -> list[str]:
    """Set an instance's role in ``instances.yaml``. One admin: making one admin turns the previous admin
    into a user. Returns the result lines; LookupError / ValueError for an unknown instance or role."""
    if role not in ROLES:
        raise ValueError(f"role must be one of {', '.join(ROLES)}")
    items = load(root)
    inst = next((i for i in items if i.name == name), None)
    if inst is None:
        raise LookupError(f"unknown instance {name!r}")
    if inst.household:
        raise ValueError(f"{name} is the household's instance: it belongs to nobody and keeps its role")
    admin = load_admin(root)
    lines = []
    if role == ADMIN:
        for other in items:
            if other.name != inst.name and role_of(other.name, root) == ADMIN:
                other.role = "user"
                lines.append(f"{other.name}: admin -> user")
        admin = inst.name
    elif admin == inst.name:
        admin = ""
    inst.role = role
    save(items, root, admin=admin)
    lines.append(f"{inst.name}: role {role}" + (f"; admin: {admin}" if admin else ""))
    return lines


# ---- on every instance: POST /ops/control/<action> -----------------------------------------------------


def make_handler(
    settings: Any, connections: Any = None, security: Any = None, backup: Any = None
) -> Callable[[str, dict[str, Any]], Any]:
    """async handle(action, body) -> JSON-able dict for this instance. Actions:

    - ``overrides``: ``{"set": {key: value}, "remove": [key]}`` (allow-listed keys only)
    - ``connection``: ``{"service": name, "op": "pause"|"resume"|"disconnect"}``
    - ``secrets``: which allow-listed keys / credential files are set (names and times, never values)
    - ``scan`` / ``backup``: run the security scan / a backup now (counts and ok flags only)"""

    async def handle(action: str, body: dict[str, Any]) -> dict[str, Any]:
        if action == "overrides":
            return apply_overrides(settings.base_dir, body, settings)
        if action == "connection":
            return await connection_op(connections, body)
        if action == "secrets":
            from .secrets_state import collect

            return await asyncio.to_thread(collect, settings)
        if action == "scan":
            return await scan_now(security)
        if action == "backup":
            return await backup_now(backup)
        raise ControlError(f"unknown action {action!r}")

    return handle


async def scan_now(security: Any) -> dict[str, Any]:
    if security is None:
        raise ControlError("the security scan is off on this instance")
    await asyncio.to_thread(security.check)  # updates its state: the summary (and the console) follow
    last = security.last or {}
    return {"ok": True, "files": int(last.get("files") or 0), "new": int(last.get("new") or 0),
            "findings": int(last.get("findings") or 0)}  # fmt: skip


async def backup_now(backup: Any) -> dict[str, Any]:
    if backup is None:
        raise ControlError("backups are off on this instance")
    await asyncio.to_thread(backup.run_sync)  # failures are recorded in its state, never raised
    healthy, _detail = backup.healthy()  # the detail may name paths: not passed on
    return {"ok": True, "healthy": bool(healthy)}


def apply_overrides(base_dir: Path, body: dict[str, Any], settings: Any = None) -> dict[str, Any]:
    sets = body.get("set") or {}
    remove = body.get("remove") or []
    if not isinstance(sets, dict) or not isinstance(remove, list):
        raise ControlError("expected {set: {key: value}, remove: [key]}")
    try:
        values = overrides.set_values(Path(base_dir), sets, tuple(str(k) for k in remove))
    except ValueError as e:
        raise ControlError(str(e)) from None
    out: dict[str, Any] = {"ok": True, "overrides": values}
    if settings is not None:
        out["restart_needed"] = restart_needed(settings)
    return out


async def connection_op(connections: Any, body: dict[str, Any]) -> dict[str, Any]:
    if connections is None:
        raise ControlError("connections are off on this instance")
    svc, op = str(body.get("service", "")), str(body.get("op", ""))
    if op not in CONNECTION_OPS:
        raise ControlError(f"op must be one of {', '.join(CONNECTION_OPS)}")
    if not connections.known(svc):
        raise ControlError(f"unknown connection {svc!r}")
    if op == "disconnect":
        gone = await connections.disconnect(svc)
        return {"ok": True, "state": connections.status_of(svc)["state"], "deleted": len(gone)}
    st = connections.pause(svc) if op == "pause" else connections.resume(svc)
    return {"ok": True, "state": st["state"]}


# ---- the summary's "control" part (settings names and values only) --------------------------------------


def restart_needed(settings: Any) -> bool:
    """The overlay file differs from what this process loaded, or the registry role changed since."""
    values = overrides.load(settings.base_dir)
    if (overrides.digest(values) if values else "") != settings.instance.overrides_loaded:
        return True
    inst = settings.instance
    if inst.managed:
        try:
            role = role_of(settings.base_dir.name)
            return (USER if role == HOUSEHOLD else role) != inst.role
        except OSError:
            return False
    return False


def control_state(settings: Any) -> dict[str, Any]:
    """Pending overrides, "restart needed" and the permission settings in effect (no secrets, no content)."""
    ag, dg = settings.agent, settings.delegation
    return {
        "restart_needed": restart_needed(settings),
        "overrides": overrides.load(settings.base_dir),
        "perms": {
            "models": sorted(ag.models),
            "user_models": list(ag.user_models),
            "user_enabled_tools": list(dg.user_enabled_tools),
            "daily_budget_usd": ag.daily_budget_usd,
            "max_concurrent": dg.max_concurrent,
        },
    }


# ---- the admin's client ----------------------------------------------------------------------------------


def _token(inst: Instance, root: Path | None) -> str:
    try:
        return (
            (instance_dir(inst.name, root) / "data" / "dashboard_token").read_text(encoding="utf-8").strip()
        )
    except OSError:
        return ""


def send(
    inst: Instance,
    action: str,
    body: dict[str, Any],
    root: Path | None = None,
    timeout: float = 10,
    opener: Callable[..., Any] = urllib.request.urlopen,
) -> dict[str, Any]:
    """POST /ops/control/<action> on another instance's local port; ControlError when down or refused."""
    req = urllib.request.Request(
        f"http://127.0.0.1:{inst.port}{CONTROL_PATH}/{action}",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    if tok := _token(inst, root):
        req.add_header("Authorization", f"Bearer {tok}")
    try:
        with opener(req, timeout=timeout) as r:  # noqa: S310 - fixed local URL
            data = json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        try:
            detail = json.loads(e.read().decode()).get("detail") or ""
        except (OSError, ValueError, AttributeError):
            detail = ""
        raise ControlError(f"{inst.name} refused: {str(detail)[:200] or e.code}") from None
    except (OSError, ValueError):
        raise Unreachable(f"{inst.name} is not reachable") from None
    if not isinstance(data, dict):
        raise ControlError(f"{inst.name}: unexpected answer")
    return data


# ---- CLI audit -------------------------------------------------------------------------------------------


def audit_cli(root: Path | None, action: str, target: str, result: str = "", detail: Any = None) -> None:
    """``jarvis-instances`` actions go into the shared audit log too (actor ``cli``); never fails the CLI."""
    try:
        from ..admin_console.audit import AuditLog

        log_ = AuditLog((root or jarvis_root()) / "shared" / "admin" / "audit.db")
        try:
            log_.record("cli", action, target, detail=detail, result=result)
        finally:
            log_.close()
    except Exception:  # noqa: BLE001 - the audit must never break an admin's command line
        log.debug("cli audit failed", exc_info=True)
