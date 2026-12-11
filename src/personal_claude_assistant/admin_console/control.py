"""The console's changes (P2 "control"): one entry point for the HTML forms and the JSON API.

Every mutation goes through ``Controller.run``: it checks the target, asks for a typed confirmation on
destructive actions (role change, restart, device revoke, connection disconnect), carries the change out
(overlay / connection op on the instance through ``POST /ops/control``, the registry for roles), writes
the audit log (also refusals and failures) and tells the affected user in one plain line.

Nothing here reads another instance's content: targets are instance names, feature/connection names and
the allow-listed permission keys of ``instances/overrides.py``."""

from __future__ import annotations

import asyncio
import secrets
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..instances import control as ictl
from ..instances import overrides
from ..instances.appupdate import release_to
from ..instances.home import instance_dir
from ..instances.ops import spawn_restart
from ..instances.registry import ROLES, find
from . import automations, views

SELF_RESTART_DELAY = 1.5
RESTART_WAIT = 900  # seconds: a restart waits for running jobs first
DESTRUCTIVE = frozenset({"role", "restart", "revoke", "disconnect", "apprelease", "autokill"})
INSTANCE_ACTIONS = frozenset(
    {"feature", "perm", "reset", "role", "restart", "pause", "resume", "disconnect", "scan", "backup"}
    | {"apprelease", "autolevel", "autokill"}
)
SLOW_OP_TIMEOUT = 600.0  # seconds: a scan or a backup runs on the instance before it answers
ACTIONS = INSTANCE_ACTIONS | {"revoke"}
CONFIRM_TTL = 300.0
PERM_LABELS = {
    "agent.user_models": "models the user may pick",
    "delegation.user_enabled_tools": "tools enabled for sub-agents",
    "agent.daily_budget_usd": "daily budget (USD)",
    "delegation.max_concurrent": "parallel sub-agent jobs",
}


@dataclass
class Outcome:
    ok: bool
    line: str
    data: dict[str, Any] = field(default_factory=dict)
    confirm: dict[str, str] | None = None
    """Set when the action needs a typed confirmation first: {nonce, phrase}."""


def parse_perm(key: str, value: Any) -> Any:
    """Form text -> the overlay value (lists from comma text, "" / none -> None for the budget)."""
    if key in ("agent.user_models", "delegation.user_enabled_tools"):
        if isinstance(value, list):
            return [str(v) for v in value]
        return [v.strip() for v in str(value or "").split(",") if v.strip()]
    if key == "agent.daily_budget_usd":
        if value is None or str(value).strip().lower() in ("", "none", "off"):
            return None
        try:
            return float(value)
        except (TypeError, ValueError):
            raise ValueError("daily budget is a number of dollars, or empty for none") from None
    if key == "delegation.max_concurrent":
        try:
            return int(value)
        except (TypeError, ValueError):
            raise ValueError("max concurrent jobs is a whole number") from None
    raise ValueError(f"{key!r} cannot be changed from the console")


def feature_override_key(feature: str) -> str:
    return f"{feature}.enabled"


