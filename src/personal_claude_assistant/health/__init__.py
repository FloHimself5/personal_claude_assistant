"""Health data (Zepp/Amazfit) for routines and the health_summary tool."""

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


def make_health(settings: Any, tz: Any = None) -> Any:
    """HealthService when health.enabled and credentials exist; else None (one warning)."""
    hc = settings.health
    if not hc.enabled:
        return None
    client = make_zepp_client(settings, tz)
    if client is None:
        log.warning("health enabled but ZEPP_EMAIL / ZEPP_PASSWORD missing in .env: health off")
        return None
    from .store import HealthService, HealthStore

    store = HealthStore(settings.data_dir / "state.db")
    return HealthService(store, client, tz=tz, refresh_minutes=hc.refresh_minutes)
