"""Phase 2: delegation + the per-turn MCP server chain (`turn_servers`: tasks, debug, library, files,
calendar, location), credits, routine store, alert sender."""

from __future__ import annotations

import logging
from pathlib import Path

from ..core.notice import tagged
from .features import _make_dynamic_agents, _make_location
from .ops import _alert_sender, _make_debugger, _wire_investigate
from .services import _make_calendar
from .state import App

log = logging.getLogger("assistant")


def build_tools(app: App) -> None:
    _delegation(app)
    _debugger(app)
    _library_tools(app)
    _files_tools(app)
    _calendar_tools(app)
    _credits_routines_alert(app)
    _location_tools(app)


def _delegation(app: App) -> None:
    settings, ctx = app.settings, app.ctx
    d = settings.delegation
    if not d.enabled:
        return
    from ..delegation.bridge import ChatBridge
    from ..delegation.manager import DelegationLimits, JobManager
    from ..delegation.registry import load_registry
    from ..delegation.store import JobStore
    from ..tools.agents import button_choose
    from ..tools.tasks import agents_prompt, create_task_tools

    registry = app.registry = load_registry(d.registry)
    fragments, own_key = app.fragments, app.own_key
    bridge = app.bridge = ChatBridge(ctx.channels, notifier=app.notifier)
    bridge.lang = settings.notifications.language
    manager = app.manager = JobManager(
        registry,
        JobStore(settings.data_dir / "state.db"),
        DelegationLimits(
            d.max_concurrent,
            d.default_max_turns,
            d.default_max_budget_usd,
            d.daily_budget_usd,
            d.max_buffer_mb,
            models=dict(d.models),
        ),
        bridge,
        default_action=d.default_action,
        usage_store=app.usage_store,
        rate_limit_store=app.rate_limits,
        credit_store=app.credit_store,
        run_slots=app.run_slots,
        budget=app.budget,
    )
    bridge.manager = manager
    manager.role, manager.admin_name = settings.instance.role, settings.instance.admin_name
    manager.user_enabled_tools = list(d.user_enabled_tools)
    bridge.notify_route = app.notify.route  # re-posted task prompts go where the user is now
    if stale := manager.mark_stale_interrupted():
        log.info("%d delegated job(s) left active by the last run: marked interrupted", stale)
    dynamic = _make_dynamic_agents(settings, registry, app.library)
    if registry or dynamic is not None:
        slot = len(fragments)
        fragments.append(agents_prompt(registry, can_create=dynamic is not None))
        if dynamic is not None:  # created/removed agent -> new fragment -> prompt rebuild

            def _refresh_agents_prompt() -> None:
                fragments[slot] = agents_prompt(registry, can_create=True)

            dynamic.on_change = _refresh_agents_prompt

        def turn_servers(key: str):
            channel, chat_id = own_key(key)  # routine turns: tasks report there
            ch = ctx.channels.get(channel)
            choose = button_choose(ch, chat_id) if ch is not None and chat_id else None
            server, names = create_task_tools(
                manager, bridge, ctx.channels, registry, channel, chat_id, dynamic, choose
            )
            return {"tasks": server}, names

        app.turn_servers = turn_servers


def _debugger(app: App) -> None:
    if app.manager is not None and app.bridge is not None and app.apply_guard is not None:
        app.debugger = _make_debugger(app.settings, app.manager, app.bridge, app.apply_guard)
    if app.debugger is None:
        return
    from ..debugger.tools import DEBUG_PROMPT, create_debug_server

    app.fragments.append(DEBUG_PROMPT)
    dbg_inner = app.turn_servers
    dbg = app.debugger
    own_key = app.own_key
    hints = None
    if app.settings.instance.role == "admin":
        from ..debugger.hints import DebuggerHints

        hints = app.debugger_hints = DebuggerHints.in_workspace(app.settings.agent.workspace)
        dbg.hints = hints

    def debug_turn_servers(key: str):
        servers, names = dbg_inner(key) if dbg_inner else ({}, [])
        channel, chat_id = own_key(key)
        server, d_names = create_debug_server(dbg, channel, chat_id, hints)
        return {**servers, "debug": server}, names + d_names

    app.turn_servers = debug_turn_servers
    _wire_investigate(app.error_tracker, app.debugger, app.notify, app.proactive)


def _library_tools(app: App) -> None:
    library = app.library
    if library is None:
        return
    from ..tools.agents import button_choose
    from ..tools.library import LIBRARY_PROMPT, create_library_server

    app.fragments.append(LIBRARY_PROMPT)
    lib_inner = app.turn_servers
    inbox_dir = app.settings.data_dir / "inbox"
    ctx, own_key = app.ctx, app.own_key

    def library_turn_servers(key: str):
        servers, names = lib_inner(key) if lib_inner else ({}, [])
        channel, chat_id = own_key(key)
        ch = ctx.channels.get(channel)
        choose = button_choose(ch, chat_id) if ch is not None and chat_id else None
        server, lib_names = create_library_server(library, inbox_dir, choose)
        return {**servers, "library": server}, names + lib_names

    app.turn_servers = library_turn_servers


