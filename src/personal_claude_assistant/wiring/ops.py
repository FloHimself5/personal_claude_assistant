"""Operational wiring: error tracking, proactive notify/senders, job watchdog, debugger + apply guard,
resume of interrupted jobs, slash-command suggestions."""

from __future__ import annotations

import logging
from collections.abc import Callable

from ..core.notice import importance_of, ladder
from ..core.router import Router

log = logging.getLogger("assistant")


def _make_error_tracking(settings, notify):
    """ErrorStore (state.db) + ERROR+ handler that posts new error kinds proactively (`notify`)."""
    from datetime import timedelta

    from ..diagnostics.logsetup import apply_redaction
    from ..diagnostics.tracker import ErrorStore, ErrorTracker

    lc = settings.logging
    store = ErrorStore(settings.data_dir / "state.db")
    send = None
    if lc.notify_errors and notify.route() is not None:
        from ..diagnostics.audience import user_text

        admin = settings.instance.admin_name

        async def send(text: str) -> None:
            kind, tier = ladder("error", actionable=True)
            await notify.send(
                text,
                importance="alert",
                kind=kind,
                tier=tier,
                open="chat",
                audience="system",  # a user instance: to the admin, the user sees a plain line at most
                user_text=user_text(text, admin),
            )

    tracker = ErrorTracker(store, send, lc.notify_per_hour, timedelta(hours=lc.requiet_hours))
    tracker.start()
    logging.getLogger().addHandler(tracker)
    apply_redaction()
    return store, tracker


def _make_notify(settings, ctx, app_parts):
    """Notify (core/notify.py): proactive posts to `notify.target` — the Discord main channel and/or the
    app chat (the app only while a device is paired; else Discord)."""
    from ..core.notify import Notify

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
    notify.awaits_pairing = app_parts is not None
    notify.role = settings.instance.role
    notify.gate = _make_gate(settings)
    notify.counter = _make_counter(settings)
    notify.install()  # jobs/routines may keep "notify" as their channel (also across restarts)
    if settings.notify.target != "discord" and app_parts is None:
        log.warning("notify.target=%s needs app.enabled; using Discord", settings.notify.target)
    return notify


def _make_counter(settings):
    """Sent/held notification counts per day (admin console Insights); None when the file can't be made."""
    from ..core.notice_count import NoticeCounter

    try:
        return NoticeCounter(settings.data_dir / "notices.db")
    except Exception as e:  # noqa: BLE001 - counting is optional
        log.warning("notify: no notification counter (%s)", e)
        return None


def _make_gate(settings):
    """Quiet hours + digests (core/noticegate.py) from `notifications`; the app's choice beats the config."""
    from zoneinfo import ZoneInfo

    from ..core.driving import DrivingState
    from ..core.noticegate import NoticeGate

    nc = settings.notifications
    tz = ZoneInfo(settings.routines.timezone) if settings.routines.timezone else None
    return NoticeGate(
        settings.data_dir / "notices.db",
        nc.quiet,
        nc.digests,
        tz,
        nc.language,
        overrides=settings.data_dir / "app_settings.json",
        driving=DrivingState(settings.data_dir / "driving.json"),
    )


def app_paired(app_parts) -> Callable[[], bool]:
    """Whether an app device is paired (web push is only for installs without one)."""

    def paired() -> bool:
        if app_parts is None:
            return False
        try:
            return bool(app_parts[1].list())
        except Exception:
            return False

    return paired


def _make_watchdog(settings, manager, bridge, notify):
    """Delegated-job watchdog: reminders/re-posts for unanswered prompts, cancels stuck/stalled jobs."""
    from ..delegation.watchdog import Watchdog, WatchdogConfig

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
    from ..core.interfaces import send_with_actions

    rc = settings.reminders
    if rc.chat_id is None:
        if notify.route() is None:
            return None

        async def send(text: str, actions=None, *, notice=None, **_) -> None:
            await notify.send(
                text,
                actions,
                importance="alert" if notice is None else None,
                notice=notice,
                must_deliver=True,
            )

        return send
    channel = ctx.channels.get(rc.channel)
    if channel is None:
        return None

    async def send_fixed(text: str, actions=None, *, notice=None, card=None, **_) -> None:
        if notice is not None and notice.live and rc.channel != "app":
            return  # live leave-by updates are for the app only
        if hasattr(channel, "wait_ready"):
            await channel.wait_ready()
        await send_with_actions(
            channel,
            str(rc.chat_id),
            text,
            actions,
            card=card if rc.channel == "app" else None,
            importance="alert" if notice is None else importance_of(notice),
            notice=notice,
        )

    return send_fixed


def _make_apply_guard(settings):
    """ApplyGuard for applied debugger fixes (None when the debugger is off)."""
    if not settings.debugger.enabled:
        return None
    from ..bootguard import FLAG_NAME
    from ..debugger.service import ApplyGuard, launchd_restart

    cfg = settings.debugger
    label = cfg.service_label

    async def restart() -> None:
        await launchd_restart(label)

    repo = cfg.repo or settings.base_dir
    return ApplyGuard(repo, restart, cfg.max_boots, cfg.ready_timeout_s, settings.data_dir / FLAG_NAME)


def _make_debugger(settings, manager, bridge, guard):
    """DebuggerService when the debugger agent is registered (else a warning and None)."""
    cfg = settings.debugger
    if cfg.agent not in manager.registry:
        log.warning("debugger enabled but agents.yaml has no '%s' entry", cfg.agent)
        return None
    from functools import partial

    from ..debugger.service import DebuggerService
    from ..diagnostics.bundle import write_bundle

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
        await notify.send(
            text,
            actions,
            importance="alert",
            kind="time_critical",
            tier="act_now",
            open="chat",
            audience="system",
        )

    async def investigate(error_id: int) -> None:
        await debugger.investigate_error(channel, chat_id, error_id)

    tracker.send_actions = send_actions
    tracker.investigate = investigate


async def _check_applied_fix(guard, channels) -> None:
    """After a restart for an applied fix: confirm once the chat is connected, else roll back."""
    from ..core.interfaces import OutgoingMessage

    async def ready() -> None:
        for ch in list(channels.values()):  # a refused one is taken out meanwhile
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
    for ch in list(channels.values()):  # a refused one is taken out meanwhile
        wait_ready = getattr(ch, "wait_ready", None)
        if wait_ready is not None:
            await wait_ready()
    try:
        resumed = await manager.resume_interrupted()
        if resumed:
            log.info("resumed %d interrupted job(s): %s", len(resumed), ", ".join(resumed))
    except Exception:
        log.exception("could not resume interrupted jobs")