class Controller:
    def __init__(
        self,
        svc: Any,
        rows: Callable[[], Awaitable[list[dict[str, Any]]]],
        root: Path | None = None,
        send: Callable[..., dict[str, Any]] = ictl.send,
        set_role: Callable[..., list[str]] = ictl.set_role,
        restart: Callable[..., str] = spawn_restart,
        clock: Callable[[], float] = time.time,
        own: Callable[[], str] | None = None,
        self_delay: float = SELF_RESTART_DELAY,
        release: Callable[..., str] = release_to,
    ) -> None:
        self.release = release
        self.svc, self.rows, self.root = svc, rows, root
        self.send, self.set_role, self.restart = send, set_role, restart
        self.clock = clock
        self.own, self.self_delay = own, self_delay
        self.restarts: dict[str, float] = {}  # instance -> when the console last asked for its restart
        self._tasks: set[asyncio.Future[Any]] = set()
        self._pending: dict[str, tuple[str, str, str, float]] = {}

    # ---- typed confirmation --------------------------------------------------------------------------

    def ask(self, action: str, target: str, value: str = "") -> dict[str, str]:
        """A one-time confirmation for (action, target, value); the admin must type ``phrase``."""
        now = self.clock()
        self._pending = {k: v for k, v in self._pending.items() if v[3] > now}
        nonce = secrets.token_urlsafe(18)
        self._pending[nonce] = (action, target, value, now + CONFIRM_TTL)
        return {"nonce": nonce, "phrase": target}

    def _confirmed(self, nonce: str, action: str, target: str, value: str, typed: str) -> bool:
        item = self._pending.pop(nonce, None) if nonce else None
        return (
            item is not None
            and item[3] >= self.clock()
            and item[:3] == (action, target, value)
            and secrets.compare_digest(typed.strip().encode(), target.encode())
        )

    # ---- the one entry point ---------------------------------------------------------------------------

    async def run(
        self,
        actor: str,
        action: str,
        target: str,
        args: dict[str, Any] | None = None,
        confirm: str = "",
        typed: str = "",
    ) -> Outcome:
        args = dict(args or {})
        if action not in ACTIONS:
            return Outcome(False, f"Unknown action {action!r}.")
        rows = await self.rows()
        row = next((r for r in rows if r.get("name") == target), None)
        if action in INSTANCE_ACTIONS and (row is None or find(target, self.root) is None):
            return Outcome(False, f"Unknown instance {target!r}.")
        if action == "revoke" and target not in {d.name for d in self.svc.list_devices()}:
            return Outcome(False, f"Unknown console device {target!r}.")
        value = str(args.get("role") or args.get("service") or "")
        if action in DESTRUCTIVE and not (confirm or typed):
            return Outcome(False, "Type the name to confirm.", confirm=self.ask(action, target, value))
        if action in DESTRUCTIVE and not self._confirmed(confirm, action, target, value, typed):
            self.svc.audit.record(actor, f"console.{action}", target, args, result="refused: not confirmed")
            return Outcome(False, "Not confirmed: the typed name did not match (or the request expired).")
        try:
            line, detail, tell = await self._do(actor, action, target, args, row or {})
        except (ictl.ControlError, ValueError, LookupError) as e:
            self.svc.audit.record(actor, f"console.{action}", target, args, result=f"failed: {e}")
            return Outcome(False, str(e))
        if action != "revoke":  # ConsoleService.revoke writes its own entry
            self.svc.audit.record(actor, f"console.{action}", target, detail, result=line)
        notify = getattr(self.svc, "notify_user", None)
        if tell and notify is not None and action in INSTANCE_ACTIONS:
            try:
                await asyncio.to_thread(notify, target, tell)
            except Exception:  # noqa: BLE001 - the change is done; the note is a courtesy
                pass
        return Outcome(True, line, detail)

    async def _do(
        self, actor: str, action: str, target: str, args: dict[str, Any], row: dict[str, Any]
    ) -> tuple[str, dict[str, Any], str]:
        """(result line, audit detail, line for the user)."""
        later = " (from the next restart)"
        if action == "feature":
            feature, on = str(args.get("feature", "")), _bool(args.get("on"))
            known = (row.get("summary") or {}).get("features") or {}
            key = feature_override_key(feature)
            if overrides.feature_key(key) is None or (known and feature not in known):
                raise ValueError(f"{feature!r} cannot be switched from the console")
            await self._overrides(target, {"set": {key: on}})
            state = "on" if on else "off"
            return (f"{target}: {feature} {state}; restart needed", {key: on},
                    f"Your admin turned {feature} {state} for your Jarvis{later}.")  # fmt: skip
        if action == "perm":
            key = str(args.get("key", ""))
            value = overrides.check(key, parse_perm(key, args.get("value")))
            await self._overrides(target, {"set": {key: value}})
            shown = ", ".join(value) if isinstance(value, list) else ("none" if value is None else value)
            tell = f"Your admin changed {PERM_LABELS.get(key, key)} to {shown or 'none'}{later}."
            return f"{target}: {key} = {shown or '[]'}; restart needed", {key: value}, tell
        if action == "reset":
            key = str(args.get("key", ""))
            if key not in overrides.PERMISSIONS and overrides.feature_key(key) is None:
                raise ValueError(f"{key!r} is not a console setting")
            await self._overrides(target, {"remove": [key]})
            return f"{target}: {key} back to config.yaml; restart needed", {"reset": key}, ""
        if action == "autolevel":
            return await self._autolevel(target, args, row)
        if action == "autokill":
            on = _bool(args.get("on"))
            await self._overrides(target, {"set": {automations.KILL_KEY: on}})
            state = "on" if on else "off"
            return (f"{target}: automations kill switch {state}; restart needed",
                    {automations.KILL_KEY: on},
                    f"Your admin turned the automations kill switch {state}{later}.")  # fmt: skip
        if action == "role":
            role = str(args.get("role", ""))
            if role not in ROLES:
                raise ValueError(f"role must be one of {', '.join(ROLES)}")
            lines = await asyncio.to_thread(self.set_role, target, role, self.root)
            return ("; ".join(lines) + "; restart needed", {"role": role},
                    f"Your admin set your Jarvis to role {role}{later}.")  # fmt: skip
        if action == "apprelease":
            line = await asyncio.to_thread(self.release, target, self.root, actor, audit=False)
            return line, {}, "Your admin released a new app version to your phone; update from the app."
        if action == "restart":
            self.restarts[target] = self.clock()
            if self.own is not None and target == self.own():
                line = self._restart_self(target)
                return line, {"self": True}, ""
            line = await asyncio.to_thread(self.restart, target, self.root)
            return line, {}, "Your admin is restarting your Jarvis (it waits for running jobs first)."
        if action in ("scan", "backup"):
            inst = find(target, self.root)
            res = await asyncio.to_thread(self.send, inst, action, {}, self.root, timeout=SLOW_OP_TIMEOUT)
            if action == "scan":
                new, files = int(res.get("new") or 0), int(res.get("files") or 0)
                detail = {"files": files, "new": new, "findings": int(res.get("findings") or 0)}
                return f"{target}: security scan done, {new} new finding(s) in {files} files", detail, ""
            healthy = bool(res.get("healthy"))
            return (
                f"{target}: backup {'ok' if healthy else 'FAILED (see Security & backups)'}",
                {"ok": healthy},
                "",
            )
        if action in ("pause", "resume", "disconnect"):
            service = str(args.get("service", ""))
            inst = find(target, self.root)
            res = await asyncio.to_thread(
                self.send, inst, "connection", {"service": service, "op": action}, self.root
            )
            done = {"pause": "paused", "resume": "resumed", "disconnect": "disconnected"}[action]
            extra = " and deleted its stored data" if action == "disconnect" else ""
            return (f"{target}: {service} {done} (now {res.get('state', '?')})", {"service": service},
                    f"Your admin {done} the {service} connection{extra}.")  # fmt: skip
        # revoke (a console device)
        n = self.svc.revoke(target, actor)
        return f"{n} console device(s) named {target!r} revoked", {}, ""

    async def _autolevel(
        self, target: str, args: dict[str, Any], row: dict[str, Any]
    ) -> tuple[str, dict[str, Any], str]:
        """One automation kind to a level (or back to the config file when ``level`` is empty): the whole
        ``autonomy.levels`` map is rewritten from what is in effect, capped at the kind's cap."""
        name, level = str(args.get("kind", "")), str(args.get("level", ""))
        try:
            base = instance_dir(target, self.root)
        except ValueError as e:
            raise ValueError(str(e)) from None
        levels, _kill = automations.effective_levels(row, base)
        if level:
            automations.check_change(name, level, levels)
            levels[name] = level
        elif name in (automations.overlay_of(row, base).get(automations.LEVELS_KEY) or {}):
            levels.pop(name)
            cfg = automations.config_levels(base)
            if name in cfg:
                levels[name] = cfg[name]  # back to the config file's value
        else:
            raise ValueError(f"{name} has no console setting to undo")
        label = automations.kind_label(name)
        shown = automations.LEVEL_NAMES.get(level, "as in config.yaml")
        body: dict[str, Any] = {"set": {automations.LEVELS_KEY: levels}}
        if levels == automations.config_levels(base):
            body = {"remove": [automations.LEVELS_KEY]}
        await self._overrides(target, body)
        return (f"{target}: {label} → {shown}; restart needed", {"kind": name, "level": level or None},
                f"Your admin set “{label}” to “{shown}” for your Jarvis (from the next restart).",
                )  # fmt: skip

    def _restart_self(self, target: str) -> str:
        """The console lives in the instance it restarts: answer first, restart a moment later."""
        loop = asyncio.get_running_loop()

        def fire() -> None:
            task = asyncio.ensure_future(asyncio.to_thread(self.restart, target, self.root))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)

        loop.call_later(self.self_delay, fire)
        return f"Restarting {target} (this console reconnects by itself)…"

    async def secrets(self, only: str = "") -> list[dict[str, Any]]:
        """Per instance (or just ``only``): which allow-listed keys and credential files are set (asked
        of each instance on ``/ops/control/secrets``; names and times only, filtered again in
        ``views.secrets``)."""
        out = []
        for row in await self.rows():
            name = str(row.get("name", ""))
            if only and name != only:
                continue
            entry: dict[str, Any] = {"name": name, "role": row.get("role") or "", "reply": None, "error": ""}
            inst = find(name, self.root)
            if inst is None or not row.get("enabled", True):
                entry["error"] = "not running"
            elif not row.get("up"):
                entry["error"] = "not responding"
            else:
                try:
                    entry["reply"] = await asyncio.to_thread(self.send, inst, "secrets", {}, self.root)
                except ictl.ControlError as e:
                    entry["error"] = str(e)[:120]
            out.append(entry)
        return views.secrets(out)

    async def restart_status(self, name: str, since: float | None = None) -> dict[str, Any]:
        """``restarting`` until the instance is up again with a start newer than the request (and nothing
        pending), then ``back`` (with the start check: up, no issues) or ``failed`` after RESTART_WAIT."""
        # `since`: the browser's note, for when this console itself was restarted
        asked = self.restarts.get(name, since)
        if asked is None:
            return {"state": "idle", "name": name}
        now = self.clock()
        row = next((r for r in await self.rows() if r.get("name") == name), None)
        if row is not None and views.status_of(row) == "up":
            s = row.get("summary") or {}
            up_s = s.get("uptime_s")
            pending = bool((s.get("control") or {}).get("restart_needed"))
            if up_s is not None and up_s <= now - asked + 1 and not pending:
                issues = views.card(row)["issues"]
                self.restarts.pop(name, None)
                check = "start check ok" if not issues else "start check: " + "; ".join(issues)
                return {"state": "back", "name": name, "line": f"{name} is back · {check}", "ok": not issues}
        if now - asked > RESTART_WAIT:
            self.restarts.pop(name, None)
            return {"state": "failed", "name": name, "line": f"{name} did not come back within "
                    f"{RESTART_WAIT // 60} minutes; check its log."}  # fmt: skip
        return {"state": "restarting", "name": name, "line": f"Restarting {name}…"}

    async def _overrides(self, target: str, body: dict[str, Any]) -> dict[str, Any]:
        """Through the instance (it checks and writes its own overlay); when it is down, the file in its
        folder on this machine is written directly (it takes effect when it starts)."""
        inst = find(target, self.root)
        try:
            return await asyncio.to_thread(self.send, inst, "overrides", body, self.root)
        except ictl.Unreachable:
            home = instance_dir(target, self.root)
            if not home.is_dir():
                raise ictl.ControlError(
                    f"{target} is not reachable and its folder is not on this machine"
                ) from None
            return ictl.apply_overrides(home, body)


def _bool(v: Any) -> bool:
    if isinstance(v, bool):
        return v
    return str(v).strip().lower() in ("1", "true", "on", "yes")
