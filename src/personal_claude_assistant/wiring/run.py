"""Phase 4: start channels + background services, wait for a stop signal or a crash, shut down."""

from __future__ import annotations

import asyncio
import logging
import signal

from ..core.interfaces import Channel, ChannelRefused
from ..core.notice import tagged
from .features import _make_connectivity
from .features_loop import close_features, doctor_contributions, start_feature_tasks
from .ops import (
    _check_applied_fix,
    _make_watchdog,
    _resume_jobs,
    _text_sender,
    slash_suggestions,
)
from .roles import system_sender, wire_ops
from .state import App
from .web import _start_dashboard

log = logging.getLogger("assistant")


def install_stop_signals(loop, stop: asyncio.Event, signal_fn=signal.signal) -> None:
    """SIGINT/SIGTERM set ``stop``. Windows event loops have no ``add_signal_handler``: fall back to
    ``signal.signal`` there (Ctrl-C and service stop still shut down cleanly)."""
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:
            signal_fn(sig, lambda *_: loop.call_soon_threadsafe(stop.set))


async def run_app(app: App) -> int:
    app.stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    install_stop_signals(loop, app.stop)

    app.tasks = [asyncio.create_task(_run_channel(app, ch), name=ch.name) for ch in app.ctx.channels.values()]
    _start_jobs(app)
    _start_alerts(app)
    _start_board(app)
    start_feature_tasks(app, _bg)
    await _start_dashboard_server(app)
    _start_mail_doctor(app)
    _finish_commands(app)

    stopper = asyncio.create_task(app.stop.wait())
    done, _ = await asyncio.wait([*app.tasks, stopper], return_when=asyncio.FIRST_COMPLETED)

    exit_code = 0
    for t in done:
        if t is not stopper and t.exception():
            log.error("channel %s crashed", t.get_name(), exc_info=t.exception())
            exit_code = 1
    await _shutdown(app)
    return exit_code


async def _run_channel(app: App, ch: Channel) -> None:
    """One channel until the end. One that its service refuses (invalid token) is taken out and the rest goes
    on: ending the server would only make the service manager start it again and again."""
    try:
        await ch.start(app.router.handle)
    except ChannelRefused as e:
        app.ctx.channels.pop(ch.name, None)  # notices go to the other channels from here on
        log.error("channel %s is off: %s; the other channels keep running", ch.name, e)
        await app.stop.wait()


def _bg(app: App, coro, name: str) -> None:
    app.background.append(asyncio.create_task(coro, name=name))


def _start_jobs(app: App) -> None:
    manager, stop = app.manager, app.stop
    if manager is not None:
        _bg(app, _resume_jobs(manager, app.ctx.channels), "resume-jobs")
        if (watchdog := _make_watchdog(app.settings, manager, app.bridge, app.notify)) is not None:
            _bg(app, watchdog.run(stop), "job-watchdog")
    if app.debugger is not None and app.settings.debugger.nightly.enabled:
        from ..debugger.nightly import make_nightly

        nightly = make_nightly(
            app.settings,
            app.debugger,
            app.error_store,
            app.notify,
            app.proactive,
            applog=lambda: getattr(app.ctx.channels.get("app"), "log", None),
        )
        if nightly is not None:
            _bg(app, nightly.run(stop), "nightly-debug")
    if app.apply_guard is not None and app.apply_guard.load() is not None:
        _bg(app, _check_applied_fix(app.apply_guard, app.ctx.channels), "applied-fix-check")


