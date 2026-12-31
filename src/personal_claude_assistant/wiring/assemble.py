"""Phase 3: feature services, the MasterAgent, routines and the Router with its direct commands."""

from __future__ import annotations

import logging

from ..core.agent import MasterAgent
from ..core.models import outdated_models, resolve_model
from ..core.router import Router
from ..core.tool_watch import ToolWatch
from .features import _location_servers, _make_context, _make_media
from .features_loop import (
    build_features,
    chain_context,
    chain_turn_servers,
    collector_extras,
    feature_servers,
    router_contributions,
    started_features,
)
from .services import (
    _briefing_servers,
    _commute_servers,
    _driving_turn_servers,
    _extra_servers,
    _home_servers,
    _kitchen_servers,
    _make_driving,
    _make_driving_live,
    _make_football,
    _make_kitchen,
    _make_messages,
    _make_routines,
    _make_smarthome,
    _make_warnings_transit,
    _messages_servers,
    _warnings_transit_servers,
)
from .state import App

log = logging.getLogger("assistant")


def build_agent(app: App) -> None:
    _features(app)
    _agent(app)
    _routines(app)
    _router(app)
    from .. import demo

    demo.install(app)  # no-op unless JARVIS_DEMO=1 and instance demo
    ag = app.settings.agent
    log.info("workspace: %s | model: %s", ag.workspace, resolve_model(ag.model, ag.models) or "default")
    for line in outdated_models(app.settings, app.registry):
        log.warning("older model in the config: %s", line)


def _features(app: App) -> None:
    settings, fragments, location = app.settings, app.fragments, app.location
    app.provider = _make_context(
        settings, app.health, app.cal_client, app.todo_store, settings.channels.discord, location
    )
    app.context = app.provider if settings.context.enabled else None  # remark-style context features
    if app.context is not None:
        from ..core.prompt import CONTEXT_PROMPT

        fragments.append(CONTEXT_PROMPT)
    if app.provider is not None and settings.agent.glance:
        from ..core.prompt import GLANCE_PROMPT

        fragments.append(GLANCE_PROMPT)
    app.media = _make_media(settings)
    if app.media is not None:
        from ..core.prompt import MEDIA_PROMPT

        fragments.append(MEDIA_PROMPT)
    app.football = _make_football(settings)
    app.home = _make_smarthome(settings)
    if app.home is not None:
        from ..smarthome.tools import HOME_PROMPT

        fragments.append(HOME_PROMPT)
    app.kitchen = _make_kitchen(settings)
    if app.kitchen is not None:
        from ..kitchen.tools import kitchen_prompt

        fragments.append(kitchen_prompt(settings.kitchen.storage_only))
    if app.routine_store is not None:
        from ..routines.brief_tools import BRIEFING_PROMPT

        fragments.append(BRIEFING_PROMPT)
    app.messages = _make_messages(settings, app.notify, todos=app.todo_store)
    if app.messages is not None:
        from ..messages.tools import messages_prompt

        fragments.append(messages_prompt(app.messages))
    app.wx_warnings, app.transit = _make_warnings_transit(
        settings, app.alert, app.cal_client, app.todo_store, location
    )
    app.driving = _make_driving(settings, location)
    if app.transit is not None:
        app.transit.driving = app.driving  # car line in the transit briefing / leave-by reminder
    app.driving_live = _make_driving_live(settings, app.driving, app.transit, app.cal_client, app.alert)
    if settings.commute.enabled:
        from ..commute.service import CommuteService

        app.commute = CommuteService(settings.commute, app.driving, app.transit, settings.routines.timezone)
        from ..commute.tools import COMMUTE_PROMPT

        fragments.append(COMMUTE_PROMPT)
    build_features(app)


def _agent(app: App) -> None:
    settings = app.settings
    memory_tools = None
    if app.context is not None:
        from ..context.tools import create_context_tool

        memory_tools = [create_context_tool(app.context)]
    app.turn_servers = _driving_turn_servers(app.driving, app.turn_servers, app.ctx.channels, app.own_key)
    app.turn_servers = chain_turn_servers(app, app.turn_servers)
    from .. import demo

    app.agent = demo.agent_class(settings, MasterAgent)(
        settings.agent,
        app.store,
        app.fragments,
        app.turn_servers,
        app.todo_store,
        app.usage_store,
        app.rate_limits,
        app.routine_store,
        app.credit_store,
        extra_servers=feature_servers(
            app,
            {
                **_extra_servers(app.portfolio, app.health, app.football),
                **_warnings_transit_servers(app.wx_warnings, app.transit),
                **_commute_servers(app.commute),
                **_location_servers(app.location),
                **_home_servers(app.home),
                **_kitchen_servers(app.kitchen),
                **_messages_servers(app.messages),
                **_briefing_servers(settings, app.routine_store),
            },
        ),
        context_provider=chain_context(app, app.provider),
        memory_tools=memory_tools,
        run_slots=app.run_slots,
        budget=app.budget,
        tool_watch=ToolWatch(settings.data_dir / "state.db"),
    )
    app.agent.kiosk_only = settings.instance.household
    if app.transit is not None:
        from ..transit.tools import create_kiosk_transit_server

        app.agent.kiosk_servers["transit"] = create_kiosk_transit_server(app.transit)
    from ..core.driving import DrivingState

    app.agent.driving = DrivingState(settings.data_dir / "driving.json")
    started_features(app)
    if app.bridge is not None and settings.delegation.auto_answer:
        from ..delegation.autoanswer import AutoAnswerer

        app.bridge.auto_answer = AutoAnswerer(app.agent.oneshot, app.registry)
    if app.kitchen is not None:
        from ..kitchen.recipe_import import RecipeImporter, model_extractor

        lib = app.library
        app.kitchen.importer = RecipeImporter(
            app.kitchen.store,
            model_extractor(app.agent),
            lib.root if lib is not None else None,
            settings.data_dir / "inbox",
            lib.resolve if lib is not None else None,
        )


