"""Web wiring: dashboard server, OwnTracks endpoint, companion-app channel + /api/v1 (health sink,
widget/today feeds)."""

from __future__ import annotations

import asyncio
import logging
import os
from datetime import datetime
from pathlib import Path

from ..core.feature import overrides
from ..core.notice import use_app_settings

log = logging.getLogger("assistant")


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
    commute=None,
    messages=None,
    features=(),
):
    import uvicorn

    from ..dashboard.app import create_app, resolve_token
    from ..dashboard.context import DashboardContext
    from ..dashboard.health import install_log_buffer
    from ..delegation.store import JobStore
    from ..usage.claude_code import CachedScanner, make_classifier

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
        # the machine's Claude Code projects are the admin's business (R25): none on a user instance
        claude_scanner=(
            CachedScanner(Path.home() / ".claude" / "projects", classify, 60)
            if settings.instance.role != "user"
            else None
        ),
        discord_connected=discord_connected,
        notifier=notifier,
        credits=credit_service,
        portfolio=portfolio,
        calendar=calendar,
        health_archive=getattr(health, "archive", None),
    )
    app = create_app(dctx)
    if settings.instance.household:
        from ..instances.household import HouseholdOnly

        app.add_middleware(HouseholdOnly)
    if location is not None:
        _mount_owntracks(app, location, settings.location)
    if app_parts is not None:
        _mount_app_api(
            app,
            settings,
            app_parts,
            location,
            media_on,
            dctx,
            health,
            transit,
            home,
            routines,
            kitchen,
            commute,
            messages,
            features=features,
        )
    for a in features:
        if overrides(a.feature, "dashboard_routes"):
            try:
                a.feature.dashboard_routes(app)
            except Exception:
                log.exception("feature %s: dashboard_routes failed", a.feature.name)
    dctx.panels = [p for a in features for p in a.feature.dashboard_panels()]
    server = uvicorn.Server(server_config(app, dcfg.host, dcfg.port))
    server.ctx = dctx  # type: ignore[attr-defined]  # used on shutdown to end live streams
    background.append(asyncio.create_task(server.serve(), name="dashboard"))
    log.info("Dashboard: http://%s:%s (login link: desktop app)", dcfg.host, dcfg.port)
    return server


def server_config(app, host: str, port: int):
    """The web server without uvicorn's own log handlers (`log_config=None`). With them, its
    warnings and the traceback of a request that failed went straight to stderr: not masked, not in
    errors.log, unseen by the error tracker. Now they pass the root logger like everything else.
    The access log stays off: its lines are INFO, below the level set here."""
    import uvicorn

    return uvicorn.Config(app, host=host, port=port, log_level="warning", lifespan="off", log_config=None)


def _mount_owntracks(app, location, lc) -> None:
    """POST /owntracks (HTTP Basic from ..env, not the dashboard cookie); skipped without credentials."""
    user = os.environ.get("OWNTRACKS_USER", "").strip()
    password = os.environ.get("OWNTRACKS_PASSWORD", "").strip()
    if not user or not password:
        return
    from ..location.api import owntracks_router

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
    from ..app_api.devices import DeviceStore
    from ..app_api.pairing import owner_id
    from ..channels.app_ch import AppChannel
    from ..channels.app_log import AppLog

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
    from ..health.app import HealthIngest

    return HealthIngest(health.archive, health.store)


def _health_summary(settings, health):
    """Read-only summary for provider zepp (no upload sink): the archive filled by the Zepp fetches."""
    archive = getattr(health, "archive", None)
    if archive is None or settings.health.provider != "zepp":
        return None
    from ..health.query import summary

    return lambda: summary(archive)


def _widget_feed(settings, dctx, transit=None):
    """WidgetFeed for GET /api/v1/widgets: todos, next calendar event (+ leave-by), job-hunt line."""
    from .. import demo
    from ..app_api.widgets import WidgetFeed, pipeline_line

    return WidgetFeed(
        dctx.todo_store,
        now_fn=demo.now_fn(settings),
        calendar=dctx.calendar,
        transit=transit,
        job_hunt=pipeline_line(dctx.registry, settings.routines.exports_facts),
    )


