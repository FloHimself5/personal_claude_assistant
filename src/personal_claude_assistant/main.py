"""Entry point: `uv run assistant [--config config.yaml] [-v]`."""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import signal
import sys
import warnings
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

warnings.filterwarnings("ignore", message="SOCKS support in urllib3")  # noisy, harmless

# ruff: noqa: E402

from .config import load_settings
from .core.agent import MasterAgent
from .core.instance import acquire_single_instance
from .core.interfaces import AppContext, Channel
from .core.router import Router
from .core.sessions import SessionStore
from .todos.store import TodoStore
from .usage.events import UsageStore
from .usage.plan import RateLimitStore

log = logging.getLogger("assistant")


async def amain(config_path: str, verbose: bool = False) -> int:
    settings = load_settings(config_path)
    from .diagnostics.logsetup import setup_logging

    setup_logging(settings.logging, verbose)
    lock = acquire_single_instance(settings.data_dir / "bot.lock")  # held until the process exits
    if lock is None:
        log.error("Another assistant is already running (lock: %s).", settings.data_dir / "bot.lock")
        return 1
    ctx = AppContext(settings=settings)
    allowed: dict[str, set[str]] = {}

    dc = settings.channels.discord
    if dc.enabled:
        if not settings.discord_token:
            log.error("DISCORD_TOKEN is missing (put it in .env).")
            return 1
        from .channels.discord_ch import DiscordChannel

        ctx.channels["discord"] = DiscordChannel(settings.discord_token, dc)
        allowed["discord"] = {str(u) for u in dc.allowed_users}
    app_parts = _make_app_channel(settings, ctx, allowed)

    if not ctx.channels:
        log.error("No channel enabled in config.yaml.")
        return 1
    notify = _make_notify(settings, ctx, app_parts)
    proactive = notify.route()  # (channel, chat) for proactive posts; jobs/routines keep it
    if proactive is None:
        log.warning("no chat for proactive messages: set channels.discord.main_channel or enable the app")

    def own_chat(channel: str, chat_id: str) -> tuple[str, str]:
        """Scheduled routine turns ("routine:<id>") post (and ask) in the proactive chat."""
        if channel == "routine":
            return proactive or ("", "")
        if shared_main_to_notify(channel, chat_id):
            # app.session=shared runs app messages in the Discord main conversation; with notify.target
            # app/both, its tasks must ask and report where the user is (not only in Discord)
            return proactive or (channel, chat_id)
        return channel, chat_id

    def shared_main_to_notify(channel: str, chat_id: str) -> bool:
        dc = settings.channels.discord
        return (
            channel == "discord"
            and settings.app.enabled
            and settings.app.session == "shared"
            and settings.notify.target != "discord"
            and chat_id in {str(c) for c in dc.main_channels}
        )

    def own_key(key: str) -> tuple[str, str]:
        channel, _, chat_id = key.partition(":")
        return own_chat(channel, chat_id)

    error_store, error_tracker = _make_error_tracking(settings, notify)
    apply_guard = _make_apply_guard(settings)

    store = SessionStore(settings.data_dir / "state.db")
    todo_store = TodoStore(settings.data_dir / "state.db")
    usage_store = UsageStore(settings.data_dir / "state.db")
    rate_limits = RateLimitStore(settings.data_dir / "state.db")
    from .portfolio.quotes import QuoteService
    from .portfolio.service import PortfolioService
    from .portfolio.store import PortfolioStore

    portfolio_store = PortfolioStore(settings.data_dir / "state.db")
    portfolio = PortfolioService(portfolio_store, QuoteService(), settings.routines.stocks)
    health = _make_health(settings)
    from .usage.claude_code import make_classifier
    from .usage.credits import CreditService, CreditStore

    credit_store = CreditStore(settings.data_dir / "state.db") if settings.credits.enabled else None
    notifier = None
    if settings.dashboard.enabled:
        from .notify import Notifier, PushStore
        from .notify.vapid import load_or_create

        vapid, vapid_public = load_or_create(settings.data_dir / "vapid.json")
        notifier = Notifier(
            PushStore(settings.data_dir / "state.db"),
            vapid,
            vapid_public,
            settings.notifications.vapid_subject,
            settings.notifications.push_kinds,
        )
    library = _make_library(settings)
    bridge = manager = None
    registry: dict = {}
    fragments: list[str] = []
    turn_servers = None
    d = settings.delegation
    if d.enabled:
        from .delegation.bridge import ChatBridge
        from .delegation.manager import DelegationLimits, JobManager
        from .delegation.registry import load_registry
        from .delegation.store import JobStore
        from .tools.agents import button_choose
        from .tools.tasks import agents_prompt, create_task_tools

        registry = load_registry(d.registry)
        bridge = ChatBridge(ctx.channels, notifier=notifier)
        manager = JobManager(
            registry,
            JobStore(settings.data_dir / "state.db"),
            DelegationLimits(
                d.max_concurrent,
                d.default_max_turns,
                d.default_max_budget_usd,
                d.daily_budget_usd,
                d.max_buffer_mb,
            ),
            bridge,
            default_action=d.default_action,
            usage_store=usage_store,
            rate_limit_store=rate_limits,
            credit_store=credit_store,
        )
        bridge.manager = manager
        bridge.notify_route = notify.route  # re-posted task prompts go where the user is now
        if stale := manager.mark_stale_interrupted():
            log.info("%d delegated job(s) left active by the last run: marked interrupted", stale)
        dynamic = _make_dynamic_agents(settings, registry, library)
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

    debugger = None
    if manager is not None and bridge is not None and apply_guard is not None:
        debugger = _make_debugger(settings, manager, bridge, apply_guard)
    if debugger is not None:
        from .debugger.tools import DEBUG_PROMPT, create_debug_server

        fragments.append(DEBUG_PROMPT)
        dbg_inner = turn_servers
        dbg = debugger

        def debug_turn_servers(key: str):
            servers, names = dbg_inner(key) if dbg_inner else ({}, [])
            channel, chat_id = own_key(key)
            server, d_names = create_debug_server(dbg, channel, chat_id)
            return {**servers, "debug": server}, names + d_names

        turn_servers = debug_turn_servers
        _wire_investigate(error_tracker, debugger, notify, proactive)

    if library is not None:
        from .tools.agents import button_choose
        from .tools.library import LIBRARY_PROMPT, create_library_server

        fragments.append(LIBRARY_PROMPT)
        lib_inner = turn_servers
        inbox_dir = settings.data_dir / "inbox"

        def library_turn_servers(key: str):
            servers, names = lib_inner(key) if lib_inner else ({}, [])
            channel, chat_id = own_key(key)
            ch = ctx.channels.get(channel)
            choose = button_choose(ch, chat_id) if ch is not None and chat_id else None
            server, lib_names = create_library_server(library, inbox_dir, choose)
            return {**servers, "library": server}, names + lib_names

        turn_servers = library_turn_servers

    file_roots = files_open = None
    if library is not None:
        from .delegation.reports import ReportSaver
        from .tools.files import FILES_PROMPT, SendRoots, create_files_server

        fragments.append(FILES_PROMPT)
        saver = ReportSaver(library, settings.data_dir / "reports") if manager is not None else None
        jobs = manager.store if manager is not None else None
        roots = file_roots = SendRoots(settings.data_dir, library, jobs, registry)
        public_url = settings.dashboard.public_url if settings.dashboard.enabled else ""
        files_inner = turn_servers
        open_buttons = settings.files.open_buttons
        if bridge is not None and open_buttons:
            from .tools.mac_open import open_actions

            bridge.file_actions = lambda paths, notify: open_actions(roots.resolve_open, paths, notify)
        if open_buttons:
            from .tools.mac_open import open_on_mac

            async def files_open(ref: str, reveal: bool = False) -> str:
                return await open_on_mac(roots.resolve_open, ref, reveal)

        def files_turn_servers(key: str):
            servers, names = files_inner(key) if files_inner else ({}, [])
            channel, chat_id = own_key(key)
            ch = ctx.channels.get(channel)
            server, f_names = create_files_server(roots, ch, chat_id, saver, public_url, open_buttons)
            return {**servers, "files": server}, names + f_names

        turn_servers = files_turn_servers
        if bridge is not None and saver is not None:
            bridge.report_base_url = public_url
            bridge.report_file = lambda job: library.abspath(saver.save(job)[0])

    cal_client = _make_calendar(settings)
    if cal_client is not None:
        from .tools.calendar import button_confirm, create_calendar_server

        task_servers = turn_servers

        def calendar_turn_servers(key: str):
            servers, names = task_servers(key) if task_servers else ({}, [])
            channel, chat_id = own_key(key)
            ch = ctx.channels.get(channel)
            confirm = button_confirm(ch, chat_id) if ch is not None and chat_id else None
            server, cal_names = create_calendar_server(cal_client, confirm)
            return {**servers, "calendar": server}, names + cal_names

        turn_servers = calendar_turn_servers

    credit_service = None
    if credit_store is not None:
        credit_service = CreditService(
            credit_store,
            usage_store,
            settings.credits.prices,
            settings.dashboard.plan_usage_file,
            Path.home() / ".claude" / "projects",
            make_classifier(settings.agent.workspace, {n: s.path for n, s in registry.items()}),
            notice=settings.credits.notice,
            currency=settings.credits.currency,
            rate_fallback=settings.credits.usd_rate_fallback,
        )
    rt = settings.routines
    routine_store = None
    if rt.enabled and proactive is not None:
        from .routines.store import RoutineStore

        routine_store = RoutineStore(settings.data_dir / "state.db")
    alert = _alert_sender(settings, ctx, notify)
    location = _make_location(settings, alert)
    if location is not None:  # saved-place tools confirm with buttons in the asking chat
        from .location.tools import create_location_server
        from .tools.agents import button_choose

        loc_inner = turn_servers
        loc_svc = location

        def location_chooser(channel: str, chat_id: str):
            channel, chat_id = own_chat(channel, chat_id)
            ch = ctx.channels.get(channel)
            return button_choose(ch, chat_id) if ch is not None and chat_id else None

        def location_turn_servers(key: str):
            servers, names = loc_inner(key) if loc_inner else ({}, [])
            channel, _, chat_id = key.partition(":")
            server, _names = create_location_server(loc_svc, location_chooser(channel, chat_id))
            return {**servers, "location": server}, names  # tool names already allowed (extra_servers)

        location.chooser = location_chooser
        turn_servers = location_turn_servers
    provider = _make_context(settings, health, cal_client, todo_store, dc, location)
    context = provider if settings.context.enabled else None  # remark-style context features
    if context is not None:
        from .context.tools import create_context_tool
        from .core.prompt import CONTEXT_PROMPT

        fragments.append(CONTEXT_PROMPT)
    if provider is not None and settings.agent.glance:
        from .core.prompt import GLANCE_PROMPT

        fragments.append(GLANCE_PROMPT)
    media = _make_media(settings)
    if media is not None:
        from .core.prompt import MEDIA_PROMPT

        fragments.append(MEDIA_PROMPT)
    football = _make_football(settings)
    home = _make_smarthome(settings)
    if home is not None:
        from .smarthome.tools import HOME_PROMPT

        fragments.append(HOME_PROMPT)
    kitchen = _make_kitchen(settings)
    if kitchen is not None:
        from .kitchen.tools import KITCHEN_PROMPT

        fragments.append(KITCHEN_PROMPT)
    wx_warnings, transit = _make_warnings_transit(settings, alert, cal_client, todo_store, location)
    driving = _make_driving(settings, location)
    if transit is not None:
        transit.driving = driving  # car line in the transit briefing / leave-by reminder
    agent = MasterAgent(
        settings.agent,
        store,
        fragments,
        turn_servers,
        todo_store,
        usage_store,
        rate_limits,
        routine_store,
        credit_store,
        extra_servers={
            **_extra_servers(portfolio, health, football),
            **_warnings_transit_servers(wx_warnings, transit),
            **_driving_servers(driving),
            **_location_servers(location),
            **_home_servers(home),
            **_kitchen_servers(kitchen),
        },
        context_provider=provider,
        memory_tools=[create_context_tool(context)] if context is not None else None,
    )
    if bridge is not None and d.auto_answer:
        from .delegation.autoanswer import AutoAnswerer

        bridge.auto_answer = AutoAnswerer(agent.oneshot, registry)
    routine_service = None
    if routine_store is not None:
        routine_service = _make_routines(
            settings,
            ctx,
            routine_store,
            agent,
            manager,
            todo_store,
            usage_store,
            rate_limits,
            proactive,
            portfolio,
            cal_client,
            health,
            context,
        )
    if routine_service is not None:  # briefing lines (routines/collectors.py "warnings"/"transit")
        routine_service.base_ctx.extra.update(warnings=wx_warnings, transit=transit)
        if kitchen is not None:
            routine_service.base_ctx.extra["kitchen"] = kitchen  # best-before line (collectors "kitchen")
    router = Router(
        agent,
        ctx.channels,
        allowed,
        bridge,
        todo_store,
        routine_service,
        credit_service,
        portfolio,
        cal_client,
        context,
        media,
        football,
        stream_replies=settings.agent.stream_replies,
    )
    if library is not None and file_roots is not None:
        from .library.commands import files_command
        from .tools.files import send_ref

        roots_ = file_roots
        open_buttons_ = settings.files.open_buttons

        async def files_send(channel, chat_id: str, ref: str) -> None:
            await send_ref(roots_, channel, chat_id, ref, open_buttons_)

        dash_url = settings.dashboard.public_url if settings.dashboard.enabled else ""
        router.commands["files"] = files_command(library, ctx.channels, files_send, files_open, dash_url)
    if location is not None:
        router.commands["location"] = location.command
    if home is not None:
        from .smarthome.commands import light_command

        router.commands["light"] = router.commands["licht"] = light_command(home, ctx.channels)
    if kitchen is not None:
        from .kitchen.commands import cook_command, shop_command, stock_command

        router.commands["shop"] = shop_command(kitchen)
        router.commands["stock"] = stock_command(kitchen)
        router.commands["cook"] = cook_command(kitchen)
    if app_parts is not None:
        from .app_api.pairing import app_command

        router.commands["app"] = app_command(
            app_parts[1],
            app_parts[0].user_id,
            settings.dashboard.public_url,
            ctx.channels,
            settings.data_dir / "tmp",
        )
    if bridge is not None:
        bridge.relay = router.system_turn
    log.info("workspace: %s | model: %s", settings.agent.workspace, settings.agent.model or "default")

    stop = asyncio.Event()
    background: list[asyncio.Task] = []
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)

    tasks = [asyncio.create_task(ch.start(router.handle), name=ch.name) for ch in ctx.channels.values()]

    if manager is not None:
        background.append(asyncio.create_task(_resume_jobs(manager, ctx.channels), name="resume-jobs"))
        if (watchdog := _make_watchdog(settings, manager, bridge, notify)) is not None:
            background.append(asyncio.create_task(watchdog.run(stop), name="job-watchdog"))
    if apply_guard is not None and apply_guard.load() is not None:
        background.append(
            asyncio.create_task(_check_applied_fix(apply_guard, ctx.channels), name="applied-fix-check")
        )

    rc = settings.reminders
    if rc.enabled and alert is not None:
        from .reminders.service import ReminderService, ReminderStore

        reminders = ReminderService(
            todo_store, ReminderStore(settings.data_dir / "state.db"), alert, rc, notifier
        )
        background.append(asyncio.create_task(reminders.run(stop), name="reminders"))
        log.info(
            "reminders on (morning %s, %s min before timed todos)", rc.morning_time, rc.timed_lead_minutes
        )
    elif rc.enabled:
        log.warning("reminders enabled but no chat: set notify.target / channels.discord.main_channel")
    if wx_warnings is not None and wx_warnings.send is not None:
        background.append(asyncio.create_task(wx_warnings.run(stop), name="weather-warnings"))
    if transit is not None and transit.send is not None:
        background.append(asyncio.create_task(transit.run(stop), name="transit"))
    if location is not None:
        background.append(asyncio.create_task(location.run(stop), name="location"))
    connectivity = _make_connectivity(settings, alert, location)
    if connectivity is not None:
        background.append(asyncio.create_task(connectivity.run(stop), name="connectivity"))
    from .connectivity.phone import phone_command

    router.commands["phone"] = phone_command(settings.dashboard.public_url)
    if routine_service is not None:
        background.append(asyncio.create_task(routine_service.run(stop), name="routines"))
        log.info("routines on (#%s)", rt.channel_name)
    board_chat = next(iter(sorted(dc.main_channels)), None)
    if credit_service is not None:
        # Poll the status-line file every minute and post flip notices (no model call) proactively.

        async def _credit_send(text: str) -> None:
            await notify.send(text)

        background.append(asyncio.create_task(credit_service.run(stop, _credit_send), name="credits"))
    if settings.discord_board.enabled and "discord" in ctx.channels and board_chat is not None:
        from .board.service import BoardService
        from .board.store import KvStore
        from .delegation.store import JobStore

        board = BoardService(
            ctx.channels["discord"],  # type: ignore[arg-type]  # DiscordChannel has the board helpers
            str(board_chat),
            settings.discord_board,
            KvStore(settings.data_dir / "state.db"),
            usage_store,
            rate_limits,
            manager.store if manager is not None else JobStore(settings.data_dir / "state.db"),
            todo_store,
            settings.dashboard.plan_usage_file,
            d.daily_budget_usd,
            notifier=notifier,
            credits=credit_service,
        )
        background.append(asyncio.create_task(board.run(stop), name="board"))
        log.info("discord board on (#%s)", settings.discord_board.channel_name)
    elif settings.discord_board.enabled:
        log.warning("discord_board enabled but needs Discord with channels.discord.main_channel")
    dash_server = None
    if settings.dashboard.enabled:
        dash_server = await _start_dashboard(
            settings,
            ctx,
            usage_store,
            manager,
            registry,
            todo_store,
            store,
            agent,
            background,
            rate_limits,
            notifier,
            credit_service,
            portfolio,
            cal_client,
            location,
            app_parts=app_parts,
            media_on=media is not None,
            health=health,
            transit=transit,
            home=home,
            routines=routine_service,
            kitchen=kitchen,
        )
        dash_server.ctx.library = library
        dash_server.ctx.open_file = files_open
    mail_listener = None
    if settings.mail_listener.enabled:
        from .board.store import KvStore
        from .mail_listener import make_listener

        ml_channel, ml_chat = proactive or ("", "")
        mail_listener = make_listener(
            settings, KvStore(settings.data_dir / "state.db"), manager, ml_channel, ml_chat
        )
        if mail_listener is not None:
            background.append(asyncio.create_task(mail_listener.run(stop), name="mail-listener"))
            log.info(
                "mail listener on (%s, batch %s min)",
                settings.mail_listener.folder,
                settings.mail_listener.batch_minutes,
            )
    if settings.doctor.enabled:  # zero-token self-check: daily (failures/recoveries only) + /doctor
        from .doctor import setup_doctor
        from .doctor.commands import doctor_command

        doctor = setup_doctor(
            settings,
            ctx.channels,
            send=_text_sender(notify),
            registry=registry,
            calendar=cal_client,
            health=health,
            rate_limits=rate_limits,
            usage_store=usage_store,
            credits=credit_service,
            portfolio=portfolio,
            errors=error_store,
            connectivity=connectivity,
        )
        router.commands["doctor"] = doctor_command(doctor)
        if mail_listener is not None:
            doctor.checks["Mail listener"] = mail_listener.doctor_check
        if dash_server is not None:
            dash_server.ctx.doctor = doctor
        background.append(asyncio.create_task(doctor.run(stop), name="doctor"))
        log.info("self-check on (daily %s, /doctor)", settings.doctor.time)
    from .diagnostics.commands import errors_command

    router.commands["errors"] = errors_command(error_store)
    if dash_server is not None:
        dash_server.ctx.errors = error_store
    if (discord_ch := ctx.channels.get("discord")) is not None and hasattr(
        discord_ch, "setup_slash_commands"
    ):
        suggestions = slash_suggestions(router, library)
        if home is not None:
            suggestions["light"] = home.names
        discord_ch.setup_slash_commands(router.commands, suggestions)
    stopper = asyncio.create_task(stop.wait())
    done, _ = await asyncio.wait([*tasks, stopper], return_when=asyncio.FIRST_COMPLETED)

    exit_code = 0
    for t in done:
        if t is not stopper and t.exception():
            log.error("channel %s crashed", t.get_name(), exc_info=t.exception())
            exit_code = 1

    log.info("shutting down")
    if dash_server is not None:
        dash_server.ctx.stopping = True  # lets open live-update streams finish
        dash_server.should_exit = True
        dash_tasks = [t for t in background if t.get_name() == "dashboard"]
        if dash_tasks:
            await asyncio.wait(dash_tasks, timeout=5)
    if manager is not None:
        try:
            await manager.shutdown()  # running jobs -> interrupted, resumed on next start
        except Exception:
            log.exception("could not interrupt delegated jobs")
    await asyncio.gather(*(_stop(ch) for ch in ctx.channels.values()))
    for t in tasks:
        t.cancel()
    store.close()
    for t in background:
        t.cancel()
    if routine_store is not None:
        routine_store.close()
    todo_store.close()
    portfolio_store.close()
    if location is not None:
        location.store.close()
    if app_parts is not None:
        app_parts[0].log.close()
        app_parts[1].close()
    if health is not None:
        health.store.close()
    usage_store.close()
    logging.getLogger().removeHandler(error_tracker)
    error_store.close()
    return exit_code


