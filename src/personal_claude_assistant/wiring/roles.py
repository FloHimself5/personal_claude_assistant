"""Roles wiring (docs/instances.md "Roles"): admin-only commands, system notices to the admin through the
shared messages db, the budget note, and the admin's ops (instances overview, restarts)."""

from __future__ import annotations

import logging
from importlib.metadata import PackageNotFoundError, version
from typing import Any

from .state import App

log = logging.getLogger("assistant")


def code_version() -> str:
    try:
        return version("personal-claude-assistant")
    except PackageNotFoundError:
        return "0"


def system_sender(notify: Any, kind: str = "report", **extra: Any):
    """async send(text, actions=None, **_) posting a system notice (audience "system")."""

    async def send(text: str, actions: Any = None, **_: Any) -> None:
        await notify.send(text, actions, kind=kind, open="chat", audience="system", **extra)

    return send


def wire_roles(app: App) -> None:
    """After the router: role on router and agent, the system sink and /tell for a user instance, and the
    Restart / Details buttons on system notices an admin instance receives."""
    inst = app.settings.instance
    router, messages, notify = app.router, app.messages, app.notify
    router.role, router.admin_name = inst.role, inst.admin_name
    if inst.role != "user":
        if messages is not None and inst.managed:
            _admin_buttons(app, messages)
        return
    if inst.household:
        return  # nobody to write to: its state is on the admin's Instances page
    router.user_models = list(app.settings.agent.user_models)
    admin = inst.admin_instance
    if messages is None or not admin or admin == messages.me or admin not in messages.members:
        log.warning(
            "user instance without a messages share point with the admin: system notices stay unrouted"
        )
        return
    notify.system_sink = messages.send_system

    async def tell_admin(text: str) -> str:
        _, line = messages.send(admin, text)
        return line

    router.tell_admin = tell_admin
    if app.agent is not None:
        person = inst.person or inst.name.capitalize()

        async def budget_note(spent: float, cap: float) -> None:
            await notify.to_admin(f"{person} reached today's budget cap (${spent:.2f} of ${cap:.2f})")

        app.agent.on_budget_reached = budget_note


def _admin_buttons(app: App, messages: Any) -> None:
    import asyncio

    from ..instances.ops import fetch_summary, row_line, spawn_restart
    from ..instances.registry import find, role_of

    async def restart(name: str) -> str:
        return await asyncio.to_thread(spawn_restart, name)

    async def details(name: str) -> str:
        inst = find(name)
        if inst is None:
            return f"Unknown instance {name!r}."
        summary = await asyncio.to_thread(fetch_summary, inst, None)
        row = {"name": name, "role": role_of(name), "enabled": inst.enabled, "up": summary is not None}
        return row_line({**row, "summary": summary or {}})

    messages.restart, messages.details = restart, details


def wire_ops(app: App) -> None:
    """Counts-only summary on /ops/summary; on a managed admin instance also the Instances page and the
    /instances and /restart commands (admin-only: refused on a user instance)."""
    from functools import partial

    from ..instances.control import control_state, make_handler
    from ..instances.ops import (
        feature_flags,
        instances_command,
        make_summary,
        overview,
        restart_command,
        spawn_restart,
    )

    settings, inst = app.settings, app.settings.instance
    dash = app.dash_server.ctx if app.dash_server is not None else None
    started = dash.started_at if dash is not None else None
    if started is None:
        from datetime import datetime

        started = datetime.now().astimezone()
    summary = make_summary(
        name=inst.name,
        role=inst.role,
        version=code_version(),
        started_at=started,
        errors=app.error_store,
        usage_store=app.usage_store,
        budget_cap=settings.agent.daily_budget_usd,
        jobs=dash.job_store if dash is not None else None,
        devices=app.app_parts[1] if app.app_parts is not None else None,
        doctor=dash.doctor if dash is not None else None,
        features=lambda: feature_flags(settings),
        connections=_service(app, "connections"),
        backup=_service(app, "backup"),
        security=_service(app, "security"),
        update_check=_service(app, "update_canary"),
        control=lambda: control_state(settings),
        notices=getattr(app.notify, "counter", None),
    )
    if dash is not None:
        dash.ops_summary = summary
        dash.ops_control = make_handler(
            settings, _service(app, "connections"), _service(app, "security"), _service(app, "backup")
        )
    if not inst.managed:
        return
    own = settings.base_dir.name
    app.router.commands["instances"] = instances_command(own, summary)
    console = _service(app, "admin_console")
    on_restart = console.restart_requested if console is not None else None
    if console is not None and app.messages is not None:
        console.notify_user = _plain_line(app.messages)
    app.router.commands["restart"] = restart_command(own, on_request=on_restart)
    if dash is not None and inst.role != "user":

        async def rows() -> list[dict]:
            return await overview(own, summary)

        dash.instances = rows
        dash.restart_instance = partial(spawn_restart, on_request=on_restart)


def _service(app: App, name: str) -> Any:
    """The service of an active registered feature (None when that feature is off)."""
    return next((a.service for a in app.features if a.feature.name == name), None)


def _plain_line(messages: Any):
    """The admin console tells the affected user what changed, through the messages share point."""

    def send(name: str, text: str) -> None:
        if name == messages.me or name not in messages.members:
            return
        try:
            messages.send(name, text)
        except (LookupError, ValueError):
            log.warning("admin console: could not tell %s about a change", name)

    return send