def _today_feed(settings, dctx, transit=None, routines=None, features=()):
    """TodayFeed for GET /api/v1/today: events (+ leave-by), due todos, decisions, routines today; the week
    ahead (``Feature.week_items``) and today's weather."""
    from zoneinfo import ZoneInfo

    from ..app_api.today import TodayFeed
    from .features import _weather_fn

    tz = ZoneInfo(settings.routines.timezone) if settings.routines.timezone else None
    from .. import demo

    demo_now = demo.now_fn(settings)
    return TodayFeed(
        week_extras=[a.feature.week_items for a in features if overrides(a.feature, "week_items")],
        weather=None if demo_now else _weather_fn(settings, dctx.todo_store),
        now_fn=demo_now or (lambda: datetime.now(tz).astimezone(tz)),
        todos=dctx.todo_store,
        calendar=dctx.calendar,
        transit=transit,
        driving=getattr(transit, "driving", None),
        jobs=dctx.job_store,
        routines=routines,
        extras=[a.feature.today_items for a in features if overrides(a.feature, "today_items")],
    )


def _wall(settings, features):
    """The household's instance: `GET /todos` shows everybody's published to-dos (`todos/wall.py`)."""
    if not settings.instance.household:
        return None
    from ..todos.wall import WallReader

    found = next((a.service for a in features if a.feature.name == "wall_todos"), None)
    if found is None:  # could not be built: an empty wall, never this instance's own store
        found = WallReader("", settings.data_dir)
    return found.view


def _local_pairing(settings):
    """`kiosk.auto_pair_local`: the loopback-only self-pairing of a kiosk page, audited (no token in it)."""
    from ..app_api.kiosk_local import LocalKioskPairing

    audit = None
    try:
        from ..admin_console.audit import AuditLog
        from ..admin_console.service import audit_path

        audit_log = AuditLog(audit_path(settings))
        audit = lambda name: audit_log.record(  # noqa: E731
            "kiosk", "kiosk.auto_pair_local", name, {"role": "kiosk"}, "paired"
        )
    except Exception:  # noqa: BLE001 - no audit db is no reason to lose the kiosk
        log.exception("kiosk: audit log unavailable")
    return LocalKioskPairing(settings.dashboard.port, audit)