def _make_error_tracking(settings, notify):
    """ErrorStore (state.db) + ERROR+ handler that posts new error kinds proactively (`notify`)."""
    from datetime import timedelta

    from .diagnostics.logsetup import apply_redaction
    from .diagnostics.tracker import ErrorStore, ErrorTracker

    lc = settings.logging
    store = ErrorStore(settings.data_dir / "state.db")
    send = None
    if lc.notify_errors and notify.route() is not None:

        async def send(text: str) -> None:
            await notify.send(text, importance="alert")

    tracker = ErrorTracker(store, send, lc.notify_per_hour, timedelta(hours=lc.requiet_hours))
    tracker.start()
    logging.getLogger().addHandler(tracker)
    apply_redaction()
    return store, tracker


def _make_notify(settings, ctx, app_parts):
    """Notify (core/notify.py): proactive posts to `notify.target` — the Discord main channel and/or the
    app chat (the app only while a device is paired; else Discord)."""
    from .core.notify import Notify

    dc = settings.channels.discord
    discord_chat = str(next(iter(sorted(dc.main_channels)), "")) if "discord" in ctx.channels else ""

    def chats() -> dict[str, str]:
        out = {"discord": discord_chat}  # order = fallback order
        if app_parts is not None:
            channel, devices = app_parts
            try:
                paired = bool(devices.list())
            except Exception:
                log.exception("notify: could not read paired devices")
                paired = False
            out["app"] = channel.chat_id if paired else ""
        return out

    notify = Notify(ctx.channels, settings.notify.target, chats, direct=frozenset({"discord"}))
    notify.install()  # jobs/routines may keep "notify" as their channel (also across restarts)
    if settings.notify.target != "discord" and app_parts is None:
        log.warning("notify.target=%s needs app.enabled; using Discord", settings.notify.target)
    return notify


