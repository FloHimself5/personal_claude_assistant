"""Generic slots for registered `Feature`s: build the enabled ones, then merge their contributions into the
places the hand-wiring fills (prompt fragments, MCP servers, per-turn chain, router, doctor, background tasks,
shutdown). With no registered feature every function is a no-op."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from ..core.feature import ChatRef, Feature, FeatureContext, overrides
from .state import App

log = logging.getLogger("assistant")


@dataclass
class ActiveFeature:
    feature: Feature
    service: Any


def _guard(f: Feature, what: str, fn: Callable[[], Any], default: Any = None) -> Any:
    """A broken feature must not take the assistant down: log it and carry on."""
    try:
        return fn()
    except Exception:
        log.exception("feature %s: %s failed", f.name, what)
        return default


def build_features(app: App) -> None:
    """Build every enabled registered feature (in `after` order) and collect prompt fragments."""
    from zoneinfo import ZoneInfo

    from ..core.features_registry import feature_config, load_features
    from ..instances.household import FEATURES as HOUSEHOLD_FEATURES
    from ..instances.household import tailor

    settings = app.settings
    tz = ZoneInfo(settings.routines.timezone) if settings.routines.timezone else None
    services = {
        k: v
        for k, v in {
            "location": app.location,
            "driving": app.driving,
            "calendar": app.cal_client,
            "transit": app.transit,
            "kitchen": app.kitchen,
            "todos": app.todo_store,
            "smarthome": app.home,
            "health": app.health,
            "library": app.library,
            "messages": app.messages,
        }.items()
        if v is not None
    }
    fctx = app.feature_ctx = FeatureContext(
        settings, app.ctx.channels, settings.data_dir, tz, app.alert, services, notify=app.notify
    )
    fctx.active = app.features
    household = getattr(getattr(settings, "instance", None), "household", False)
    for f in load_features():
        if household and f.name not in HOUSEHOLD_FEATURES:
            continue  # the shared display's Jarvis: a short list, everything else stays out
        try:
            cfg = feature_config(settings, f)
            if not f.enabled(cfg):
                continue
            svc = f.build(fctx, cfg)
            if household and svc is not None:
                tailor(f.name, svc, settings.data_dir)
        except Exception:
            log.exception("feature %s: could not be built: skipped", f.name)
            continue
        if svc is None:
            log.info("feature %s unavailable: skipped", f.name)
            continue
        fctx.services[f.name] = svc
        app.features.append(ActiveFeature(f, svc))
        log.info("feature %s on", f.name)
        if (text := _guard(f, "prompt", f.prompt)) is not None:
            app.fragments.append(text)


def feature_servers(app: App, existing: dict) -> dict:
    """`existing` plus the features' always-on MCP servers (a name clash keeps the built-in)."""
    out = dict(existing)
    for a in app.features:
        for name, server in _guard(a.feature, "mcp_servers", a.feature.mcp_servers, {}).items():
            if name in out:
                log.warning("feature %s: MCP server %r already exists: skipped", a.feature.name, name)
                continue
            out[name] = server
    return out


def chain_turn_servers(app: App, inner: Callable | None) -> Callable | None:
    """Per-turn server chain extended by the features' `turn_servers` (unchanged when none has any)."""
    feats = [a.feature for a in app.features if overrides(a.feature, "turn_servers")]
    if not feats:
        return inner
    own_key = app.own_key

    def feature_turn_servers(key: str):
        servers, names = inner(key) if inner else ({}, [])
        channel, chat_id = own_key(key) if own_key else key.partition(":")[::2]
        chat = ChatRef(channel, chat_id, key)
        for f in feats:
            extra = _guard(f, "turn_servers", lambda f=f: f.turn_servers(chat), {})
            for name, (server, tool_names) in extra.items():
                servers = {**servers, name: server}
                names = names + tool_names
        return servers, names

    return feature_turn_servers


def started_features(app: App) -> None:
    """The MasterAgent exists: late wiring hooks."""
    if app.feature_ctx is None:
        return
    app.feature_ctx.agent = app.agent
    for a in app.features:
        _guard(a.feature, "started", lambda a=a: a.feature.started(app.feature_ctx))


def collector_extras(app: App, routines: Any) -> None:
    """Register the features' briefing collectors and expose each service as `ctx.extra[<name>]`."""
    from ..routines.collectors import REGISTRY

    for a in app.features:
        routines.base_ctx.extra.setdefault(a.feature.name, a.service)
        for name, fn in _guard(a.feature, "collectors", a.feature.collectors, {}).items():
            REGISTRY.setdefault(name, fn)
    night = routines.base_ctx.extra.get("nightshift")
    if night is not None and hasattr(night, "fold_card"):  # brief2 days: the result moves into the brief
        night.fold_card = routines.folds_night


def router_contributions(app: App, router: Any) -> None:
    for a in app.features:
        f = a.feature
        for name, handler in _guard(f, "commands", f.commands, {}).items():
            if name in router.commands:
                log.warning("feature %s: command /%s already exists: skipped", f.name, name)
                continue
            router.commands[name] = handler
        router.incoming_hooks.extend(_guard(f, "incoming_hooks", f.incoming_hooks, []))
        router.reply_hooks.extend(_guard(f, "reply_hooks", f.reply_hooks, []))
        if overrides(f, "intercepts"):
            router.intercepts.extend(_guard(f, "intercepts", f.intercepts, []))


def start_feature_tasks(app: App, bg: Callable[[App, Any, str], None]) -> None:
    """Start each feature's background tasks (cancelled with the other background tasks on shutdown).
    Each runs under core/supervise.py: a crashed loop is restarted with back-off (A33)."""
    from ..core.autonomy_service import autonomy
    from ..core.supervise import supervise

    async def alert(text: str) -> None:
        if app.notify is not None:
            await app.notify.send(text, kind="report", tier="for_you", audience="system")

    stop = app.stop
    assert stop is not None
    for a in app.features:
        for i, run in enumerate(_guard(a.feature, "background", a.feature.background, [])):
            name = f"{a.feature.name}-{i}"
            task = supervise(name, lambda run=run: run(stop), stop, service=autonomy, alert=alert)
            bg(app, task, name)


def doctor_contributions(app: App, doctor: Any) -> None:
    for a in app.features:
        doctor.checks.update(_guard(a.feature, "doctor_checks", a.feature.doctor_checks, {}))


async def close_features(app: App) -> None:
    for a in reversed(app.features):
        try:
            await a.feature.close()
        except Exception:
            log.exception("feature %s: close failed", a.feature.name)


class _ChainedContext:
    """The context provider plus the features' `turn_context` lines (other attributes pass through)."""

    def __init__(self, inner: Any, feats: list[Feature]) -> None:
        self.inner, self.feats = inner, feats

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)

    async def line(self, chat_key: str, now: Any, *, is_dm: bool = False) -> str | None:
        parts: list[str] = []
        if self.inner is not None and (first := await self.inner.line(chat_key, now, is_dm=is_dm)):
            parts.append(first)
        for f in self.feats:
            try:
                if extra := await f.turn_context(chat_key, now):
                    parts.append(extra)
            except Exception:
                log.exception("feature %s: turn_context failed", f.name)
        return "\n".join(parts) or None


def chain_context(app: App, provider: Any) -> Any:
    """`provider` extended by the features' `turn_context` (unchanged when none has one)."""
    feats = [a.feature for a in app.features if overrides(a.feature, "turn_context")]
    return _ChainedContext(provider, feats) if feats else provider