def _files_tools(app: App) -> None:
    library = app.library
    if library is None:
        return
    from claude_agent_sdk import create_sdk_mcp_server

    from ..delegation.reports import ReportSaver
    from ..tools.files import FILES_PROMPT, SendRoots, file_tools

    settings, manager, bridge = app.settings, app.manager, app.bridge
    ctx, own_key = app.ctx, app.own_key
    app.fragments.append(FILES_PROMPT)
    saver = ReportSaver(library, settings.data_dir / "reports") if manager is not None else None
    jobs = manager.store if manager is not None else None
    roots = app.file_roots = SendRoots(
        settings.data_dir, library, jobs, app.registry, auto_open_max_mb=settings.files.auto_open_max_mb
    )
    public_url = settings.dashboard.public_url if settings.dashboard.enabled else ""
    files_inner = app.turn_servers
    open_buttons = settings.files.open_buttons
    if bridge is not None and open_buttons:
        from ..tools.mac_open import open_actions

        bridge.file_actions = lambda paths, notify: open_actions(roots.resolve_open, paths, notify)
    if open_buttons:
        from ..tools.mac_open import open_on_mac

        async def files_open(ref: str, reveal: bool = False) -> str:
            return await open_on_mac(roots.resolve_open, ref, reveal)

        app.files_open = files_open

    def files_turn_servers(key: str):
        servers, names = files_inner(key) if files_inner else ({}, [])
        channel, chat_id = own_key(key)
        ch = ctx.channels.get(channel)
        tools = file_tools(roots, ch, chat_id, saver, public_url, open_buttons)
        for a in app.features:  # built after this phase, hence looked up per turn
            if a.feature.name == "files":  # files_find / rename / move / delete share the server
                tools += a.feature.chat_tools()
        server = create_sdk_mcp_server(name="files", tools=tools)
        return {**servers, "files": server}, names + [f"mcp__files__{t.name}" for t in tools]

    app.turn_servers = files_turn_servers
    if bridge is not None and saver is not None:
        bridge.report_base_url = public_url
        bridge.report_file = lambda job: library.abspath(saver.save(job)[0])


def _calendar_tools(app: App) -> None:
    cal_client = app.cal_client = _make_calendar(app.settings)
    if cal_client is None:
        return
    from ..tools.calendar import button_confirm, create_calendar_server

    task_servers = app.turn_servers
    ctx, own_key = app.ctx, app.own_key

    def calendar_turn_servers(key: str):
        servers, names = task_servers(key) if task_servers else ({}, [])
        channel, chat_id = own_key(key)
        ch = ctx.channels.get(channel)
        confirm = button_confirm(ch, chat_id) if ch is not None and chat_id else None
        server, cal_names = create_calendar_server(cal_client, confirm)
        return {**servers, "calendar": server}, names + cal_names

    app.turn_servers = calendar_turn_servers


def _credits_routines_alert(app: App) -> None:
    settings = app.settings
    if app.credit_store is not None:
        from ..usage.claude_code import make_classifier
        from ..usage.credits import CreditService

        app.credit_service = CreditService(
            app.credit_store,
            app.usage_store,
            settings.credits.prices,
            settings.dashboard.plan_usage_file,
            Path.home() / ".claude" / "projects",
            make_classifier(settings.agent.workspace, {n: s.path for n, s in app.registry.items()}),
            notice=settings.credits.notice,
            currency=settings.credits.currency,
            rate_fallback=settings.credits.usd_rate_fallback,
        )
    if settings.routines.enabled and app.proactive is not None:
        from ..routines.store import RoutineStore

        app.routine_store = RoutineStore(settings.data_dir / "state.db")
    app.alert = _alert_sender(settings, app.ctx, app.notify)


def _location_tools(app: App) -> None:
    location = app.location = _make_location(app.settings, tagged(app.alert, "nudge", open="today"))
    if location is None:
        return
    # saved-place tools confirm with buttons in the asking chat
    from ..location.tools import create_location_server
    from ..tools.agents import button_choose

    loc_inner = app.turn_servers
    ctx, own_chat = app.ctx, app.own_chat

    def location_chooser(channel: str, chat_id: str):
        channel, chat_id = own_chat(channel, chat_id)
        ch = ctx.channels.get(channel)
        return button_choose(ch, chat_id) if ch is not None and chat_id else None

    def location_turn_servers(key: str):
        servers, names = loc_inner(key) if loc_inner else ({}, [])
        channel, _, chat_id = key.partition(":")
        server, _names = create_location_server(location, location_chooser(channel, chat_id))
        return {**servers, "location": server}, names  # tool names already allowed (extra_servers)

    location.chooser = location_chooser
    app.turn_servers = location_turn_servers