def _make_watchdog(settings, manager, bridge, notify):
    """Delegated-job watchdog: reminders/re-posts for unanswered prompts, cancels stuck/stalled jobs."""
    from .delegation.watchdog import Watchdog, WatchdogConfig

    wc = settings.delegation.watchdog
    if not wc.enabled:
        return None
    cfg = WatchdogConfig(True, wc.waiting_remind_min, wc.waiting_cancel_min, wc.stalled_min)
    note = _text_sender(notify) if notify.route() is not None else None
    manager.watchdog = Watchdog(manager, cfg, note, bridge.repost if bridge is not None else None)
    return manager.watchdog


def _text_sender(notify, importance=None):
    async def send(text: str) -> None:
        await notify.send(text, importance=importance)

    return send


def _alert_sender(settings, ctx, notify):
    """async send(text, actions=None) for alerts (reminders, location, connectivity, weather, transit):
    `reminders.chat_id` (on `reminders.channel`) when set, else `notify`; None when there is no chat."""
    from .core.interfaces import send_with_actions

    rc = settings.reminders
    if rc.chat_id is None:
        if notify.route() is None:
            return None

        async def send(text: str, actions=None) -> None:
            await notify.send(text, actions, importance="alert")

        return send
    channel = ctx.channels.get(rc.channel)
    if channel is None:
        return None

    async def send_fixed(text: str, actions=None) -> None:
        if hasattr(channel, "wait_ready"):
            await channel.wait_ready()
        await send_with_actions(channel, str(rc.chat_id), text, actions, importance="alert")

    return send_fixed


