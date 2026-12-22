"""Zero-token self-check of all integrations ("doctor"): daily run + `/doctor`."""

from __future__ import annotations

import logging
import os
from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime, timedelta
from functools import partial
from typing import Any

from ..core.models import newer_default, outdated_models
from .checks import (
    Check,
    CheckFn,
    check_calendar,
    check_claude,
    check_credits,
    check_discord,
    check_disk,
    check_mcp,
    check_models,
    check_quotes,
    check_weather,
    check_zepp,
    check_zepp_unused,
    latest_event,
)
from .service import DoctorService

__all__ = ["Check", "DoctorService", "build_checks", "setup_doctor"]

log = logging.getLogger(__name__)


def build_checks(
    settings: Any,
    channels: dict[str, Any],
    *,
    registry: dict[str, Any] | None = None,
    calendar: Any = None,
    health: Any = None,
    rate_limits: Any = None,
    usage_store: Any = None,
    credits: Any = None,
    portfolio: Any = None,
    kv: Any = None,
    errors: Any = None,
    connectivity: Any = None,
    session_store: Any = None,
) -> dict[str, CheckFn]:
    """One check per configured integration (unconfigured ones are left out)."""
    checks: dict[str, CheckFn] = {}
    if calendar is not None:
        checks["Google Calendar"] = partial(
            check_calendar,
            getattr(calendar.tokens, "available", lambda: True),
            lambda: calendar._req("GET", "/users/me/calendarList", params={"maxResults": 1}),
        )
    from ..health import zepp_of

    client = zepp_of(health) if health is not None else None
    if client is not None:
        token_path = getattr(client, "token_path", None)

        async def zepp_today() -> list[Any]:
            today = health.today() if hasattr(health, "today") else date.today()
            return await client.summaries(today, today)

        checks["Zepp"] = lambda: check_zepp(bool(token_path and token_path.exists()), zepp_today)
    if settings.health.enabled and settings.health.provider == "app" and os.environ.get("ZEPP_PASSWORD"):
        checks["Zepp credentials"] = check_zepp_unused
    checks.update(_mcp_checks(registry or {}))
    checks["Claude"] = partial(check_claude, lambda: latest_event(rate_limits, usage_store))
    checks["Models"] = partial(
        check_models, lambda: _outdated(settings, registry, session_store), lambda: _recent_runs(usage_store)
    )
    if credits is not None:
        checks["Credits"] = partial(check_credits, credits.aestimate, settings.doctor.credits_warn_below)
    rt = settings.routines
    symbol = _quote_symbol(rt, portfolio)
    if portfolio is not None and symbol:
        checks["Quotes (Yahoo)"] = partial(check_quotes, portfolio.quotes._fetch, symbol)
    if rt.weather.city or (rt.weather.lat is not None and rt.weather.lon is not None):
        checks["Weather"] = partial(check_weather, _weather_fetch(settings, kv))
    dc = settings.channels.discord
    if "discord" in channels:
        names = []
        if settings.discord_board.enabled:
            names.append(settings.discord_board.channel_name)
        if rt.enabled:
            names.append(rt.channel_name)
        checks["Discord"] = partial(
            check_discord, channels["discord"], [str(c) for c in sorted(dc.main_channels)], names
        )
    if errors is not None:  # diagnostics.tracker.ErrorStore
        from ..diagnostics.commands import check_errors

        checks["Errors"] = partial(check_errors, errors, settings.doctor.errors_fail_above)
    if connectivity is not None:  # connectivity.service.ConnectivityService
        from ..connectivity.checks import check_location_fresh, check_tailscale

        if connectivity.tailscale is not None:
            checks["Tailscale"] = partial(check_tailscale, connectivity)
        checks["Location fresh"] = partial(check_location_fresh, connectivity)
    logs = [p.expanduser() for p in settings.doctor.log_files]
    logs += sorted((settings.data_dir / "logs").glob("*.log"))
    logs += sorted(settings.logging.dir.expanduser().glob("*.log"))
    from .platform import check_platform

    checks["Platform"] = partial(check_platform, settings)
    checks["Disk"] = partial(check_disk, settings.data_dir / "state.db", [p for p in logs if p.exists()])
    return checks


def _outdated(settings: Any, registry: Any, session_store: Any) -> list[str]:
    out = outdated_models(settings, registry)
    chats = session_store.list_models().values() if session_store is not None else ()
    old = sorted({m for m in chats if newer_default(m)})
    return out + [f"/model choice of a chat: {m} (now {newer_default(m)})" for m in old]


def _recent_runs(usage_store: Any) -> list[dict[str, Any]]:
    return usage_store.last_per_job(datetime.now(UTC) - timedelta(days=3)) if usage_store is not None else []


def _mcp_checks(registry: dict[str, Any]) -> dict[str, CheckFn]:
    from ..delegation.registry import resolve_mcp_servers

    out: dict[str, CheckFn] = {}
    for agent, spec in registry.items():
        try:
            servers = resolve_mcp_servers(spec)
        except Exception:
            log.exception("doctor: could not resolve MCP servers of %s", agent)
            continue
        for server, cfg in servers.items():
            label = f"MCP {agent}/{server}"
            out[label] = partial(check_mcp, label, cfg, spec.path.expanduser())
    return out


def _quote_symbol(rt: Any, portfolio: Any) -> str | None:
    if rt.stocks:
        return rt.stocks[0].symbol
    store = getattr(portfolio, "store", None)
    held = store.list() if store is not None else []
    return held[0].symbol if held else None


def _weather_fetch(settings: Any, kv: Any):
    from ..routines.collectors import CollectCtx, weather

    async def fetch() -> Any:
        ctx = CollectCtx(
            datetime.now(),
            None,
            None,
            None,
            None,
            None,
            settings.agent.web,
            settings.routines,
            kv,  # type: ignore[arg-type]
        )
        return await weather(ctx, "doctor")

    return fetch


def setup_doctor(
    settings: Any, channels: dict[str, Any], send: Callable[[str], Awaitable[None]] | None = None, **deps: Any
) -> DoctorService:
    """DoctorService with all configured checks, posting via `send` (default: the Discord main channel)."""
    from zoneinfo import ZoneInfo

    from ..board.store import KvStore
    from ..core.interfaces import OutgoingMessage

    kv = KvStore(settings.data_dir / "state.db")
    checks = build_checks(settings, channels, kv=kv, **deps)
    main = next(iter(sorted(settings.channels.discord.main_channels)), None)
    if send is None and main is not None and "discord" in channels:

        async def send(text: str) -> None:
            await channels["discord"].send(OutgoingMessage(chat_id=str(main), text=text))

    tz = ZoneInfo(settings.routines.timezone) if settings.routines.timezone else None
    return DoctorService(checks, kv, send, settings.doctor, tz)
