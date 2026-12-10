"""Health data (Zepp/Amazfit and/or the companion app's Health Connect sync) for routines and the
health_summary tool."""

from __future__ import annotations

import logging
import os
from typing import Any

log = logging.getLogger(__name__)

TOKEN_FILE = "zepp_token.json"


def make_zepp_client(settings: Any, tz: Any = None) -> Any:
    """ZeppClient from ZEPP_EMAIL / ZEPP_PASSWORD (.env), or None when they are missing."""
    email, password = os.environ.get("ZEPP_EMAIL", ""), os.environ.get("ZEPP_PASSWORD", "")
    if not email or not password:
        return None
    from .zepp import ZeppClient

    return ZeppClient(email, password, settings.data_dir / TOKEN_FILE, host=settings.health.api_host, tz=tz)


ARCHIVE_FILE = "health/health.db"


def make_archive(settings: Any) -> Any:
    from .archive import HealthArchive

    return HealthArchive(settings.data_dir / ARCHIVE_FILE)


def make_health(settings: Any, tz: Any = None) -> Any:
    """HealthService when health.enabled and the provider can work; else None (one warning).
    zepp needs ZEPP_* credentials; app needs nothing; auto uses Zepp when credentials exist.
    Everything fetched or pushed also lands in the long-term archive (``svc.archive``)."""
    hc = settings.health
    if not hc.enabled:
        return None
    client = None if hc.provider == "app" else make_zepp_client(settings, tz)
    if client is None and hc.provider == "zepp":
        log.warning("health enabled but ZEPP_EMAIL / ZEPP_PASSWORD missing in .env: health off")
        return None
    from .archive import ArchivingProvider
    from .store import HealthService, HealthStore

    archive = make_archive(settings)
    zepp = ArchivingProvider(client, archive) if client is not None else None
    store = HealthStore(settings.data_dir / "state.db")
    provider: Any = zepp
    if hc.provider == "app":
        from .app import AppHealthProvider

        provider = AppHealthProvider(archive)
    elif hc.provider == "auto":
        from .app import AutoProvider

        provider = AutoProvider(archive, zepp, fresh_hours=hc.app_fresh_hours)
    return HealthService(
        store,
        provider,
        tz=tz,
        refresh_minutes=hc.refresh_minutes,
        archive=archive,
        intraday_days=hc.retention.intraday_days,
        stages_days=hc.retention.stages_days,
    )


def zepp_of(health: Any) -> Any:
    """The ZeppClient behind a HealthService (possibly wrapped), or None."""
    p = getattr(health, "provider", None)
    for _ in range(3):
        if p is None or hasattr(p, "summaries"):
            break
        p = getattr(p, "zepp", None)
    return p if hasattr(p, "summaries") else None