def _make_apply_guard(settings):
    """ApplyGuard for applied debugger fixes (None when the debugger is off)."""
    if not settings.debugger.enabled:
        return None
    from .debugger.service import ApplyGuard, launchd_restart

    cfg = settings.debugger
    label = cfg.service_label

    async def restart() -> None:
        await launchd_restart(label)

    repo = cfg.repo or settings.base_dir
    return ApplyGuard(repo, restart, cfg.max_boots, cfg.ready_timeout_s)


def _make_debugger(settings, manager, bridge, guard):
    """DebuggerService when the debugger agent is registered (else a warning and None)."""
    cfg = settings.debugger
    if cfg.agent not in manager.registry:
        log.warning("debugger enabled but agents.yaml has no '%s' entry", cfg.agent)
        return None
    from functools import partial

    from .debugger.service import DebuggerService
    from .diagnostics.bundle import write_bundle

    svc = DebuggerService(
        cfg,
        manager,
        bridge,
        guard,
        guard.repo,
        partial(write_bundle, settings),
        settings.data_dir / "debug",
    )
    log.info("debugger on (agent %s, worktrees in %s)", cfg.agent, cfg.worktrees_dir)
    return svc


def _wire_investigate(tracker, debugger, notify, proactive) -> None:
    """Error notes get an "Investigate" button that starts the debugger in the proactive chat."""
    if proactive is None or tracker.send is None:
        return
    channel, chat_id = proactive

    async def send_actions(text: str, actions) -> None:
        await notify.send(text, actions, importance="alert")

    async def investigate(error_id: int) -> None:
        await debugger.investigate_error(channel, chat_id, error_id)

    tracker.send_actions = send_actions
    tracker.investigate = investigate


