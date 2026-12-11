"""Shared state handed to the dashboard app."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from ..config import Settings
from ..core.sessions import SessionStore
from ..delegation.manager import JobManager
from ..delegation.registry import AgentSpec
from ..delegation.store import JobStore
from ..todos.store import TodoStore
from ..usage.claude_code import CachedScanner
from ..usage.events import UsageStore
from ..usage.plan import RateLimitStore
from .health import LogBuffer
from .sessions import WebSessions


@dataclass
class DashboardContext:
    settings: Settings
    usage_store: UsageStore
    job_store: JobStore
    registry: dict[str, AgentSpec]
    todo_store: TodoStore
    session_store: SessionStore
    health: LogBuffer
    token: str
    started_at: datetime
    job_manager: JobManager | None = None
    agent: Any | None = None  # needs summarize_and_reset(session_key)
    rate_limits: RateLimitStore | None = None
    claude_scanner: CachedScanner | None = None
    notifier: Any | None = None
    """notify.Notifier (Web Push); None disables the /api/push routes."""
    credits: Any | None = None
    """usage.credits.CreditService (needs `aestimate()`); None hides the credits panel's data."""
    portfolio: Any | None = None
    """portfolio.service.PortfolioService (needs `snapshot()`); None hides the portfolio panel's data."""
    calendar: Any | None = None
    """calendar_g.client.GoogleCalendarClient (needs `day()`); None hides the calendar panel's data."""
    doctor: Any | None = None
    """doctor.DoctorService (needs `last()` / `revision()`); None hides the self-check list."""
    errors: Any | None = None
    """diagnostics.tracker.ErrorStore (needs `since()`); None hides the errors panel's data."""
    library: Any | None = None
    health_archive: Any | None = None
    """health.archive.HealthArchive for the Health page; None hides it."""
    """library.store.LibraryStore; None hides the Files page's data."""
    expenses: Any | None = None
    """expenses.service.ExpenseService; set by the feature when it adds its page (shows the nav link)."""
    open_file: Callable[[str, bool], Awaitable[str]] | None = None
    """(ref, reveal) -> status: `open_on_mac` bound to the containment check; None hides "Open on Mac"."""
    discord_connected: Callable[[], bool | None] = field(default=lambda: None)
    web_sessions: WebSessions = field(default_factory=WebSessions)
    """Companion-app WebView sessions (``/app-login``); its ``is_active`` is wired to the device store."""
    panels: list[Any] = field(default_factory=list)
    """Feature panels (core.feature.DashboardPanel) contributed by registered features."""
    ops_summary: Callable[[], dict[str, Any]] | None = None
    """Counts-only status of this instance (instances/ops.py) for ``GET /ops/summary``; None: 404."""
    ops_control: Callable[[str, dict[str, Any]], Awaitable[dict[str, Any]]] | None = None
    """``POST /ops/control/<action>`` (instances/control.make_handler): the admin console's changes to this
    instance (overrides overlay, connection pause); None: 404."""
    instances: Callable[[], Awaitable[list[dict[str, Any]]]] | None = None
    """Admin: one row per registered instance (instances/ops.overview); None hides the Instances page."""
    restart_instance: Callable[[str], str] | None = None
    """Admin: restart an instance by name (``jarvis-instances restart``) -> status line."""
    sse_tick: float = 1.0
    stopping: bool = False
    """Set on shutdown so open live-update streams end cleanly."""
    """Seconds between SSE loop iterations (panels are checked every 5 ticks)."""

    @property
    def is_admin(self) -> bool:
        return self.settings.instance.role != "user"
