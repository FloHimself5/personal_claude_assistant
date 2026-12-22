"""Phase 1: channels, proactive routing (notify), error tracking, stores and core services."""

from __future__ import annotations

import logging

from ..core.interfaces import AppContext
from ..core.sessions import SessionStore
from ..todos.store import TodoStore
from ..usage.events import UsageStore
from ..usage.plan import RateLimitStore
from .features import _make_health, _make_library
from .ops import _make_apply_guard, _make_error_tracking, _make_notify, app_paired
from .state import App
from .web import _make_app_channel

log = logging.getLogger("assistant")


def build_core(settings) -> App | None:
    """Channels + notify + stores; None (after logging why) when the assistant can't start."""
    ctx = AppContext(settings=settings)
    allowed: dict[str, set[str]] = {}

    dc = settings.channels.discord
    app_on = settings.app.enabled and settings.dashboard.enabled
    if dc.enabled and not settings.discord_token and app_on:  # Discord is on by default: maybe never wanted
        log.error(
            "DISCORD_TOKEN is missing: starting without Discord, the app only (put the token in .env, or set "
            "channels.discord.enabled: false)."
        )
    elif dc.enabled:
        if not settings.discord_token:
            log.error("DISCORD_TOKEN is missing (put it in .env).")
            return None
        from ..channels.discord_ch import DiscordChannel

        ctx.channels["discord"] = DiscordChannel(settings.discord_token, dc)
        allowed["discord"] = {str(u) for u in dc.allowed_users}
    app = App(settings, ctx, allowed)
    app.app_parts = _make_app_channel(settings, ctx, allowed)

    if not ctx.channels:
        log.error("No channel enabled in config.yaml.")
        return None
    notify = app.notify = _make_notify(settings, ctx, app.app_parts)
    proactive = app.proactive = notify.route()  # (channel, chat) for proactive posts; jobs/routines keep it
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

    app.own_chat, app.own_key = own_chat, own_key
    app.error_store, app.error_tracker = _make_error_tracking(settings, notify)
    app.apply_guard = _make_apply_guard(settings)

    db = settings.data_dir / "state.db"
    from ..core.actions import open_registry

    app.actions = open_registry(settings.data_dir)  # durable buttons (survive restarts)
    app.store = SessionStore(db)
    app.todo_store = TodoStore(db)
    app.usage_store = UsageStore(db)
    from ..core.limits import DailyBudget, RunSlots

    app.run_slots = RunSlots.for_instance()  # None outside instance mode: no cross-process cap
    app.budget = DailyBudget.create(app.usage_store, settings.agent.daily_budget_usd)
    app.rate_limits = RateLimitStore(db)
    from ..portfolio.quotes import QuoteService
    from ..portfolio.service import PortfolioService
    from ..portfolio.store import PortfolioStore

    app.portfolio_store = PortfolioStore(db)
    app.portfolio = PortfolioService(app.portfolio_store, QuoteService(), settings.routines.stocks)
    app.health = _make_health(settings)
    from ..usage.credits import CreditStore

    app.credit_store = CreditStore(db) if settings.credits.enabled else None
    if settings.dashboard.enabled:
        from ..notify import Notifier, PushStore
        from ..notify.vapid import load_or_create

        vapid, vapid_public = load_or_create(settings.data_dir / "vapid.json")
        app.notifier = Notifier(
            PushStore(db),
            vapid,
            vapid_public,
            settings.notifications.vapid_subject,
            settings.notifications.push_kinds,
        )
        app.notifier.skip_when = app_paired(app.app_parts)  # web push only without a paired app device
    app.library = _make_library(settings)
    return app