async def _check_applied_fix(guard, channels) -> None:
    """After a restart for an applied fix: confirm once the chat is connected, else roll back."""
    from .core.interfaces import OutgoingMessage

    async def ready() -> None:
        for ch in channels.values():
            wait_ready = getattr(ch, "wait_ready", None)
            if wait_ready is not None:
                await wait_ready()

    async def send(channel: str, chat_id: str, text: str) -> None:
        ch = channels.get(channel)
        if ch is not None:
            await ch.send(OutgoingMessage(chat_id=chat_id, text=text))

    try:
        outcome = await guard.after_start(ready, send)
        log.info("applied fix check: %s", outcome)
    except Exception:
        log.exception("applied fix check failed")


def slash_suggestions(router: Router, library=None) -> dict[str, Callable[[], list[tuple[str, str]]]]:
    """Autocomplete sources for Discord slash commands, from the stores the router already holds."""
    out: dict[str, Callable[[], list[tuple[str, str]]]] = {}
    if (todos := router.todo_store) is not None:
        out["done"] = lambda: [(str(t.id), f"#{t.id} {t.text}") for t in todos.list("open")]
    if router.bridge is not None and (manager := router.bridge.manager) is not None:
        out["cancel"] = lambda: [
            (j.id, f"{j.id} {j.agent}: {j.task}") for j in manager.store.list(active_only=True)
        ]
    if router.portfolio is not None and (pstore := router.portfolio.store) is not None:
        out["portfolio"] = lambda: [(p.symbol, f"{p.symbol} {p.name or ''}".strip()) for p in pstore.list()]
    if library is not None and "files" in router.commands:
        out["files"] = lambda: [(c, f"{c} ({n})") for c, n in library.categories().items()]
    if (routines := router.routines) is not None:
        out["routine"] = lambda: (
            [(b.key, f"{b.key}: {b.label}") for b in routines.builtins() if not b.hidden]
            + [(str(r.id), f"#{r.id} {r.name}") for r in routines.store.list()]
        )
    return out


async def _resume_jobs(manager, channels) -> None:
    """Once the chat channels are connected, resume jobs interrupted by the last restart."""
    for ch in channels.values():
        wait_ready = getattr(ch, "wait_ready", None)
        if wait_ready is not None:
            await wait_ready()
    try:
        resumed = await manager.resume_interrupted()
        if resumed:
            log.info("resumed %d interrupted job(s): %s", len(resumed), ", ".join(resumed))
    except Exception:
        log.exception("could not resume interrupted jobs")


def _make_health(settings):
    """HealthService when health.enabled and its provider can work (see health.make_health), else None."""
    if not settings.health.enabled:
        return None
    from .health import make_health

    tz = None
    if settings.routines.timezone:
        from zoneinfo import ZoneInfo

        tz = ZoneInfo(settings.routines.timezone)
    svc = make_health(settings, tz)
    if svc is not None:
        log.info("health on (%s)", settings.health.provider)
    return svc


def _make_library(settings):
    """LibraryStore when library.enabled; purges old trash on startup."""
    if not settings.library.enabled:
        return None
    from .library.store import LibraryStore

    store = LibraryStore(settings.data_dir / "state.db", settings.library.dir)
    if purged := store.purge_trash(settings.library.trash_days):
        log.info("purged %d trashed library file(s)", purged)
    if settings.library.finder_link:
        from .library.finder import ensure_finder_link

        ensure_finder_link(settings.library.finder_link, settings.library.dir)
    return store


def _make_dynamic_agents(settings, registry, library=None):
    """Agents Jarvis creates on request (create_agent), merged into `registry`."""
    d = settings.delegation
    if not d.models:
        return None
    from .delegation.dynamic import DynamicAgents, Limits

    c = d.created
    limits = Limits(
        models=dict(d.models),
        roots=list(d.agent_roots),
        repo_dir=settings.base_dir,
        data_dir=settings.data_dir,
        max_turns=dict(c.max_turns),
        max_budget_usd=dict(c.max_budget_usd),
        expire_days=c.expire_days,
        max_files=c.max_files,
        max_file_mb=c.max_file_mb,
        max_total_mb=c.max_total_mb,
        library=library.resolve if library is not None else None,
    )
    dynamic = DynamicAgents(settings.data_dir / "agents_dynamic.yaml", registry, limits)
    dynamic.load()
    return dynamic


def _make_media(settings):
    """Attachment handling (voice, photos, PDFs); purges old inbox files on startup."""
    m = settings.media
    if not m.enabled:
        return None
    import shutil

    from .media.inbox import purge_inbox
    from .media.processor import MediaProcessor
    from .media.transcribe import WhisperTranscriber

    inbox = settings.data_dir / "inbox"
    removed = purge_inbox(inbox, m.retention_days)
    if removed:
        log.info("purged %d old inbox file(s)", removed)
    if shutil.which("ffmpeg") is None:
        log.warning("ffmpeg not found: voice memos can't be transcribed (brew install ffmpeg)")
    return MediaProcessor(inbox, WhisperTranscriber(m.whisper_model, m.max_audio_min), m.max_mb)