def _start_alerts(app: App) -> None:
    settings, stop = app.settings, app.stop
    rc = settings.reminders
    if rc.enabled and app.alert is not None:
        from ..reminders.service import ReminderService, ReminderStore

        reminders = ReminderService(
            app.todo_store,
            ReminderStore(settings.data_dir / "state.db"),
            tagged(app.alert, "time_critical", open="today"),
            rc,
            app.notifier,
            cards=rc.channel == "app" and rc.chat_id is not None,
            ring=tagged(app.alert, "time_critical", open="today", rings=True),
        )
        _bg(app, reminders.run(stop), "reminders")
        log.info(
            "reminders on (morning %s, %s min before timed todos)", rc.morning_time, rc.timed_lead_minutes
        )
    elif rc.enabled:
        log.warning("reminders enabled but no chat: set notify.target / channels.discord.main_channel")
    if app.wx_warnings is not None and app.wx_warnings.send is not None:
        _bg(app, app.wx_warnings.run(stop), "weather-warnings")
    if app.transit is not None and app.transit.send is not None:
        _bg(app, app.transit.run(stop), "transit")
    if app.driving_live is not None:
        _bg(app, app.driving_live.run(stop), "driving-live")
    if app.location is not None:
        _bg(app, app.location.run(stop), "location")
    if app.messages is not None:
        _bg(app, app.messages.run(stop), "messages")
    conn_send = tagged(app.alert, "report", open="chat")
    if settings.instance.role == "user":  # Tailscale is the machine's: the note goes to the admin
        conn_send = system_sender(app.notify) if app.notify.route() is not None else None
    app.connectivity = _make_connectivity(settings, conn_send, app.location)
    if app.connectivity is not None:
        _bg(app, app.connectivity.run(stop), "connectivity")
    from ..connectivity.phone import phone_command

    app.router.commands["phone"] = phone_command(settings.dashboard.public_url)
    if app.routine_service is not None:
        _bg(app, app.routine_service.run(stop), "routines")
        log.info("routines on (#%s)", settings.routines.channel_name)


def _start_board(app: App) -> None:
    settings, ctx, stop, notify = app.settings, app.ctx, app.stop, app.notify
    board_chat = next(iter(sorted(settings.channels.discord.main_channels)), None)
    if app.credit_service is not None:
        # Poll the status-line file every minute and post flip notices (no model call) proactively.

        async def _credit_send(text: str) -> None:
            await notify.send(text)

        _bg(app, app.credit_service.run(stop, _credit_send), "credits")
    if settings.discord_board.enabled and "discord" in ctx.channels and board_chat is not None:
        from ..board.service import BoardService
        from ..board.store import KvStore
        from ..delegation.store import JobStore

        manager = app.manager
        board = BoardService(
            ctx.channels["discord"],  # type: ignore[arg-type]  # DiscordChannel has the board helpers
            str(board_chat),
            settings.discord_board,
            KvStore(settings.data_dir / "state.db"),
            app.usage_store,
            app.rate_limits,
            manager.store if manager is not None else JobStore(settings.data_dir / "state.db"),
            app.todo_store,
            settings.dashboard.plan_usage_file,
            settings.delegation.daily_budget_usd,
            notifier=app.notifier,
            credits=app.credit_service,
        )
        if settings.instance.role == "user":
            board.alert_send = system_sender(notify)
        _bg(app, board.run(stop), "board")
        log.info("discord board on (#%s)", settings.discord_board.channel_name)
    elif settings.discord_board.enabled:
        log.warning("discord_board enabled but needs Discord with channels.discord.main_channel")


async def _start_dashboard_server(app: App) -> None:
    if not app.settings.dashboard.enabled:
        return
    app.dash_server = await _start_dashboard(
        app.settings,
        app.ctx,
        app.usage_store,
        app.manager,
        app.registry,
        app.todo_store,
        app.store,
        app.agent,
        app.background,
        app.rate_limits,
        app.notifier,
        app.credit_service,
        app.portfolio,
        app.cal_client,
        app.location,
        app_parts=app.app_parts,
        media_on=app.media is not None,
        health=app.health,
        transit=app.transit,
        home=app.home,
        routines=app.routine_service,
        kitchen=app.kitchen,
        commute=app.commute,
        messages=app.messages,
        features=app.features,
    )
    app.dash_server.ctx.library = app.library
    app.dash_server.ctx.open_file = app.files_open


