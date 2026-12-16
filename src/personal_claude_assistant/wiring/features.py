"""Feature builders: health, library, dynamic agents, media, location, connectivity, day context."""

from __future__ import annotations

import logging
import os
import shutil
from datetime import datetime

log = logging.getLogger("assistant")


def _make_health(settings):
    """HealthService when health.enabled and its provider can work (see health.make_health), else None."""
    if not settings.health.enabled:
        return None
    from ..health import make_health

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
    from ..library.store import LibraryStore

    store = LibraryStore(settings.data_dir / "state.db", settings.library.dir)
    if settings.library.vault:
        from ..library.vault import VaultStore

        store.vault = VaultStore(settings.data_dir / "vault", max_bytes=settings.library.vault_max_mb << 20)
    if purged := store.purge_trash(settings.library.trash_days):
        log.info("purged %d trashed library file(s)", purged)
    if settings.library.finder_link:
        from ..library.finder import ensure_finder_link

        ensure_finder_link(settings.library.finder_link, settings.library.dir)
    return store


def _make_dynamic_agents(settings, registry, library=None):
    """Agents Jarvis creates on request (create_agent), merged into `registry`."""
    d = settings.delegation
    if not d.models:
        return None
    from ..delegation.dynamic import DynamicAgents, Limits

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
    from ..media.inbox import purge_inbox
    from ..media.processor import MediaProcessor
    from ..media.transcribe import make_transcriber, pick_backend

    inbox = settings.data_dir / "inbox"
    removed = purge_inbox(inbox, m.retention_days)
    if removed:
        log.info("purged %d old inbox file(s)", removed)
    if pick_backend(m.stt_backend) == "mlx" and shutil.which("ffmpeg") is None:
        log.warning("ffmpeg not found: voice memos can't be transcribed (brew install ffmpeg)")
    return MediaProcessor(inbox, make_transcriber(m), m.max_mb)


def _make_location(settings, alert):
    """LocationService (OwnTracks) when location.enabled, else None; zone notes are alerts (`alert`)."""
    lc = settings.location
    if not lc.enabled:
        return None
    from zoneinfo import ZoneInfo

    from ..board.store import KvStore
    from ..location.geocode import ReverseGeocoder
    from ..location.service import LocationService
    from ..location.store import LocationStore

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

    from ..board.store import KvStore
    from ..connectivity.service import ConnectivityService
    from ..connectivity.tailscale import Tailscale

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

    kv = KvStore(settings.data_dir / "state.db")
    from ..connectivity.tailscale import find_cli

    cli = find_cli(cc.tailscale_cli)  # Linux: on PATH or ~/.local/bin
    ts = Tailscale(
        cli,
        settings.dashboard.port,
        manage_serve=cc.manage_serve,
        https_port=cc.serve_https_port,
        start_wait_seconds=cc.start_wait_seconds,
        probe=probe,
        public_url=settings.dashboard.public_url or "",
        kv=kv,
    )
    if not ts.supported:
        log.info("tailscale check skipped (unsupported OS or %s missing)", cli)
    log.info("connectivity watchdog on (every %s min)", cc.check_minutes)
    return ConnectivityService(
        cc,
        ts if ts.supported else None,
        kv,
        send if alert is not None else None,
        location,
        tz,
    )


def _location_servers(location) -> dict:
    if location is None:
        return {}
    from ..location.tools import create_location_server

    return {"location": create_location_server(location)}


def _weather_fn(settings, todo_store, kv=None):
    """`async () -> {city, min, max, rain_pct, sky} | None` (the briefing's weather collector), None when no
    place is configured. `kv` caches the geocoded city (default: state.db)."""
    rt = settings.routines
    if not (rt.weather.city or (rt.weather.lat is not None and rt.weather.lon is not None)):
        return None
    from ..board.store import KvStore
    from ..routines.collectors import CollectCtx

    kv = kv if kv is not None else KvStore(settings.data_dir / "state.db")
    from ..routines.collectors import weather as collect_weather

    async def weather():
        ctx = CollectCtx(datetime.now(), todo_store, None, None, None, None, settings.agent.web, rt, kv)
        return await collect_weather(ctx, "context")

    return weather


def _forecast_fn(settings, todo_store, kv=None):
    """`async () -> [{date, min, max, rain_pct, sky, hourly}] | None`: the next 7 days (kiosk glance)."""
    rt = settings.routines
    if not (rt.weather.city or (rt.weather.lat is not None and rt.weather.lon is not None)):
        return None
    from ..board.store import KvStore
    from ..routines.collectors import CollectCtx, week_forecast

    kv = kv if kv is not None else KvStore(settings.data_dir / "state.db")

    async def forecast():
        ctx = CollectCtx(datetime.now(), todo_store, None, None, None, None, settings.agent.web, rt, kv)
        return await week_forecast(ctx)

    return forecast


def _hourly_fn(settings, todo_store, kv=None):
    """`async () -> [{h, temp, rain, wind}] | None`: today's hourly forecast (briefing collector)."""
    rt = settings.routines
    if not (rt.weather.city or (rt.weather.lat is not None and rt.weather.lon is not None)):
        return None
    from ..board.store import KvStore
    from ..routines.collectors import CollectCtx
    from ..routines.collectors import hourly as collect_hourly

    kv = kv if kv is not None else KvStore(settings.data_dir / "state.db")

    async def hourly():
        ctx = CollectCtx(datetime.now(), todo_store, None, None, None, None, settings.agent.web, rt, kv)
        return await collect_hourly(ctx, "context")

    return hourly


def _make_context(settings, health, calendar, todo_store, dc, location=None):
    """ContextService (day-context line and/or glance block for Jarvis), None when both are off."""
    if not settings.context.enabled and not settings.agent.glance:
        return None
    from zoneinfo import ZoneInfo

    from ..board.store import KvStore
    from ..context.service import ContextService

    rt = settings.routines
    kv = KvStore(settings.data_dir / "state.db")
    weather = _weather_fn(settings, todo_store, kv)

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