def _make_location(settings, alert):
    """LocationService (OwnTracks) when location.enabled, else None; zone notes are alerts (`alert`)."""
    lc = settings.location
    if not lc.enabled:
        return None
    from zoneinfo import ZoneInfo

    from .board.store import KvStore
    from .location.geocode import ReverseGeocoder
    from .location.service import LocationService
    from .location.store import LocationStore

    rt = settings.routines
    tz = ZoneInfo(rt.timezone) if rt.timezone else None
    db = settings.data_dir / "state.db"

    async def send(text: str) -> None:
        await alert(text)

    svc = LocationService(
        lc,
        LocationStore(db),
        KvStore(db),
        ReverseGeocoder(lc.nominatim_url),
        send if alert is not None else None,
        tz,
    )
    if not os.environ.get("OWNTRACKS_USER") or not os.environ.get("OWNTRACKS_PASSWORD"):
        log.warning("location enabled but OwnTracks credentials missing: run `uv run owntracks-setup`")
    if not settings.dashboard.enabled:
        log.warning("location enabled but the dashboard is off: /owntracks is not served")
    log.info("location on (%d zone(s), history %s days)", len(lc.zones), lc.history_days)
    return svc


def _make_connectivity(settings, alert, location=None):
    """ConnectivityService (Tailscale watchdog + location freshness) when connectivity.enabled."""
    cc = settings.connectivity
    if not cc.enabled:
        return None
    from zoneinfo import ZoneInfo

    from .board.store import KvStore
    from .connectivity.service import ConnectivityService
    from .connectivity.tailscale import Tailscale

    rt = settings.routines
    tz = ZoneInfo(rt.timezone) if rt.timezone else None

    async def send(text: str) -> None:
        await alert(text)

    probe = None
    if settings.dashboard.public_url:
        import httpx

        health_url = settings.dashboard.public_url.rstrip("/") + "/healthz"

        async def probe() -> bool:
            async with httpx.AsyncClient(timeout=8) as client:
                return (await client.get(health_url)).status_code == 200

    ts = Tailscale(
        cc.tailscale_cli,
        settings.dashboard.port,
        manage_serve=cc.manage_serve,
        start_wait_seconds=cc.start_wait_seconds,
        probe=probe,
    )
    if not ts.supported:
        log.info("tailscale check skipped (not macOS or %s missing)", cc.tailscale_cli)
    log.info("connectivity watchdog on (every %s min)", cc.check_minutes)
    return ConnectivityService(
        cc,
        ts if ts.supported else None,
        KvStore(settings.data_dir / "state.db"),
        send if alert is not None else None,
        location,
        tz,
    )


def _location_servers(location) -> dict:
    if location is None:
        return {}
    from .location.tools import create_location_server

    return {"location": create_location_server(location)}


def _make_context(settings, health, calendar, todo_store, dc, location=None):
    """ContextService (day-context line and/or glance block for Jarvis), None when both are off."""
    if not settings.context.enabled and not settings.agent.glance:
        return None
    from zoneinfo import ZoneInfo

    from .board.store import KvStore
    from .context.service import ContextService

    rt = settings.routines
    kv = KvStore(settings.data_dir / "state.db")
    weather = None
    if rt.weather.city or (rt.weather.lat is not None and rt.weather.lon is not None):
        from .routines.collectors import CollectCtx
        from .routines.collectors import weather as collect_weather

        async def weather():
            ctx = CollectCtx(datetime.now(), todo_store, None, None, None, None, settings.agent.web, rt, kv)
            return await collect_weather(ctx, "context")

    log.info("day context %s, glance %s", settings.context.enabled, settings.agent.glance)
    service = ContextService(
        kv,
        health=health,
        calendar=calendar,
        weather=weather,
        tz=ZoneInfo(rt.timezone) if rt.timezone else None,
        private_chats={f"discord:{c}" for c in dc.main_channels},
        private_only=settings.context.private_only,
        remarks=settings.context.enabled,
        todos=todo_store,
        cache_seconds=settings.context.cache_minutes * 60,
        place=location.zone_label if location is not None else None,
    )
    if calendar is not None:
        calendar.on_change.append(service.invalidate_calendar)  # Jarvis changed an event
    return service


def _extra_servers(portfolio, health=None, football=None) -> dict:
    from .tools.portfolio import create_portfolio_server

    servers = {"portfolio": create_portfolio_server(portfolio)}
    if health is not None:
        from .tools.health import create_health_server

        servers["health"] = create_health_server(health)
    if football is not None:
        from .tools.football import create_football_server

        servers["football"] = create_football_server(football)
    return servers


def _make_warnings_transit(settings, alert, calendar, todo_store, location=None):
    """(WarningsService | None, TransitService | None); notes are alerts (`alert`)."""
    wc, tc = settings.warnings, settings.transit
    if not wc.enabled and not tc.enabled:
        return None, None
    from zoneinfo import ZoneInfo

    from .board.store import KvStore

    rt = settings.routines
    tz = ZoneInfo(rt.timezone) if rt.timezone else None
    kv = KvStore(settings.data_dir / "state.db")

    async def send(text: str, actions=None) -> None:
        await alert(text, actions)

    sender = send if alert is not None else None
    wx = tr = None
    if wc.enabled:
        from .routines.collectors import CollectCtx, _locate
        from .warnings.service import WarningsService

        async def locate():
            c = CollectCtx(datetime.now(), todo_store, None, None, None, None, settings.agent.web, rt, kv)
            loc = await _locate(c)
            return (loc[0], loc[1]) if loc else None

        async def send_text(text: str) -> None:
            await send(text)

        here = location.warn_position if location is not None else None
        wx = WarningsService(wc, kv, locate, send_text if sender else None, tz, here=here)
        log.info("weather warnings on (min %s, notify %s)", wc.min_severity, wc.notify_severity)
    if tc.enabled:
        from .transit.client import RateLimiter, TransitClient
        from .transit.efa import EfaClient
        from .transit.service import TransitService

        limiter = RateLimiter(tc.rate_per_minute)
        if tc.provider == "hafas":
            client = TransitClient(tc.api_url, tc.products, limiter)
        else:
            client = EfaClient(tc.efa_url, tc.products, limiter)
        away = location.away_position if location is not None else None
        home_pos = location.home_position if location is not None else None
        tr = TransitService(tc, client, kv, calendar, sender, tz, here=away, home_pos=home_pos)
        if not tc.home and not tc.home_stop_id and location is None:
            log.warning("transit enabled but transit.home is empty: no leave-by reminders")
        log.info(
            "transit on (%s, buffer %s min, lead %s min)", tc.provider, tc.buffer_minutes, tc.lead_minutes
        )
    return wx, tr


def _warnings_transit_servers(wx, transit) -> dict:
    servers: dict = {}
    if wx is not None:
        from .warnings.tools import create_warnings_server

        servers["warnings"] = create_warnings_server(wx)
    if transit is not None:
        from .transit.tools import create_transit_server

        servers["transit"] = create_transit_server(transit)
    return servers