def _routines(app: App) -> None:
    if app.routine_store is None:
        return
    svc = app.routine_service = _make_routines(
        app.settings,
        app.ctx,
        app.routine_store,
        app.agent,
        app.manager,
        app.todo_store,
        app.usage_store,
        app.rate_limits,
        app.proactive,
        app.portfolio,
        app.cal_client,
        app.health,
        app.context,
    )
    if svc is not None:  # briefing lines (routines/collectors.py "warnings"/"transit")
        svc.budget = app.budget  # daily soft cap: skip model runs once reached
        svc.language = app.settings.notifications.language
        if (gate := getattr(app.notify, "gate", None)) is not None:
            svc.quiet_now = gate.quiet_now
        svc.base_ctx.extra.update(warnings=app.wx_warnings, transit=app.transit, commute=app.commute)
        if app.messages is not None:  # unread messages from other instances (collector "messages")
            m = app.messages
            svc.base_ctx.extra["messages"] = lambda: [
                f"{m.person(x.from_instance)}: {x.text}" for x in m.store.unread(m.me)
            ]
        if app.kitchen is not None:
            svc.base_ctx.extra["kitchen"] = app.kitchen  # best-before line (collectors "kitchen")
        collector_extras(app, svc)
        bridge = getattr(app, "bridge", None)
        if bridge is not None and getattr(bridge, "report_base_url", ""):
            from ..delegation.reports import report_url

            svc.report_url = lambda jid: report_url(bridge.report_base_url, jid) or None
        _job_watch(app, svc)


def _job_watch(app: App, svc) -> None:
    """Quiet-hours hold for scheduled task results + the job-search instant ping (needs delegation)."""
    bridge = getattr(app, "bridge", None)
    if bridge is None:
        return
    from ..core.quiet import QuietHours
    from ..delegation.hold import ResultHold

    settings = app.settings
    q = settings.notify.quiet_hours
    bridge.now_fn = svc._now
    if q is not None:
        bridge.quiet = QuietHours(q.start, q.end)
        bridge.hold = ResultHold(settings.data_dir / "held_results.json")
    jw = settings.routines.jobs
    if jw.agent and jw.ping:
        from ..routines.jobwatch import JobPing

        bridge.finish_hooks.append(
            JobPing(jw, svc.base_ctx.kv, bridge._push, bridge.quiet, svc._now, bridge.released)
        )


def _router(app: App) -> None:
    settings, ctx = app.settings, app.ctx
    router = app.router = Router(
        app.agent,
        ctx.channels,
        app.allowed,
        app.bridge,
        app.todo_store,
        app.routine_service,
        app.credit_service,
        app.portfolio,
        app.cal_client,
        app.context,
        app.media,
        app.football,
        stream_replies=settings.agent.stream_replies,
    )
    if app.debugger is not None and getattr(app, "debugger_hints", None) is not None:
        from ..core.interfaces import admin_only
        from ..debugger.hints import debugger_command

        lang = settings.notifications.language
        router.commands["debugger"] = admin_only(debugger_command(app.debugger, app.debugger_hints, lang))
    if app.library is not None and app.file_roots is not None:
        from ..library.commands import files_command
        from ..tools.files import send_ref

        roots_ = app.file_roots
        open_buttons_ = settings.files.open_buttons

        async def files_send(channel, chat_id: str, ref: str) -> None:
            await send_ref(roots_, channel, chat_id, ref, open_buttons_)

        dash_url = settings.dashboard.public_url if settings.dashboard.enabled else ""
        router.commands["files"] = files_command(
            app.library, ctx.channels, files_send, app.files_open, dash_url
        )
    if app.location is not None:
        router.commands["location"] = app.location.command
    if app.home is not None:
        from ..smarthome.commands import light_command

        router.commands["light"] = router.commands["licht"] = light_command(app.home, ctx.channels)
    if app.kitchen is not None:
        from ..kitchen.commands import cook_command, recipes_command, shop_command_app, stock_command

        router.commands["shop"] = shop_command_app(app.kitchen, ctx.channels)
        router.commands["stock"] = stock_command(app.kitchen)
        router.commands["cook"] = cook_command(app.kitchen)
        router.commands["recipes"] = recipes_command(app.kitchen, ctx.channels)
    if app.messages is not None:
        from ..messages.commands import tell_command, todo_for_command

        router.commands["tell"] = tell_command(app.messages)
        router.commands["todo-for"] = todo_for_command(app.messages)
        router.incoming_hooks.append(app.messages.seen)  # the recipient's next message = read
    if app.app_parts is not None:
        from ..app_api.pairing import app_command

        router.commands["app"] = app_command(
            app.app_parts[1],
            app.app_parts[0].user_id,
            settings.dashboard.public_url,
            ctx.channels,
            settings.data_dir / "tmp",
            update_label=_update_label(settings),
            release=_release_fn(settings),
        )
    router_contributions(app, router)
    if app.bridge is not None:
        app.bridge.relay = router.system_turn
    from .roles import wire_roles

    wire_roles(app)


def _update_label(settings):
    from ..app_api.release import LABELS, effective_channel

    def label() -> str:
        return LABELS[effective_channel(settings.app.app_update.channel)]

    return label


def _release_fn(settings):
    """``/app release <name>`` (admin-only): release the newest app build to an instance (audited)."""
    from ..instances.appupdate import release_to

    def release(name: str) -> str:
        return release_to(name, actor="chat")

    return release if settings.instance.managed else None
