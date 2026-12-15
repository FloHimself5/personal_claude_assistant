"""`App`: the objects built during startup, handed from one wiring phase to the next."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from ..core.interfaces import AppContext


@dataclass
class App:
    settings: Any
    ctx: AppContext
    allowed: dict[str, set[str]]
    app_parts: Any = None
    # proactive routing (core)
    notify: Any = None
    proactive: tuple[str, str] | None = None
    own_chat: Callable[[str, str], tuple[str, str]] | None = None
    own_key: Callable[[str], tuple[str, str]] | None = None
    error_store: Any = None
    error_tracker: Any = None
    apply_guard: Any = None
    # stores + core services
    store: Any = None
    actions: Any = None
    """core/actions.ActionRegistry (durable buttons)."""
    todo_store: Any = None
    usage_store: Any = None
    run_slots: Any = None
    budget: Any = None
    rate_limits: Any = None
    portfolio_store: Any = None
    portfolio: Any = None
    health: Any = None
    credit_store: Any = None
    notifier: Any = None
    library: Any = None
    # per-turn tools (tools)
    bridge: Any = None
    manager: Any = None
    registry: dict = field(default_factory=dict)
    fragments: list[str] = field(default_factory=list)
    turn_servers: Callable | None = None
    debugger: Any = None
    debugger_hints: Any = None
    file_roots: Any = None
    files_open: Callable | None = None
    cal_client: Any = None
    credit_service: Any = None
    routine_store: Any = None
    alert: Callable | None = None
    location: Any = None
    # features, agent, router (assemble)
    provider: Any = None
    context: Any = None
    media: Any = None
    football: Any = None
    home: Any = None
    kitchen: Any = None
    messages: Any = None
    wx_warnings: Any = None
    transit: Any = None
    driving: Any = None
    driving_live: Any = None
    commute: Any = None
    agent: Any = None
    routine_service: Any = None
    router: Any = None
    features: list = field(default_factory=list)  # ActiveFeature (wiring/features_loop.py)
    feature_ctx: Any = None
    # running (run)
    stop: asyncio.Event | None = None
    background: list[asyncio.Task] = field(default_factory=list)
    tasks: list[asyncio.Task] = field(default_factory=list)
    connectivity: Any = None
    dash_server: Any = None
    mail_listener: Any = None