def _make_driving(settings, location=None):
    """DrivingService (TomTom, key TOMTOM_API_KEY) when driving.enabled, else None."""
    cfg = settings.driving
    if not cfg.enabled:
        return None
    key = os.environ.get("TOMTOM_API_KEY", "").strip()
    if not key:
        log.warning("driving enabled but TOMTOM_API_KEY is not set: car routing off")
        return None
    from zoneinfo import ZoneInfo

    from .driving.client import DrivingClient
    from .driving.service import DrivingService

    ttl = cfg.cache_minutes * 60
    client = DrivingClient(
        key, api_url=cfg.api_url, country=cfg.country, daily_cap=cfg.daily_cap, route_ttl=ttl
    )
    tz = ZoneInfo(settings.routines.timezone) if settings.routines.timezone else None
    svc = DrivingService(
        cfg,
        client,
        here=location.away_position if location is not None else None,
        home_pos=location.home_position if location is not None else None,
        home_text=settings.transit.home,
        buffer_minutes=settings.transit.buffer_minutes,
        tz=tz,
    )
    log.info("driving on (TomTom, cap %s/day)", cfg.daily_cap)
    return svc


def _driving_servers(driving) -> dict:
    if driving is None:
        return {}
    from .driving.tools import create_driving_server

    return {"driving": create_driving_server(driving)}


def _make_smarthome(settings):
    """HomeService over the Hue bridge (smarthome.enabled + paired credentials), else None."""
    sc = settings.smarthome
    if not sc.enabled:
        return None
    from .smarthome.hue import HueClient, load_credentials
    from .smarthome.service import HomeService

    path = sc.hue.credentials if sc.hue.credentials.is_absolute() else settings.data_dir / sc.hue.credentials
    creds = load_credentials(path)
    if creds is None:
        log.warning("smarthome: no Hue credentials at %s; lights disabled", path.name)
        return None
    log.info("smarthome on (Hue%s)", "" if sc.hue.host else ", bridge discovery")
    return HomeService(HueClient(creds, sc.hue.host, ttl=sc.hue.cache_seconds))


def _make_kitchen(settings):
    """KitchenService over data/kitchen.db (kitchen.enabled), else None."""
    kc = settings.kitchen
    if not kc.enabled:
        return None
    from .kitchen.off import OpenFoodFacts
    from .kitchen.service import KitchenService
    from .kitchen.store import KitchenStore

    log.info("kitchen on (shopping, stock, recipes)")
    off = OpenFoodFacts() if kc.open_food_facts else None
    return KitchenService(KitchenStore(settings.data_dir / "kitchen.db"), off, kc.expiring_days)


def _kitchen_servers(kitchen) -> dict:
    if kitchen is None:
        return {}
    from .kitchen.tools import create_kitchen_server

    return {"kitchen": create_kitchen_server(kitchen)}


def _home_servers(home) -> dict:
    if home is None:
        return {}
    from .smarthome.tools import create_home_server

    return {"home": create_home_server(home)}


def _make_football(settings):
    """FootballService over routines.football (OpenLigaDB), else None."""
    rt = settings.routines
    if not rt.football:
        return None
    from zoneinfo import ZoneInfo

    from .board.store import KvStore
    from .football.service import FootballService

    tz = ZoneInfo(rt.timezone) if rt.timezone else None
    return FootballService(rt.football, KvStore(settings.data_dir / "state.db"), tz=tz)


def _make_calendar(settings):
    """GoogleCalendarClient when calendar.enabled (works once `uv run calendar-auth` has run), else None."""
    cc = settings.calendar
    if not cc.enabled:
        return None
    from zoneinfo import ZoneInfo

    from .calendar_g.auth import TokenProvider
    from .calendar_g.client import GoogleCalendarClient

    tokens = TokenProvider(cc.credentials_dir)
    if not tokens.available():
        log.warning("calendar enabled but not authorized yet: run `uv run calendar-auth`")
    tz = ZoneInfo(settings.routines.timezone) if settings.routines.timezone else None
    log.info("calendar on (%s)", ", ".join(cc.calendars) or "all selected calendars")
    return GoogleCalendarClient(tokens, cc.calendars, tz)


def _make_routines(
    settings,
    ctx,
    routine_store,
    agent,
    manager,
    todo_store,
    usage_store,
    rate_limits,
    proactive,
    portfolio=None,
    calendar=None,
    health=None,
    context=None,
):
    from .board.store import KvStore
    from .delegation.store import JobStore
    from .routines.collectors import CollectCtx
    from .routines.service import RoutineService

    rt = settings.routines
    db = settings.data_dir / "state.db"
    base = CollectCtx(
        now=datetime.now(),
        todos=todo_store,
        jobs=manager.store if manager is not None else JobStore(db),
        usage=usage_store,
        rate_limits=rate_limits,
        plan_file=settings.dashboard.plan_usage_file,
        web=settings.agent.web,
        cfg=rt,
        kv=KvStore(db),
        portfolio=portfolio,
        calendar=calendar,
        health=health,
        context=context,
        registry=manager.registry if manager is not None else None,
    )
    models = settings.agent.models
    return RoutineService(
        rt,
        routine_store,
        ctx.channels[proactive[0]],  # Discord / fan-out: #routines via find_text_channel
        proactive[1],
        base,
        agent,
        manager,
        rt.compose_model or models.get("haiku") or settings.agent.model,
    )