def _kiosk_glance(settings, dctx, transit=None):
    """Kiosk glance (time, home weather, next departures of the saved stop); unset sources stay None."""
    from ..kiosk.glance import MAX_DEPARTURES, KioskGlance
    from .features import _forecast_fn, _hourly_fn, _weather_fn

    async def departures():
        place = await transit.home_stop()
        if place is None or not place.id:
            return None
        return place.name, await transit.client.departures(place.id, MAX_DEPARTURES)

    def home():
        w = settings.routines.weather  # "Set home here" updates these live
        return (w.lat, w.lon) if w.lat is not None and w.lon is not None else None

    return KioskGlance(
        settings.routines.timezone or None,
        home=home,
        weather=_weather_fn(settings, dctx.todo_store),
        departures=departures if transit is not None else None,
        hourly=_hourly_fn(settings, dctx.todo_store),
        forecast=_forecast_fn(settings, dctx.todo_store),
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
    commute=None,
    messages=None,
    features=(),
):
    from .. import __version__ as ver
    from ..app_api.api import app_api_router

    channel, devices = app_parts
    conn = next((a.service for a in features if a.feature.name == "connections"), None)
    upd = settings.app.app_update
    dctx.web_sessions.is_active = devices.is_active
    dctx.web_sessions.persist_to(settings.data_dir / "app.db")
    app_settings = settings.data_dir / "app_settings.json"
    use_app_settings(app_settings)  # the app's language choice beats notifications.language
    from ..kiosk.display import KioskDisplay
    from ..kiosk.screens import ScreenHub
    from ..kiosk.web import kiosk_web_router

    app.include_router(kiosk_web_router())  # static shell: no data, no credentials
    app.include_router(
        app_api_router(
            channel,
            devices,
            version=ver,
            instance={
                "name": settings.instance.name,
                "color": settings.instance.color,
                "person": settings.instance.person,
            },
            role=settings.instance.role,
            admin_name=settings.instance.admin_name,
            location=location,
            inbox=settings.data_dir / "inbox" if media_on else None,
            max_upload=int(settings.app.max_upload_mb * 1024 * 1024),
            location_body=settings.location.max_body_kb * 1024,
            rate_per_minute=settings.app.rate_per_minute,
            settings_file=app_settings,
            driving_file=settings.data_dir / "driving.json",
            admin_ops=dctx,
            notice_defaults=(settings.notifications.quiet, list(settings.notifications.digests)),
            apk=_apk_source(settings.base_dir, upd.apk_path) if upd.enabled else None,
            release_data_dir=settings.data_dir,
            update_channel=upd.channel,
            features={
                "streaming": settings.agent.stream_replies,
                "inbox": True,  # the app's action inbox (`GET /api/v1/inbox`)
                # the app's admin-only Server tab (instances overview + restart)
                "instances": settings.instance.role != "user" and settings.instance.managed,
                **{a.feature.app_capability: True for a in features if a.feature.app_capability},
            },
            dashboard=dctx.web_sessions,
            health=_health_sink(settings, health),
            health_summary=_health_summary(settings, health),
            widgets=_widget_feed(settings, dctx, transit),
            today=_today_feed(settings, dctx, transit, routines, features),
            home=home,
            kitchen=kitchen,
            jobs=dctx.job_manager,
            commute=commute,
            glance=_kiosk_glance(settings, dctx, transit),
            display=KioskDisplay(settings.kiosk.display_control),
            guest_wifi=settings.kiosk.guest_wifi,
            screens=ScreenHub(channel),
            wall_todos=_wall(settings, features),
            kiosk_only=settings.instance.household,
            local_pairing=_local_pairing(settings) if settings.kiosk.auto_pair_local else None,
            messages=messages,
            todos=dctx.todo_store,
            briefing=getattr(routines, "briefing_hero", None) or getattr(routines, "briefing_today", None),
            brief_prefs=routines,
            inbox_sources=[a.feature.inbox_items for a in features if overrides(a.feature, "inbox_items")],
            inbox_rules=_inbox_rules(settings),
            inbox_answerers=[
                a.feature.inbox_answer for a in features if overrides(a.feature, "inbox_answer")
            ],
            extra_routes=[a.feature.api_routes for a in features if overrides(a.feature, "api_routes")],
            set_home=getattr(conn, "set_home", None),
            on_ingest=getattr(conn, "touch", None),
        )
    )
    if dctx.job_manager is not None:  # live sub-agent activity -> job.updated / job.finished on /events
        dctx.job_manager.live.listeners.append(channel.broadcast)
    log.info("Companion app API on /api/v1 (pair: /app pair or uv run app-pair)")


def _inbox_rules(settings: object) -> object:
    """`app.inbox` as the inbox filters (only asks, information expires)."""
    from ..app_api.inbox_rules import InboxRules

    return InboxRules.from_config(settings.app.inbox)  # type: ignore[attr-defined]


def _apk_source(base_dir: Path, apk_path: Path | None) -> object:
    """The app to offer: an ``apk_path`` of one's own, else what is published for this machine, else the
    Gradle build. The old default path written out in a config counts as unset."""
    from ..app_api.update import DEFAULT_APK, ApkSource, PublishedApk, published_dir

    if apk_path is not None and apk_path != DEFAULT_APK:
        return ApkSource(_apk_path(base_dir, apk_path))
    return PublishedApk(published_dir(), _apk_path(base_dir, DEFAULT_APK))


def _apk_path(base_dir: Path, apk_path: Path) -> Path:
    """Relative APK paths: the instance base dir, else the code checkout (where Gradle builds)."""
    p = apk_path.expanduser()
    if p.is_absolute():
        return p
    here = base_dir / p
    repo = Path(__file__).resolve().parents[3] / p
    return here if here.exists() or not repo.exists() else repo