def _start_mail_doctor(app: App) -> None:
    settings, stop = app.settings, app.stop
    if settings.mail_listener.enabled:
        from ..board.store import KvStore
        from ..mail_listener import make_listener

        ml_channel, ml_chat = app.proactive or ("", "")
        app.mail_listener = make_listener(
            settings,
            KvStore(settings.data_dir / "state.db"),
            app.manager,
            ml_channel,
            ml_chat,
            notify=app.notify,
        )
        if app.mail_listener is not None:
            triage = next((a.service for a in app.features if a.feature.name == "mail_triage"), None)
            if triage is not None:  # new mail -> sorted for the Post tab right away
                app.mail_listener.on_new = triage.poke
            _bg(app, app.mail_listener.run(stop), "mail-listener")
            log.info(
                "mail listener on (%s, batch %s min)",
                settings.mail_listener.folder,
                settings.mail_listener.batch_minutes,
            )
    if settings.doctor.enabled:  # zero-token self-check: daily (failures/recoveries only) + /doctor
        from ..doctor import setup_doctor
        from ..doctor.commands import doctor_command

        doctor = setup_doctor(
            settings,
            app.ctx.channels,
            send=_text_sender(app.notify),
            registry=app.registry,
            calendar=app.cal_client,
            health=app.health,
            rate_limits=app.rate_limits,
            usage_store=app.usage_store,
            credits=app.credit_service,
            portfolio=app.portfolio,
            errors=app.error_store,
            connectivity=app.connectivity,
            session_store=app.store,
        )
        user = settings.instance.role == "user"
        if user:  # the machine's checks go to the admin; the user's /doctor shows their own connections
            doctor.send_system = system_sender(app.notify)
        app.router.commands["doctor"] = doctor_command(doctor, own_only=user)
        doctor_contributions(app, doctor)
        if app.mail_listener is not None:
            doctor.checks["Mail listener"] = app.mail_listener.doctor_check
        if app.dash_server is not None:
            app.dash_server.ctx.doctor = doctor
        _bg(app, doctor.run(stop), "doctor")
        log.info("self-check on (daily %s, /doctor)", settings.doctor.time)


def _finish_commands(app: App) -> None:
    from ..diagnostics.commands import errors_command

    router = app.router
    router.commands["errors"] = errors_command(app.error_store)
    if app.dash_server is not None:
        app.dash_server.ctx.errors = app.error_store
    wire_ops(app)
    if (discord_ch := app.ctx.channels.get("discord")) is not None and hasattr(
        discord_ch, "setup_slash_commands"
    ):
        suggestions = slash_suggestions(router, app.library)
        if app.home is not None:
            suggestions["light"] = app.home.names
        discord_ch.setup_slash_commands(router.visible_commands(), suggestions)


async def _shutdown(app: App) -> None:
    log.info("shutting down")
    if app.dash_server is not None:
        app.dash_server.ctx.stopping = True  # lets open live-update streams finish
        app.dash_server.should_exit = True
        dash_tasks = [t for t in app.background if t.get_name() == "dashboard"]
        if dash_tasks:
            await asyncio.wait(dash_tasks, timeout=5)
    if app.manager is not None:
        try:
            await app.manager.shutdown()  # short grace, then active jobs -> interrupted
        except Exception:
            log.exception("could not interrupt delegated jobs")
    await asyncio.gather(*(_stop(ch) for ch in app.ctx.channels.values()))
    await close_features(app)
    for t in app.tasks:
        t.cancel()
    app.store.close()
    for t in app.background:
        t.cancel()
    if app.routine_store is not None:
        app.routine_store.close()
    app.todo_store.close()
    if app.messages is not None:
        app.messages.close()
    app.portfolio_store.close()
    if app.location is not None:
        app.location.store.close()
    if app.app_parts is not None:
        app.app_parts[0].log.close()
        app.app_parts[1].close()
    if app.health is not None:
        app.health.store.close()
    app.usage_store.close()
    logging.getLogger().removeHandler(app.error_tracker)
    app.error_store.close()


async def _stop(ch: Channel) -> None:
    try:
        await ch.stop()
    except Exception:
        log.exception("error stopping %s", ch.name)