async def _start_dashboard(
    settings,
    ctx,
    usage_store,
    manager,
    registry,
    todo_store,
    store,
    agent,
    background,
    rate_limits=None,
    notifier=None,
    credit_service=None,
    portfolio=None,
    calendar=None,
    location=None,
    *,
    app_parts=None,
    media_on: bool = False,
    health=None,
    transit=None,
    home=None,
    routines=None,
    kitchen=None,
):
    import uvicorn

    from .dashboard.app import create_app, resolve_token
    from .dashboard.context import DashboardContext
    from .dashboard.health import install_log_buffer
    from .delegation.store import JobStore
    from .usage.claude_code import CachedScanner, make_classifier

    dcfg = settings.dashboard
    token = resolve_token(settings.data_dir)
    classify = make_classifier(settings.agent.workspace, {n: s.path for n, s in registry.items()})
    discord_ch = ctx.channels.get("discord")

    def discord_connected() -> bool | None:
        client = getattr(discord_ch, "client", None)
        return client.is_ready() if client is not None else None

    dctx = DashboardContext(
        settings=settings,
        usage_store=usage_store,
        job_store=manager.store if manager is not None else JobStore(settings.data_dir / "state.db"),
        registry=registry,
        todo_store=todo_store,
        session_store=store,
        health=install_log_buffer(),
        token=token,
        started_at=datetime.now().astimezone(),
        job_manager=manager,
        agent=agent,
        rate_limits=rate_limits,
        claude_scanner=CachedScanner(Path.home() / ".claude" / "projects", classify, 60),
        discord_connected=discord_connected,
        notifier=notifier,
        credits=credit_service,
        portfolio=portfolio,
        calendar=calendar,
        health_archive=getattr(health, "archive", None),
    )
    app = create_app(dctx)
    if location is not None:
        _mount_owntracks(app, location, settings.location)
    if app_parts is not None:
        _mount_app_api(
            app, settings, app_parts, location, media_on, dctx, health, transit, home, routines, kitchen
        )
    server = uvicorn.Server(
        uvicorn.Config(app, host=dcfg.host, port=dcfg.port, log_level="warning", lifespan="off")
    )
    server.ctx = dctx  # type: ignore[attr-defined]  # used on shutdown to end live streams
    background.append(asyncio.create_task(server.serve(), name="dashboard"))
    log.info("Dashboard: http://%s:%s (login link: desktop app)", dcfg.host, dcfg.port)
    return server


def _mount_owntracks(app, location, lc) -> None:
    """POST /owntracks (HTTP Basic from .env, not the dashboard cookie); skipped without credentials."""
    user = os.environ.get("OWNTRACKS_USER", "").strip()
    password = os.environ.get("OWNTRACKS_PASSWORD", "").strip()
    if not user or not password:
        return
    from .location.api import owntracks_router

    app.include_router(
        owntracks_router(
            location, user, password, max_body=lc.max_body_kb * 1024, rate_per_minute=lc.rate_per_minute
        )
    )
    log.info("OwnTracks endpoint on /owntracks")


def _make_app_channel(settings, ctx, allowed):
    """Companion-app channel (app.enabled): (AppChannel, DeviceStore) registered as channel "app"."""
    if not settings.app.enabled:
        return None
    if not settings.dashboard.enabled:
        log.warning("app.enabled needs dashboard.enabled (the API runs on the dashboard server)")
        return None
    from .app_api.devices import DeviceStore
    from .app_api.pairing import owner_id
    from .channels.app_ch import AppChannel
    from .channels.app_log import AppLog

    user = owner_id(settings)
    session = None
    if settings.app.session == "shared":
        mains = sorted(settings.channels.discord.main_channels)
        if mains and settings.channels.discord.enabled:
            session = f"discord:{mains[0]}"
        else:
            log.warning("app.session=shared needs a Discord main_channel; using a separate session")
    db = settings.data_dir / "app.db"
    channel = AppChannel(AppLog(db, settings.app.keep_events), user, session=session)
    ctx.channels["app"] = channel
    allowed["app"] = {user}
    return channel, DeviceStore(db)


def _health_sink(settings, health):
    """HealthIngest for POST /api/v1/health when the health provider is app or auto."""
    if health is None or getattr(health, "archive", None) is None or settings.health.provider == "zepp":
        return None
    from .health.app import HealthIngest

    return HealthIngest(health.archive, health.store)


def _widget_feed(settings, dctx, transit=None):
    """WidgetFeed for GET /api/v1/widgets: todos, next calendar event (+ leave-by), job-hunt line."""
    from .app_api.widgets import WidgetFeed, pipeline_line

    return WidgetFeed(
        dctx.todo_store,
        calendar=dctx.calendar,
        transit=transit,
        job_hunt=pipeline_line(dctx.registry, settings.routines.exports_facts),
    )


def _today_feed(settings, dctx, transit=None, routines=None):
    """TodayFeed for GET /api/v1/today: events (+ leave-by), due todos, decisions, routines today."""
    from zoneinfo import ZoneInfo

    from .app_api.today import TodayFeed

    tz = ZoneInfo(settings.routines.timezone) if settings.routines.timezone else None
    return TodayFeed(
        now_fn=lambda: datetime.now(tz).astimezone(tz),
        todos=dctx.todo_store,
        calendar=dctx.calendar,
        transit=transit,
        driving=getattr(transit, "driving", None),
        jobs=dctx.job_store,
        routines=routines,
    )


def _mount_app_api(
    app,
    settings,
    app_parts,
    location,
    media_on: bool,
    dctx,
    health=None,
    transit=None,
    home=None,
    routines=None,
    kitchen=None,
):
    from importlib.metadata import PackageNotFoundError, version

    from .app_api.api import app_api_router

    try:
        ver = version("personal-claude-assistant")
    except PackageNotFoundError:
        ver = "0"
    channel, devices = app_parts
    dctx.web_sessions.is_active = devices.is_active
    dctx.web_sessions.persist_to(settings.data_dir / "app.db")
    app.include_router(
        app_api_router(
            channel,
            devices,
            version=ver,
            location=location,
            inbox=settings.data_dir / "inbox" if media_on else None,
            max_upload=int(settings.app.max_upload_mb * 1024 * 1024),
            location_body=settings.location.max_body_kb * 1024,
            rate_per_minute=settings.app.rate_per_minute,
            features={"streaming": settings.agent.stream_replies},
            dashboard=dctx.web_sessions,
            health=_health_sink(settings, health),
            widgets=_widget_feed(settings, dctx, transit),
            today=_today_feed(settings, dctx, transit, routines),
            home=home,
            kitchen=kitchen,
            jobs=dctx.job_manager,
        )
    )
    if dctx.job_manager is not None:  # live sub-agent activity -> job.updated / job.finished on /events
        dctx.job_manager.live.listeners.append(channel.broadcast)
    log.info("Companion app API on /api/v1 (pair: /app pair or uv run app-pair)")


async def _stop(ch: Channel) -> None:
    try:
        await ch.stop()
    except Exception:
        log.exception("error stopping %s", ch.name)


def run() -> None:
    from . import bootguard

    bootguard.run()  # no-op when the launchd entry already ran it before importing the app
    parser = argparse.ArgumentParser(description="Personal Claude assistant")
    parser.add_argument("--config", default="config.yaml")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args()

    # bootstrap until amain() applies config `logging` (daily file + errors.log, redacted, quiet stdout)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.WARNING,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
    )
    from .dashboard.health import install_log_buffer

    install_log_buffer()
    sys.exit(asyncio.run(amain(args.config, args.verbose)))


if __name__ == "__main__":
    run()
