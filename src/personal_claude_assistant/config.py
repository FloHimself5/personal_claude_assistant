"""Settings: config.yaml (structure) + .env (secrets)."""

from __future__ import annotations

import logging
import os
import re
import sys
from pathlib import Path
from typing import Any, Literal

import yaml
from dotenv import load_dotenv
from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator

from .core.models import DEFAULT_MODELS
from .util import child_env
from .util.osinfo import log_root

DEFAULT_PROMPT_FILES = ["IDENTITY.md", "SOUL.md", "USER.md", "AGENTS.md", "TOOLS.md", "MEMORY.md"]


class DiscordConfig(BaseModel):
    enabled: bool = True
    allowed_users: list[int] = Field(default_factory=list)
    """Discord user IDs allowed to talk to the bot. Empty = nobody (fail closed)."""
    main_channel: int | list[int] | None = None
    """Server channel ID(s) where the bot answers every message. Elsewhere it only answers when @mentioned."""
    slash_commands: bool = True
    """Register native slash commands (synced to the main channels' servers) mirroring the text commands."""

    @property
    def main_channels(self) -> set[int]:
        if self.main_channel is None:
            return set()
        if isinstance(self.main_channel, int):
            return {self.main_channel}
        return set(self.main_channel)


class ChannelsConfig(BaseModel):
    discord: DiscordConfig = Field(default_factory=DiscordConfig)


class QuietHoursConfig(BaseModel):
    """Local time window (may wrap midnight) in which scheduled task results are held back."""

    start: str = "22:30"
    end: str = "07:30"

    @field_validator("start", "end")
    @classmethod
    def _hhmm(cls, v: str) -> str:
        from .core.quiet import parse_hhmm

        parse_hhmm(v)
        return v.strip()


class NotifyConfig(BaseModel):
    """Where Jarvis posts on his own (briefing, reminders, alerts, job results, ...)."""

    target: Literal["discord", "app", "both"] = "discord"
    """discord: the Discord main channel; app: the companion app chat (falls back to Discord while the
    app is off or no device is paired); both: each of them."""
    quiet_hours: QuietHoursConfig | None = None
    """None = off. Results of scheduled delegations finishing inside the window are stored and released
    when it ends or at the briefing (whichever is first); a result with nothing new is not posted."""


class WebConfig(BaseModel):
    enabled: bool = True
    search_backend: Literal["ddgs", "brave", "searxng"] = "ddgs"
    searxng_url: str | None = None
    fetch_max_chars: int = 4000


class AgentConfig(BaseModel):
    model: str | None = None
    """Model ID or alias. None = Claude Code's own default, which can be an older model than expected."""
    workspace: Path = Path("workspace")
    extra_paths: list[Path] = Field(default_factory=list)
    """Single files outside the workspace the file tools may use too (exact paths, symlinks resolved).
    A member of the ``ideas`` share point gets ``<root>/shared/ideas/ideas.md`` added at load time."""
    builtin_tools: list[str] = Field(default_factory=list)
    tool_search: Literal["on", "auto", "off"] = "on"
    """Defer MCP tools behind Claude Code's tool search: only `core_tools` are sent with every request,
    the rest are found by search when needed. auto = the CLI decides by size; off = send all tools."""
    core_tools: list[str] | None = None
    """Tool names (e.g. `journey`, not `mcp__transit__journey`) always loaded with tool search on.
    None = the built-in core set (core/tool_search.py DEFAULT_CORE_TOOLS)."""

    @field_validator("tool_search", mode="before")
    @classmethod
    def _yaml_bool(cls, v: Any) -> Any:
        """YAML reads a bare `on`/`off` as a boolean."""
        return {True: "on", False: "off"}.get(v, v) if isinstance(v, bool) else v

    web: WebConfig = Field(default_factory=WebConfig)
    prompt_files: list[str] = Field(default_factory=lambda: list(DEFAULT_PROMPT_FILES))
    models: dict[str, str] = Field(
        default_factory=lambda: {a: DEFAULT_MODELS[a] for a in ("haiku", "sonnet")}
    )
    """Aliases usable with /model."""
    user_models: list[str] = Field(default_factory=lambda: ["haiku", "sonnet"])
    """On a user instance (``instance.role: user``), the /model aliases the user may pick (plus default)."""
    daily_reset_hour: int | None = 4
    """Local hour after which an older session is summarized and restarted. None disables."""
    recent_notes_days: int = 2
    summary_min_turns: int = 3
    summary_model: str | None = "haiku"
    """Model for summary calls: an alias from `models` or a model ID. None/empty = the session's model."""
    """Conversations shorter than this are reset without a summary call."""
    max_turns_per_session: int = 20
    """A chat session with this many turns is summarized and restarted before the next message (0 = off)."""
    idle_reset_minutes: int = 60
    """A chat session idle this long is summarized and restarted before the next message (0 = off)."""
    """Daily notes of today and the previous days are included in the system prompt."""
    max_turns: int = 10
    max_budget_usd_per_message: float | None = 1.0
    daily_budget_usd: float | None = None
    """Soft cap on this instance's recorded cost per local day (all sources). Reached: chat still answers
    (with a short notice), no new sub-agent jobs, scheduled model runs skipped. None: off."""
    timeout_seconds: float = 600
    glance: bool = True
    """Add a compact `[glance: …]` block (open todos, next events) to user turns in private chats,
    so ordinary questions need no tool round trip. Independent of the /context switch."""
    stream_replies: bool = True
    max_buffer_mb: float = 20
    """Largest single SDK message (e.g. a tool result with rendered PDF pages) before the reader fails."""
    """Show replies to the user's own messages while they are written (channels that can edit)."""


class CreatedAgentsConfig(BaseModel):
    """Agents Jarvis sets up on request (create_agent), stored in data/agents_dynamic.yaml."""

    expire_days: float = 7
    """Non-persistent agents are removed this long after their last use."""
    max_turns: dict[str, int] = Field(default_factory=lambda: {"haiku": 40, "sonnet": 40, "opus": 20})
    max_budget_usd: dict[str, float] = Field(
        default_factory=lambda: {"haiku": 0.5, "sonnet": 1.0, "opus": 3.0}
    )
    max_files: int = 10
    max_file_mb: float = 25
    max_total_mb: float = 60


class WatchdogSettings(BaseModel):
    """Delegated-job watchdog (delegation/watchdog.py); minutes."""

    enabled: bool = True
    waiting_remind_min: float = 3
    """Waiting this long: re-post the prompt to the notify target once + a short note."""
    waiting_cancel_min: float = 30
    """Waiting this long: cancel + note."""
    stalled_min: float = 10
    """Running without any SDK activity this long: cancel + note."""


class DelegationConfig(BaseModel):
    enabled: bool = False
    registry: Path = Path("agents.yaml")
    """Agent registry file; relative paths resolve against the config directory."""
    max_concurrent: int = 2
    default_max_turns: int = 20
    default_max_budget_usd: float = 1.0
    daily_budget_usd: float = 5.0
    max_buffer_mb: float = 20
    """Largest single SDK message of a delegated job (large Read results, e.g. PDF pages)."""
    default_action: Literal["allow", "confirm", "deny"] = "confirm"
    """Tool calls matching no agent rule."""
    user_enabled_tools: list[str] = Field(default_factory=list)
    """On a user instance, shell/code/repo/system tools are denied ("ask the admin to enable"); tool name
    globs listed here are enabled again (the admin's call, e.g. ``["mcp__github__*"]``)."""
    auto_answer: bool = True
    """Let Jarvis answer an agent's question when memory settles it (never approvals)."""
    models: dict[str, str] = Field(
        default_factory=lambda: {a: DEFAULT_MODELS[a] for a in ("haiku", "sonnet", "opus")}
    )
    """Aliases for agents.yaml, created agents (the only way they get a model) and the night shift."""
    agent_roots: list[Path] = Field(default_factory=lambda: [Path("~/Documents")])
    """Folders a created agent may work in must lie inside one of these."""
    created: CreatedAgentsConfig = Field(default_factory=CreatedAgentsConfig)
    watchdog: WatchdogSettings = Field(default_factory=WatchdogSettings)


class RemindersConfig(BaseModel):
    enabled: bool = True
    channel: str = "discord"
    chat_id: int | None = None
    """None = the caller picks a fallback chat (e.g. the Discord main channel)."""
    timed_lead_minutes: int = 60
    morning_time: str = "08:00"
    """Local "HH:MM"; date-only and overdue todos are announced once per day from this time on."""
    check_interval_seconds: int = 60

    @field_validator("morning_time")
    @classmethod
    def _check_morning(cls, v: str) -> str:
        m = re.fullmatch(r"(\d{2}):(\d{2})", v.strip())
        if not m or int(m[1]) > 23 or int(m[2]) > 59:
            raise ValueError("morning_time must be HH:MM")
        return v.strip()


class DesktopConfig(BaseModel):
    menu_bar: bool = True
    """macOS menu-bar item for the desktop app; closing the window then keeps Jarvis running there."""


class DashboardConfig(BaseModel):
    enabled: bool = True
    host: str = "127.0.0.1"
    port: int = 8787
    public_url: str = ""
    """Base URL the user can reach the dashboard at (e.g. a Tailscale https URL); enables "Open full
    report" link buttons on task cards. Empty: no links. Never put the login token here."""
    plan_usage_file: Path = Field(Path("~/.claude/plan-usage.json"), validate_default=True)
    """Written by scripts/statusline.py; account-wide plan usage."""

    @field_validator("plan_usage_file")
    @classmethod
    def _expand(cls, v: Path) -> Path:
        return v.expanduser()

    @field_validator("public_url")
    @classmethod
    def _base_url(cls, v: str) -> str:
        v = v.strip().rstrip("/")
        if v and not v.startswith(("http://", "https://")):
            raise ValueError("dashboard.public_url must start with http:// or https://")
        if "token=" in v:
            raise ValueError("dashboard.public_url must not contain the login token")
        return v


class DiscordBoardConfig(BaseModel):
    """Status board + daily chart + plan alerts in Discord (no model calls)."""

    enabled: bool = True
    channel_name: str = "dashboard"
    """Text channel (same server as the main channel) that holds the board message and the chart."""
    update_seconds: int = Field(60, ge=5)
    chart_time: str = "08:05"
    """Local "HH:MM"; the daily chart is posted from this time on (and on first start if missing)."""
    alert_percent: float = 80

    @field_validator("chart_time")
    @classmethod
    def _check_chart(cls, v: str) -> str:
        m = re.fullmatch(r"(\d{2}):(\d{2})", v.strip())
        if not m or int(m[1]) > 23 or int(m[2]) > 59:
            raise ValueError("chart_time must be HH:MM")
        return v.strip()


def _hhmm(v: str) -> str:
    m = re.fullmatch(r"(\d{2}):(\d{2})", v.strip())
    if not m or int(m[1]) > 23 or int(m[2]) > 59:
        raise ValueError("time must be HH:MM")
    return v.strip()


class _Timed(BaseModel):
    enabled: bool = True
    time: str = "08:00"

    @field_validator("time")
    @classmethod
    def _t(cls, v: str) -> str:
        return _hhmm(v)


class BriefingConfig(BaseModel):
    enabled: bool = True
    weekdays: str = "08:00"
    weekends: str = "10:00"
    style: Literal["chief", "classic", "brief2"] = "chief"
    """chief: the model leads with at most 3 prioritised "what matters" items (also the evening review);
    classic: the plain sections only; brief2: 3 lead lines + collapsed sections, facts stay local
    (routines/brief.py; config.example.yaml selects it for new configs)."""
    template_only: bool = False
    """brief2: never call the model (template phrasing only)."""
    block_minutes: int = Field(60, ge=15, le=240)
    """brief2: length of the calendar block the "Block it" button creates."""
    work_start: str = "09:00"
    work_end: str = "18:00"
    """brief2: the window the best free slot is searched in."""
    wake_delivery: bool = True
    """brief2: prepare the brief at `prepare_at` and deliver it when the phone reports waking up
    (`POST /api/v1/briefing/wake`); `latest_*` (default: weekdays/weekends) is the fallback time."""
    prepare_at: str = "05:30"
    wake_window: str = "05:00-10:30"
    """Wake events outside this window are ignored (a nap or a night-time unlock is no morning)."""
    latest_weekdays: str | None = None
    latest_weekends: str | None = None
    commute_anchor: bool = False
    """A weekday commute anchors the delivery: min(wake, leave-by - commute_lead), plus one nudge when
    the leave-by changed after the brief."""
    commute_lead: int = Field(45, ge=5, le=180)
    calm_sleep_hours: float = Field(5.5, gt=0, le=12)
    """A27 (kind `routines.calm_morning`): last night's sleep (health sync) under this many hours makes the
    morning calmer: the brief comes `calm_delay_min` after waking, shorter, and non-urgent notices wait."""
    calm_delay_min: int = Field(45, ge=0, le=180)
    calm_hold_until: str = "10:00"
    """Non-urgent notices are held (notice gate) until this time on a calm morning."""
    person: str = "default"
    """Whose section prefs apply (per-person profile)."""
    sections: dict[str, bool] = Field(default_factory=dict)
    """Sectioned brief switches (alerts, weather, appointments, todos, parcels, mail, health, money, foryou,
    app, chat). Default: all on, `chat` (full text in chat) off; the app and `/brief on|off` override."""

    @field_validator("weekdays", "weekends", "work_start", "work_end", "prepare_at", "calm_hold_until")
    @classmethod
    def _t(cls, v: str) -> str:
        return _hhmm(v)

    @field_validator("latest_weekdays", "latest_weekends")
    @classmethod
    def _opt_t(cls, v: str | None) -> str | None:
        return None if v is None else _hhmm(v)

    @field_validator("wake_window")
    @classmethod
    def _window(cls, v: str) -> str:
        a, _, b = v.partition("-")
        return f"{_hhmm(a.strip())}-{_hhmm(b.strip())}"

    def latest(self, weekday: int) -> str:
        """The fallback delivery time of a weekday (0 = Monday)."""
        return (
            (self.latest_weekdays or self.weekdays)
            if weekday < 5
            else (self.latest_weekends or self.weekends)
        )


class EveningConfig(_Timed):
    time: str = "21:00"


class MemoryUpkeepConfig(_Timed):
    """Nightly memory upkeep: condense new daily notes into memory/profile.md and the topic files, collect
    follow-ups in memory/open.md, archive old notes, reindex (routines/memory_upkeep.py). Posts only on
    failure."""

    time: str = "03:30"
    keep_days: int = Field(14, ge=1)
    """Daily notes older than this move to memory/archive/."""


class WeeklyReviewConfig(_Timed):
    day: str = "sun"
    time: str = "18:00"


class TodosReviewConfig(_Timed):
    """Weekly to-do review (slipped, Inbox, oldest open), a template message with buttons; off by default."""

    enabled: bool = False
    day: str = "sun"
    time: str = "19:00"
    language: Literal["de", "en"] = "de"
    """Language of the fixed texts (match `notifications.language`)."""


class MailReviewConfig(_Timed):
    """Weekly review of the auto-sorted Trash folder (rescues mail, learns style from Sent)."""

    enabled: bool = True
    day: str = "fri"
    time: str = "18:00"
    agent: str = "email"


class DelegationRoutineConfig(_Timed):
    """A delegation started on a schedule; its result goes through the normal relay (cards, buttons)."""

    name: str
    agent: str
    goal: str
    mode: str | None = None
    days: str = "daily"
    """daily | weekdays | weekends | mon,wed,…"""
    context_exports: list[str] = Field(default_factory=list)
    """``agent.export`` names (agents.yaml card.exports) appended to the goal as read-only context."""
    deferrable: bool = True
    """Not urgent: waits while the 5-hour window is nearly used (``autonomy.budget_pct``)."""

    @field_validator("name")
    @classmethod
    def _n(cls, v: str) -> str:
        v = v.strip().lower()
        if not v or not all(c.isalnum() or c in "_-" for c in v):
            raise ValueError("delegation routine name: letters, digits, _ or -")
        return v

    @field_validator("days")
    @classmethod
    def _d(cls, v: str) -> str:
        from .routines.schedule import parse_schedule

        parse_schedule(f"{v} 00:00")  # raises on unknown days
        return v.strip().lower()


class MailSummaryConfig(BaseModel):
    """Nightly automatic mail sort + summary by a delegated agent, started shortly before the briefing."""

    agent: str | None = "email"
    lead_minutes: int = 10
    since: str = "20:00"
    """Local time yesterday from which mail counts."""
    wait_minutes: int = 10
    """The briefing waits this long (after its own time) for the summary."""
    context_exports: list[str] = Field(default_factory=list)
    """``agent.export`` names appended to the nightly task, e.g. ``[jobhunt.applications]``."""

    @field_validator("since")
    @classmethod
    def _t(cls, v: str) -> str:
        return _hhmm(v)


class WeatherConfig(BaseModel):
    city: str | None = None
    lat: float | None = None
    lon: float | None = None


class NewsConfig(BaseModel):
    enabled: bool = False
    """Off by default: headlines are no longer part of the briefing card or prompt."""
    keywords: str = "Deutschland"
    region: str = "de-de"
    query: str | None = None
    """Deprecated alias for keywords."""
    count: int = Field(4, ge=1, le=8)


class StockConfig(BaseModel):
    symbol: str
    """Yahoo Finance symbol, e.g. VWRL.AS."""
    name: str | None = None
    """Display name; None = the exchange's long name."""
    wkn: str | None = None


class FootballTeamConfig(BaseModel):
    team: str
    """Club name as OpenLigaDB knows it (team or short name; else a unique substring)."""
    leagues: list[str] = Field(default_factory=lambda: ["bl1", "bl2", "bl3", "dfb"])
    """OpenLigaDB league shortcuts to look in (current season)."""


class JobWatchConfig(BaseModel):
    """Job-search extras on top of a scheduled jobhunt delegation (briefing line, instant ping, digest)."""

    agent: str | None = None
    """agents.yaml name whose finished reports feed the briefing line and the ping; None = off."""
    ping: bool = True
    ping_fit: float = 9.0
    ping_tiers: list[str] = Field(default_factory=lambda: ["A", "B"])
    deadline_days: int = 7


class RoutinesConfig(BaseModel):
    """Scheduled messages (briefing, wrap-ups, mail review) and chat-defined routines."""

    enabled: bool = True
    channel_name: str = "briefing"
    """Text channel in the main channel's server; falls back to the main channel."""
    timezone: str | None = None
    """IANA name, e.g. Europe/Berlin. None = this machine's local time."""
    briefing: BriefingConfig = Field(default_factory=BriefingConfig)
    evening: EveningConfig = Field(default_factory=EveningConfig)
    weekly_review: WeeklyReviewConfig = Field(default_factory=WeeklyReviewConfig)
    todos_review: TodosReviewConfig = Field(default_factory=TodosReviewConfig)
    memory_upkeep: MemoryUpkeepConfig = Field(default_factory=MemoryUpkeepConfig)
    mail_review: MailReviewConfig = Field(default_factory=MailReviewConfig)
    mail_summary: MailSummaryConfig = Field(default_factory=MailSummaryConfig)
    jobs: JobWatchConfig = Field(default_factory=JobWatchConfig)
    delegations: list[DelegationRoutineConfig] = Field(default_factory=list)
    """Scheduled delegations, e.g. a daily job search (run now: /routine run <name>)."""
    weather: WeatherConfig = Field(default_factory=WeatherConfig)
    news: NewsConfig = Field(default_factory=NewsConfig)
    stocks: list[StockConfig] = Field(default_factory=list)
    """Quotes in the briefing (daily change) and weekly review (5-day change)."""
    football: list[FootballTeamConfig] = Field(default_factory=list)
    """Favourite clubs: last result (past week) + next match in the briefing (OpenLigaDB, no key)."""
    compose_model: str | None = None
    """None = agent.models["haiku"], else agent.model."""
    exports_facts: list[str] = Field(default_factory=list)
    """``agent.export`` refs for pipeline facts (briefing sentence, weekly stats, dashboard panel), e.g.
    ``[jobhunt.tracker, jobhunt.leads]``; an export named ``*lead*`` holds leads (routines/pipeline.py)."""


class CalendarConfig(BaseModel):
    """Google Calendar (OAuth desktop client; run `uv run calendar-auth` once)."""

    enabled: bool = False
    """Google Calendar on/off (the phone calendar needs no flag: see ``connections``)."""
    provider: Literal["auto", "phone", "google", "ics"] = "auto"
    """Where events come from. auto: the phone while its last sync is fresh, else Google (when enabled),
    else ICS (not implemented yet: treated as not connected). Fixed values never fall back."""
    phone_fresh_hours: float = Field(6, gt=0)
    """auto: the phone's calendar snapshot counts as fresh this long."""
    calendars: list[str] = Field(default_factory=list)
    """Calendar IDs to read; empty = all calendars selected (visible) in Google Calendar."""
    credentials_dir: Path | None = None
    """Holds client_secret.json (you) and token.json (written by calendar-auth); default
    <data_dir>/google; a relative path is relative to the config dir."""


class ConnectionsConfig(BaseModel):
    """Services linked from the phone app (Android permissions instead of developer setup): status API,
    phone calendar sync, server-to-phone command queue, home, Hue pairing, mail login, keyless driving."""

    enabled: bool = True
    window_past_days: int = Field(1, ge=0, le=31)
    window_future_days: int = Field(30, ge=1, le=366)
    """Phone calendar events outside [-past, +future] days are dropped."""
    command_timeout_seconds: float = Field(20, gt=0)
    """calendar.write: not acked within this long -> "queued, will run when the phone is online"."""
    media_timeout_seconds: float = Field(6, gt=0)
    """media.* / contacts.lookup: no answer within this long -> "phone not reachable"."""
    command_ttl_hours: float = Field(24, gt=0)
    """A queued command the phone never acked expires after this long."""
    osrm_url: str = "https://router.project-osrm.org"
    """Keyless car estimate (no TomTom key): OSRM route service; the public demo by default."""
    geocode_url: str = "https://nominatim.openstreetmap.org"
    """Keyless address lookup for the estimate (Nominatim)."""
    rush_margin_percent: float = Field(25, ge=0, le=200)
    """Added to the free-flow time on weekdays 07-09 and 16-19."""
    hue_pair_seconds: float = Field(30, gt=0)
    hue_poll_seconds: float = Field(2, gt=0)


class HealthRetention(BaseModel):
    """How long intraday health detail is kept (per-day summaries are kept forever)."""

    intraday_days: int = 90
    """5-minute heart-rate buckets and SpO2 samples."""
    stages_days: int = 365
    """Sleep stage intervals (the night's session row and the day summary stay)."""


class HealthConfig(BaseModel):
    """Health data: Zepp (Amazfit) via the unofficial cloud API (ZEPP_EMAIL / ZEPP_PASSWORD in .env) and/or
    the companion app's Health Connect sync (``POST /api/v1/health``, needs app.enabled)."""

    enabled: bool = False
    provider: Literal["zepp", "app", "auto"] = "zepp"
    """zepp | app (companion app only) | auto (app data while its last sync is < app_fresh_hours old,
    else Zepp)."""
    app_fresh_hours: float = 36.0
    api_host: str | None = None
    """Data host override, e.g. api-mifit-de2.huami.com; None = from the login response."""
    refresh_minutes: int = 30
    """Today and yesterday are re-fetched when the cache is older than this."""
    retention: HealthRetention = Field(default_factory=HealthRetention)


class ContextConfig(BaseModel):
    """Day context: a compact `[context: …]` line (sleep, calendar, time) on the day's first message."""

    enabled: bool = True
    private_only: bool = True
    """Only in DMs and the configured main channels."""
    cache_minutes: float = 15
    """Weather/health/calendar lookups for the context line and the glance are reused this long."""


class DoctorConfig(BaseModel):
    """Zero-token self-check of all integrations: daily run + `/doctor`; posts only failures/recoveries."""

    enabled: bool = True
    time: str = "07:30"
    """Local "HH:MM" of the daily run (routines.timezone); keep it before the briefing."""
    credits_warn_below: float = 2.0
    """Warn when the estimated extra-usage credits (credits.currency) fall below this."""
    timeout_seconds: float = 20
    """Per check."""
    log_files: list[Path] = Field(default_factory=lambda: [log_root() / "personal-claude-assistant.log"])
    """Log files whose size is checked (plus data/logs/*.log and logging.dir/*.log)."""
    errors_fail_above: int = 20
    """The "Errors" check fails when more errors than this were logged in the last 24 h."""

    @field_validator("time")
    @classmethod
    def _t(cls, v: str) -> str:
        return _hhmm(v)


class NotificationsConfig(BaseModel):
    vapid_subject: str = "mailto:admin@localhost"
    """Contact URI sent to push services with each message (mailto: or https:)."""
    push_kinds: list[str] = Field(
        default_factory=lambda: ["reminder", "plan_alert", "task_finished", "task_question", "approval"]
    )


class MediaConfig(BaseModel):
    """Attachments: voice memos (local Whisper), photos and PDFs passed to the master agent."""

    enabled: bool = True
    stt_backend: Literal["auto", "mlx", "faster-whisper"] = "auto"
    """Speech-to-text engine. ``auto``: mlx-whisper on Apple Silicon, faster-whisper (extra ``voice``,
    CPU/CUDA) everywhere else."""
    whisper_model: str = "mlx-community/whisper-large-v3-turbo"
    """Hugging Face repo of an MLX Whisper model (multilingual; downloaded on first use)."""
    faster_whisper_model: str = "small"
    """faster-whisper model size or Hugging Face repo (tiny, base, small, medium, large-v3-turbo, …)."""
    faster_whisper_compute: str = "int8"
    """CTranslate2 compute type: int8 (CPU), float16 (CUDA GPU), … Device is picked automatically."""
    stt_hotwords: list[str] = ["Jarvis"]
    """Words the recogniser should expect (faster-whisper hotwords; mlx: part of the initial prompt)."""
    stt_prompt: str = ""
    """Extra vocabulary text, appended to the hotword prompt."""
    stt_vad: bool = True
    """Voice-activity filter (faster-whisper): drops silence, steadier on short clips."""
    stt_beam_size: int = 5
    stt_corrections: dict[str, str] = {
        "Java": "Jarvis",
        "Dschavis": "Jarvis",
        "Gervais": "Jarvis",
        "Travis": "Jarvis",
        "Jarvas": "Jarvis",
        "Charvis": "Jarvis",
        "Dscharvis": "Jarvis",
    }
    """Misheard word -> right word, applied only at the start of an utterance or after a greeting
    (hey/hi/okay/hallo...). Empty = off."""
    max_mb: float = 20
    """Attachments larger than this are not downloaded."""
    max_audio_min: float = 10
    """Longer voice memos are rejected."""
    retention_days: int = 7
    """Files in data/inbox older than this are deleted on startup."""


BUTLER_PROMPT = (
    "A calm, warm, older male voice with a refined, butler-like manner: deep and smooth, unhurried and "
    "polite, quietly reassuring, with clear and precise articulation."
)


class TtsQwen3Config(BaseModel):
    """Qwen3-TTS voice via mlx-audio (Apple Silicon, `uv sync --extra voice-mlx`). The voice is designed once
    from a text prompt into a reference clip, then every reply is cloned from that clip."""

    model: str = "mlx-community/Qwen3-TTS-12Hz-1.7B-Base-8bit"
    """Base model that speaks every reply in the voice of the reference clip (Hugging Face repo id)."""
    design_model: str = "mlx-community/Qwen3-TTS-12Hz-1.7B-VoiceDesign-8bit"
    """VoiceDesign model that turns `design_prompts` into the reference clip (used once per voice)."""
    voices: dict[str, str] = {"de": "butler", "en": "butler"}
    """Designed voice per reply language (language code -> name in `design_prompts`)."""
    design_prompts: dict[str, str] = {"butler": BUTLER_PROMPT}
    """Voice name -> description the voice is designed from."""
    reference_texts: dict[str, str] = {
        "de": "Guten Abend. Ich habe alles vorbereitet: Dein Kalender für morgen ist übersichtlich, "
        "das Wetter bleibt freundlich, und die Bahn fährt pünktlich um acht Uhr zwölf.",
        "en": "Good evening. Everything is prepared: your calendar for tomorrow is light, the weather stays "
        "mild, and your train leaves on time at eight twelve.",
    }
    """What the reference clip says, per language (about ten seconds of speech)."""
    reference_dir: str | None = None
    """Where the reference clips live (`<voice>.<lang>.wav` + `.txt`); default `<data_dir>/tts/qwen3`."""
    seed: int | None = 7
    """Random seed for designing; the same seed and prompt give the same voice."""
    idle_unload_min: float = Field(default=15, gt=0)
    """Models are freed after this many minutes without a spoken reply."""
    subprocess: bool = True
    """Run the models in a worker process (a crash there leaves the assistant up)."""
    timeout_s: float = Field(default=600, gt=0)
    """Longest wait for one synthesis (the first one also downloads the models)."""


class TtsConfig(BaseModel):
    """Spoken replies: replies to voice messages also come as audio in the app. Engine chain: the Qwen3
    voice (`engine: qwen3`, Apple Silicon) -> Piper -> the phone's own text-to-speech."""

    enabled: bool = False
    engine: Literal["piper", "qwen3"] = "qwen3"
    """qwen3: the designed voice on Apple Silicon, Piper elsewhere and when it fails; piper: Piper only."""
    qwen3: TtsQwen3Config = Field(default_factory=TtsQwen3Config)
    voices: dict[str, str] = {
        "de": "de_DE-thorsten-high",
        "en": "en_GB-alan-medium",
        "fr": "fr_FR-siwis-medium",
    }
    """Piper voice per reply language (language code -> voice name); downloaded on first use."""
    speed: float = Field(default=1.0, gt=0.25, le=3)
    """Speaking speed (1.0 = normal, 1.2 = faster)."""
    max_chars: int = Field(default=1500, ge=50)
    """Longer replies are cut (with "…") before synthesis."""


class LearningImmersionConfig(BaseModel):
    surfaces: list[str] = []
    """Surfaces that may switch to French: chat, briefing, notifications, widgets, voice."""
    french_days: list[str | int] = []
    """Planned French days: weekday names (mon..sun, mo..so) or numbers 0 (Monday) to 6."""
    french_days_random_per_week: int = Field(default=0, ge=0, le=7)
    """Random French days per week (0 = off), picked deterministically per day; adds to `french_days`."""
    full_switch: bool = False
    rescue: bool = True
    """Streak rescue: no session by `rescue_hour` -> French replies until a 5-minute session."""
    rescue_hour: int = Field(default=19, ge=0, le=23)


class LearningConfig(BaseModel):
    """Language learning (French): FSRS cards, lessons, stories, immersion. Data in <data_dir>/learning.db.
    Immersion and goal values seed the stored settings once; later changes go through /learn or the app."""

    enabled: bool = False
    language: str = "fr"
    daily_goal_min: int = Field(default=10, ge=1, le=240)
    immersion: LearningImmersionConfig = Field(default_factory=LearningImmersionConfig)
    quiz_per_day: int = Field(default=2, ge=0, le=6)
    """Quiz notifications per day (0 = off)."""
    quiz_from_hour: int = Field(default=9, ge=0, le=23)
    quiz_until_hour: int = Field(default=20, ge=1, le=24)
    train_offer: bool = True
    """Offer a short session when a train ride starts soon (needs transit)."""


class LibraryConfig(BaseModel):
    """Jarvis's file library: documents the user sends, kept and indexed (table `library` in state.db)."""

    enabled: bool = True
    dir: Path | None = None
    """Library root; default <data_dir>/library."""
    trash_days: float = 30
    """Deleted files stay in <dir>/.trash this long (purged on startup)."""
    finder_link: Path | None = None
    """Symlink to the library root created on startup (e.g. "~/Jarvis Library"; "{instance}" is replaced by
    the instance name); never replaces a real file/folder or a symlink to somewhere else."""
    vault: bool = True
    """End-to-end encrypted vault (<data_dir>/vault): the phone encrypts, the server stores ciphertext only
    and Jarvis sees names only (docs/vault.md)."""
    vault_max_mb: int = Field(default=25, ge=1, le=200)
    """Largest vault item (ciphertext)."""


class FilesConfig(BaseModel):
    """Files posted to the chat (send_file, attached reports, result attachments)."""

    open_buttons: bool = Field(default_factory=lambda: sys.platform == "darwin")
    """Add "Open on Mac" / "Show in Finder" buttons to posted files (default on when running on macOS)."""
    auto_open_max_mb: float = Field(default=20.0, gt=0)
    """Files asked for in the phone app open there up to this size (MB); larger ones ask first."""


class ModelPrice(BaseModel):
    """USD per million tokens."""

    input: float
    cache_write_5m: float
    cache_write_1h: float
    cache_read: float
    output: float
    long_context_threshold: int | None = None
    """Prompt tokens (input + cache) above this use `long_context` prices."""
    long_context: ModelPrice | None = None


def _default_prices() -> dict[str, ModelPrice]:
    # https://platform.claude.com/docs/en/about-claude/pricing (matched by model-id prefix)
    haiku_long = ModelPrice(input=0.5, cache_write_5m=0.625, cache_write_1h=1, cache_read=0.05, output=2.5)
    return {
        "claude-opus-5-6": ModelPrice(input=4, cache_write_5m=5, cache_write_1h=8, cache_read=0.2, output=20),
        "claude-opus-5-5": ModelPrice(input=4, cache_write_5m=5, cache_write_1h=8, cache_read=0.2, output=20),
        "claude-sonnet-5-6": ModelPrice(
            input=2, cache_write_5m=2.5, cache_write_1h=4, cache_read=0.1, output=10
        ),
        "claude-sonnet-5-5": ModelPrice(
            input=2, cache_write_5m=2.5, cache_write_1h=4, cache_read=0.1, output=10
        ),
        "claude-haiku-5-5": ModelPrice(
            input=0.1,
            cache_write_5m=0.125,
            cache_write_1h=0.2,
            cache_read=0.01,
            output=0.5,
            long_context_threshold=100_000,
            long_context=haiku_long,
        ),
        "claude-fable-5-2": ModelPrice(
            input=8, cache_write_5m=10, cache_write_1h=16, cache_read=0.2, output=40
        ),
    }


class CreditsConfig(BaseModel):
    """Estimate of Claude 'extra usage' credits (not reported by Anthropic; list prices, see /credits)."""

    enabled: bool = True
    notice: bool = True
    """Post a butler notice in the main channel when credits start/stop being used."""
    prices: dict[str, ModelPrice] = Field(default_factory=_default_prices)
    currency: str = "EUR"
    """Currency of top-ups, calibration and all shown amounts (list prices are USD, converted daily)."""
    usd_rate_fallback: float = 0.92
    """USD -> `currency` rate used when the daily rate fetch (frankfurter.app) fails and none is cached."""


class SecretsConfig(BaseModel):
    backend: Literal["auto", "keychain", "file"] = "auto"
    """Where ``*_keychain`` items live: auto = Keychain on macOS, else ``<data_dir>/secrets.json``."""


class KeychainItem(BaseModel):
    service: str
    account: str


class JobAlertsConfig(BaseModel):
    """Job-alert mails are written raw as .eml to ``drop_dir`` (0600) and skip sorting and the agent."""

    enabled: bool = False
    senders: list[str] = Field(default_factory=list)
    """Sender suffixes, e.g. ``@jobs.example``."""
    subject_hints: list[str] = Field(
        default_factory=lambda: [
            "job",
            "stelle",
            "vacanc",
            "position",
            "karriere",
            "career",
            "passend",
            "empfehl",
            "recommend",
            "neue",
            "new",
        ]  # fmt: skip
    )
    """The subject must contain one (skips account/notification mails)."""
    drop_dir: Path | None = None
    mark_read: bool = False


class JobRepliesConfig(BaseModel):
    """Replies from companies in the application tracker: local classification + one card per reply."""

    enabled: bool = False
    tracker_csv: Path | None = None
    """Read-only; company column + URL/careers/domain columns give the sender domains."""
    company_aliases: dict[str, list[str]] = Field(default_factory=dict)
    """Extra sender domains per company (recruiting platforms), e.g. ``{"Acme": ["ats.example"]}``."""
    agent: str = "jobhunt"
    mode: str = "status"


class MailListenerConfig(BaseModel):
    """IMAP IDLE listener: sorts new mail shortly after it arrives (rules.md shortcut + email agent)."""

    enabled: bool = False
    host: str = ""
    port: int = 993
    user_env: str = "MAIL_USER"
    """Env var (.env) holding the IMAP user name."""
    password_keychain: KeychainItem | None = None
    """macOS Keychain generic-password item (``security find-generic-password -s service -a account``)."""
    password_env: str | None = None
    """Alternative to the Keychain: env var holding the password."""
    folder: str = "INBOX"
    batch_minutes: float = 10
    """After the first new mail, wait this long and process everything that arrived as one batch."""
    rules_file: Path | None = None
    """The email agent's rules.md (sender -> folder table used for direct moves)."""
    log_file: Path | None = None
    """Move log (default: log.md next to rules_file)."""
    agent: str = "email"
    """Delegation agent for mail no plain rule covers."""
    context_exports: list[str] = Field(default_factory=list)
    """``agent.export`` names appended to the delegation goal, e.g. ``[jobhunt.applications]``."""
    max_backlog: int = 50
    """On start, at most this many unseen UIDs (newest) are processed."""
    imap_via: Literal["native", "system_python"] = "native"
    """``system_python``: run IMAP in ``imap_bridge.py`` on ``system_python`` (for servers that reject the
    venv's OpenSSL TLS but accept macOS' LibreSSL Python)."""
    system_python: str = "/usr/bin/python3"
    job_alerts: JobAlertsConfig = Field(default_factory=JobAlertsConfig)
    replies: JobRepliesConfig = Field(default_factory=JobRepliesConfig)


class LoggingConfig(BaseModel):
    """App-written logs: daily file + errors.log (all redacted); stdout only gets warnings and crashes."""

    dir: Path = Field(default_factory=lambda: log_root() / "personal-claude-assistant")
    """Default: ~/Library/Logs/… on macOS, ~/.local/state/… on Linux, %LOCALAPPDATA%\\… on Windows."""
    keep_days: int = 14
    level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    """Level of the daily file (-v forces DEBUG)."""
    stdout_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "WARNING"
    notify_errors: bool = True
    """Post new error kinds (or ones back after 24 h quiet) to the Discord main channel."""
    notify_per_hour: int = 5
    requiet_hours: float = 24
    """A known error is announced again only after this many quiet hours."""


class NightlyDebugConfig(BaseModel):
    """Nightly self-check: diagnose (and fix in a worktree) top errors of the last 24 h, one summary card."""

    enabled: bool = False
    time: str = Field("04:15", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    max_issues: int = Field(3, ge=1, le=10)


class SecurityCheckConfig(BaseModel):
    """Nightly local security scan (no model, no tokens): did the assistant or its sub-agents create insecure
    files in the last `window_hours`? Findings come as one card; a clean night only shows in the briefing."""

    enabled: bool = True
    time: str = Field("04:30", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    window_hours: float = Field(24, gt=0)
    fix_permissions: bool = False
    """Tighten group/world-readable secret files to 0600 (otherwise they are only reported)."""
    ignore: list[str] = Field(default_factory=list)
    """Globs (matched against the full path and the file name) of known-fine files."""
    extra_patterns: list[str] = Field(default_factory=list)
    """Private regexes that must not appear in the repo (names, IPs, ...). Keep them in config.yaml only."""
    max_file_mb: float = Field(2, gt=0)


class OffsiteConfig(BaseModel):
    """Encrypted off-machine copy of the newest local backup (needs the `age` binary; docs/backup-offsite.md).
    No keys in the repo: recipient/identity come from the git-ignored config or the Keychain."""

    recipient: str | None = None
    """age public key (``age1...``); alternative: ``recipient_keychain``."""
    recipient_keychain: KeychainItem | None = None
    identity_file: str | None = None
    """Private key file, only needed for `/backup verify` (restore test); or ``identity_keychain``."""
    identity_keychain: KeychainItem | None = None
    disk_path: str | None = None
    """External disk folder; skipped with a note while it is not mounted."""
    command: list[str] | None = None
    """Upload argv with ``{file}`` and ``{name}`` (rclone style)."""
    list_command: list[str] | None = None
    """Prints the remote file names, one per line (retention + restore verify)."""
    fetch_command: list[str] | None = None
    """Download argv with ``{name}`` and ``{out}``."""
    prune_command: list[str] | None = None
    """Delete argv with ``{name}``."""
    documents: bool = True
    """Include the documents of the local backup; each kept copy is complete and holds all of them again."""
    keep_daily: int = Field(7, ge=1)
    keep_weekly: int = Field(4, ge=0)


class BackupConfig(BaseModel):
    """Nightly local backup (sqlite3 backup API), rotation, monthly restore test; plus the start smoke test
    and the disk-space watch. Optional encrypted off-machine copy (``offsite``)."""

    offsite: OffsiteConfig | None = None

    enabled: bool = True
    time: str = Field("03:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    dir: Path | None = None
    """Default ``~/Jarvis/backups/<instance>/`` (dirs 0700, files 0600)."""
    keep_daily: int = Field(7, ge=1)
    keep_weekly: int = Field(4, ge=0)
    workspace: bool = True
    """Also back up the workspace (memory, files); caches, worktrees and secrets are left out."""
    workspace_max_file_mb: float = Field(50, gt=0)
    workspace_max_total_mb: float = Field(500, gt=0)
    """Size guard per backup day: bigger files are left out and listed in the day's BACKUP.json."""
    documents: bool = True
    """Also back up the library and the receipt files. An unchanged file takes space once for all days; new
    ones are left out (with an alert) when less than 1 GB would stay free."""
    smoke_test: bool = True
    smoke_delay_seconds: float = Field(20, ge=0)
    disk_min_gb: float = Field(5, ge=0)
    """Alert (at most every 12 h) below this much free space; 0 = off."""
    disk_check_minutes: float = Field(30, gt=0)
    tidy_log_days: int = Field(14, ge=1)
    """Disk tidy (autonomy kind backup.disk_tidy): rotated logs older than this go to a 24 h trash."""
    tidy_weekly: bool = True
    """Also tidy once a week, not only when the disk watch finds low space."""


class PowerConfig(BaseModel):
    """Power and outages of the machine: a notice when a server with a battery runs on it (Linux), an urgent
    one when it is low, one when power is back; "I was offline from X to Y" after a start. Admin only."""

    enabled: bool = True
    battery_notice_minutes: float = Field(5, ge=0)
    """On battery for this long before the first notice."""
    low_percent: int = Field(30, ge=1, le=99)
    """The urgent notice (also during quiet hours). Some systems suspend at 10 to 20 %: leave time to act."""
    outage_notice_minutes: float = Field(15, ge=0)
    """A gap longer than this is an outage, a shorter one an ordinary restart; 0 = no such notice."""


class NightShiftConfig(BaseModel):
    """Night shift: while the owner sleeps, Claude Code (headless, subscription login) improves the repo in a
    git worktree on a branch `night/YYYY-MM-DD`; the morning card offers merge / discard (docs/nightshift.md).
    Enable on ONE instance (the owner's)."""

    enabled: bool = False
    start: str = Field("22:30", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    """Quiet-hours start: the shift begins now (or earlier with /night or "good night")."""
    end: str = Field("07:30", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    wake_from: str = Field("05:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    """From this time on, the first chat message of the owner stops the shift (earlier ones are ignored)."""
    model: str = DEFAULT_MODELS["fable"]
    """Model ID, or an alias from `delegation.models`."""
    repo: Path | None = None
    """Git repo to work on (default: the config directory)."""
    base_branch: str = "main"
    worktrees_dir: Path = Path("~/.cache/personal-claude-assistant/nightshift")
    max_turns: int = Field(150, ge=5)
    """`--max-turns` per CLI session; reaching it ends the session normally and the next one continues."""
    max_sessions: int = Field(12, ge=1)
    session_timeout_minutes: int = Field(90, ge=5)
    reserve_morning_minutes: int = Field(60, ge=0)
    """No new session starts this long before the end (keeps the morning's 5-hour budget free)."""
    limit_retry_minutes: int = Field(30, ge=1)
    """Retry interval when a usage limit is hit and the CLI names no reset time."""
    grace_seconds: int = Field(120, ge=5)
    """After SIGINT the CLI may write its summary this long."""
    yield_minutes: int = Field(10, ge=1)
    """Pause this long when the owner's own turn needs the run slot."""
    keep_branches: int = Field(7, ge=1)
    test_command: list[str] = Field(default_factory=lambda: ["uv", "run", "pytest", "-q"])
    test_timeout_s: int = Field(900, ge=30)
    poll_seconds: float = Field(30.0, ge=0.05)
    mode: Literal["auto", "ask", "off"] = "auto"
    """auto: every night at `start` (old behaviour). ask: only after a yes to the weekly evening question
    (`/night` still starts one by hand). off: only `/night`."""
    ask_weekday: str | list[str] = "sun"
    """Weekday(s) of the question in ask mode (mon..sun)."""
    ask_time: str = Field("20:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    skip_if_unmerged: bool = True
    """Ask mode: while the previous night branch has commits not merged into `base_branch`, do not ask; send
    one short notice that it waits for review."""

    @field_validator("ask_weekday")
    @classmethod
    def _weekdays(cls, v: str | list[str]) -> list[str]:
        days = [v] if isinstance(v, str) else list(v)
        days = [d.strip().lower()[:3] for d in days]
        bad = [d for d in days if d not in ("mon", "tue", "wed", "thu", "fri", "sat", "sun")]
        if bad or not days:
            raise ValueError("ask_weekday: use mon..sun")
        return days

    @property
    def session_cap(self) -> int:
        """Sessions per night: in ask mode 4 unless `max_sessions` is set explicitly."""
        if self.mode == "ask" and "max_sessions" not in self.model_fields_set:
            return 4
        return self.max_sessions


class DebuggerConfig(BaseModel):
    """Debugging agent (agents.yaml entry `agent`): Investigate button on error notes, investigate tool,
    fixes in a git worktree outside the repo, Apply = merge + restart + readiness check (auto revert)."""

    enabled: bool = False
    agent: str = "debugger"
    repo: Path | None = None
    """Git repo the fixes are merged into (default: the config directory; should be the agent path)."""
    worktrees_dir: Path = Path("~/.cache/personal-claude-assistant/worktrees")
    budgets: dict[str, float] = Field(default_factory=lambda: {"diagnose": 1.0, "fix": 2.0, "deep": 3.0})
    """USD cap per run and mode (applied to the agent's mode_limits)."""
    max_turns: dict[str, int] = Field(default_factory=lambda: {"diagnose": 40, "fix": 60, "deep": 50})
    test_timeout_s: int = Field(600, ge=30)
    """Jarvis re-runs `uv run pytest -q` in the worktree before committing a fix."""
    service_label: str = ""
    """launchd label restarted after Apply (launchctl kickstart -k gui/<uid>/<label>); default
    com.personal-claude-assistant.bot, or .<instance name> for a managed instance."""
    ready_timeout_s: int = Field(180, ge=10)
    """After an applied fix: the chat channel must be connected within this time, else rollback."""
    max_boots: int = Field(3, ge=2)
    """Starts without a successful readiness check before an applied fix is rolled back."""
    nightly: NightlyDebugConfig = Field(default_factory=NightlyDebugConfig)


Severity = Literal["minor", "moderate", "severe", "extreme"]


class WarningsConfig(BaseModel):
    """DWD weather warnings via Bright Sky (no key): briefing line + push note for severe ones."""

    enabled: bool = False
    lat: float | None = None
    lon: float | None = None
    """None = the location of routines.weather (city or lat/lon)."""
    min_severity: Severity = "moderate"
    """Lowest severity shown in the briefing."""
    notify_severity: Severity = "severe"
    """Lowest severity that triggers a one-off Discord note."""
    check_minutes: int = Field(30, ge=5)


class TransitConfig(BaseModel):
    """Public transport (no key): leave-by reminders for located appointments. Backend `efa` (VRR EFA,
    default, NRW incl. DB trains) or `hafas` (transport.rest)."""

    enabled: bool = False
    provider: Literal["efa", "hafas"] = "efa"
    efa_url: str = "https://efa.vrr.de/standard"
    home: str = ""
    """Home address or stop name (resolved once and cached)."""
    home_stop_id: str | None = None
    """Stop id of the chosen provider (EFA e.g. de:99999:1234); overrides the resolved home."""
    products: list[str] = Field(default_factory=list)
    """Allowed products (e.g. [suburban, regional, bus]); empty = all."""
    buffer_minutes: int = Field(10, ge=0)
    """Arrive at least this long before the appointment."""
    lead_minutes: int = Field(15, ge=0)
    """Remind this long before the leave-by time."""
    api_url: str = "https://v6.db.transport.rest"
    rate_per_minute: int = Field(90, ge=1, le=100)
    check_interval_seconds: int = Field(120, ge=30)


class DrivingConfig(BaseModel):
    """Car travel times with live traffic (TomTom; key TOMTOM_API_KEY in .env): Jarvis drive_time and a
    car line next to transit trips in the briefing / leave-by reminder."""

    enabled: bool = False
    daily_cap: int = Field(500, ge=1)
    """Max TomTom requests per day (cache hits don't count)."""
    cache_minutes: float = Field(5, gt=0)
    """Route results are reused this long; address lookups for a week."""
    country: str = "DE"
    """countrySet for address search."""
    api_url: str = "https://api.tomtom.com"
    live_leave_by: bool = True
    """Phone app: live car leave-by for located events transit does not track (needs the app + a chat)."""
    live_check_seconds: int = Field(120, ge=30)


class CommuteConfig(BaseModel):
    """Daily commute suggestion in the morning briefing (and Jarvis `commute_now`): car with live traffic
    (needs driving) and/or the next public-transport connections (needs transit), home -> destination."""

    enabled: bool = False
    destination: str = ""
    """Work address (sent to TomTom / VRR EFA for routing)."""
    label: str = "Work"
    days: str = "weekdays"
    """weekdays | daily | comma list like mon,tue,thu."""
    arrive_by: str | None = None
    """Optional 'HH:MM'; None = suggest leaving around the briefing time."""
    modes: list[Literal["car", "transit"]] = Field(default_factory=lambda: ["car", "transit"])

    @field_validator("arrive_by")
    @classmethod
    def _arrive(cls, v: str | None) -> str | None:
        return _hhmm(v) if v else None

    @field_validator("days")
    @classmethod
    def _days(cls, v: str) -> str:
        v = v.strip().lower()
        if v not in ("weekdays", "daily") and not all(
            d.strip()[:3] in ("mon", "tue", "wed", "thu", "fri", "sat", "sun") for d in v.split(",")
        ):
            raise ValueError("days: weekdays | daily | mon,tue,...")
        return v


class ParkingConfig(BaseModel):
    """Remember where the car was parked: the phone app reports the car's Bluetooth connect/disconnect
    (`POST /api/v1/car/event`). A disconnect away from every saved place (location zones) is the spot."""

    enabled: bool = False
    ignore_radius_m: float = Field(150, gt=0)
    """A disconnect this close to a saved place (home, ...) is ignored."""
    keep_days: float = Field(30, gt=0)
    route_on_connect: bool = True
    """On connect, post the drive time to the next located calendar event within 3 h (needs driving)."""


class SpotifyAfterBriefing(BaseModel):
    playlist: str
    device: str | None = None
    volume: int = Field(30, ge=0, le=100)


class UsConfig(BaseModel):
    """Two Jarvis, one couple (``us`` share point, ``docs/instances.md``): wall, surprises, questions, dates,
    appreciation notes. Active only for a member of ``shared.us`` in ``instances.yaml``."""

    enabled: bool = True
    """False: off even for a member."""
    language: Literal["en", "de"] = "en"
    """Default language of the question pool (each person can change it with `/us lang`)."""
    poll_seconds: float = Field(30.0, ge=1, le=600)
    lead_days: list[int] = Field(default_factory=lambda: [21, 7])
    """Default gift-reminder leads (days before a date); the day itself always reminds."""
    remind_hour: int = Field(8, ge=0, le=23)
    """Date reminders are sent from this local hour on."""
    question_time: str = Field("19:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    """Default time to ask the question of the day (each person: `/us questions daily 20:00`)."""
    reask_hours: float = Field(4.0, ge=1)
    """One gentle re-ask of an unanswered question after this many hours; never more."""
    night_start: str = Field("22:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    night_end: str = Field("08:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    """Appreciation notes are never delivered inside this window (nor in `notify.quiet_hours`)."""
    appreciation_prompt: bool = False
    """Sundays: a private "anything you appreciated this week?" prompt (nothing leaves unless you answer)."""
    today_days: int = Field(30, ge=0, le=365)
    """Countdown lines in the Today feed for dates within this many days (0: none)."""
    bucket_match: Literal["yes", "yes_maybe"] = "yes"
    """Bucket list: "yes" = both said yes; "yes_maybe" = nobody said no and at least one said yes.
    Same on both instances. The partner never sees a vote, only the match."""
    date_evening: str = Field("18:30-22:30", pattern=r"^([01]\d|2[0-3]):[0-5]\d-([01]\d|2[0-3]):[0-5]\d$")
    """Date-night planner: the evening window that must be free in your own calendar."""
    date_budget: str = ""
    """Date-night planner: a free-text budget hint shown with each proposal (e.g. "about 60 EUR")."""
    date_days: int = Field(10, ge=1, le=30)
    """Date-night planner: how many days ahead it looks."""


class JokesFrequency(BaseModel):
    per_replies: int = Field(10, ge=1)
    """At most one joke reference per this many assistant replies in a chat."""
    per_day: int = Field(2, ge=0)
    """At most this many joke references per day (counted per instance)."""


class JokesConfig(BaseModel):
    """Shared inside jokes (``jokes`` share point, ``docs/instances.md``): tools, `/jokes`, `/api/v1/jokes`.
    Active only for a member of ``shared.jokes`` in ``instances.yaml``."""

    enabled: bool = True
    """False: off even for a member."""
    weekly_throwback: bool = False
    """Add a "remember when..." line (an old joke) to the weekly review."""
    frequency: JokesFrequency = Field(default_factory=JokesFrequency)
    min_score: int = Field(1, ge=1)
    """Matching words between the user's message and a joke's title/tags needed to offer it."""
    repeat_days: float = Field(7, ge=0)
    """The same joke is not offered again within this many days."""
    poll_seconds: float = Field(10.0, ge=1, le=300)
    """How often the shared db is checked for "saved a new joke" notices."""


class ExpensesConfig(BaseModel):
    """Shared expenses (``expenses`` share point, ``docs/instances.md``): ledger in integer cents, splits,
    settle-up, chat entry, `/money`, `/api/v1/money/*`. Off by default (money data stays on this machine;
    non-members get a private ``<data_dir>/expenses.db``)."""

    enabled: bool = False
    currency: str = "EUR"
    """Default currency of the household group."""
    category_rules: dict[str, list[str]] = Field(default_factory=dict)
    """Own categories: {category: [word prefixes]}, checked before the built-in rules."""
    notify_others: bool = True
    """Tell the other members (quietly) when an entry that affects them is added/edited."""
    poll_seconds: float = Field(10.0, ge=1, le=3600)
    """How often notices and due recurring entries are processed."""
    monthly_report: bool = True
    """On the 1st: a report card for last month plus a PDF in the library's Finances folder."""
    report_hour: int = Field(8, ge=0, le=23)


class LidlConfig(BaseModel):
    """Lidl Plus receipt sync (docs/lidl.md). UNOFFICIAL API: may break, likely against Lidl's terms, sends
    the app's version header. Off by default. Receipts stay in ``<data_dir>/lidl.db``; no model call."""

    enabled: bool = False
    country: str = Field("DE", pattern=r"^[A-Za-z]{2}$")
    language: str = Field("de", pattern=r"^[A-Za-z]{2}$")
    time: str = Field("02:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    """Nightly sync time (local)."""
    app_version: str = "16.43.4"
    """`App-Version` header the API expects; bump it here when the API starts rejecting the sync."""
    kitchen: bool = True
    """Put bought items into kitchen stock (names are normalized locally; only unclear ones go to
    `/lidl review`)."""
    stock_nonfood: bool = False
    """Also stock household / hygiene / toy lines (default: ignored, never reviewed)."""
    model_normalize: bool = False
    """Ask the model about unclear names: one batched call per sync, bare names only (no prices, dates or
    store). Default off: everything stays local."""
    expenses: bool = True
    """Propose a household expense per receipt (confirm card)."""
    auto_confirm_expenses: bool = False
    """Save the expense without asking (default: a Save / Discard card)."""
    category: str = "groceries"
    payee: str = "Lidl"
    item_map: dict[str, str] = Field(default_factory=dict)
    """Receipt line -> kitchen product (exact, case-insensitive); "" ignores the line."""
    skip_words: list[str] = Field(
        default_factory=lambda: ["pfand", "leergut", "tragetasche", "rabatt", "coupon"]
    )
    first_days: int = Field(14, ge=1, le=365)
    """The first sync imports only receipts from the last N days (for stock)."""
    first_sync_days: int = Field(0, ge=0, le=365)
    """First sync: receipts older than N days get no expense card (0 = from the connect day on)."""
    max_pages: int = Field(5, ge=1, le=50)
    stale_hours: float = Field(50, gt=0)
    """Doctor: "last ok" older than this is a warning."""


class FeedbackConfig(BaseModel):
    """Weekly review of the thumbs-down replies (one model call, admin only; skipped without feedback)."""

    enabled: bool = True
    day: Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun"] = "sun"
    time: str = Field("19:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")


class LearnedConfig(BaseModel):
    """ "What Jarvis learned": a weekly card of the new or changed long-term facts (Keep / Edit / Forget);
    sent outside quiet hours, `/learned` opens it anytime (learned/)."""

    enabled: bool = True
    day: Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun"] = "sun"
    time: str = Field("18:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    max_facts: int = Field(8, ge=1, le=20)
    """Facts per card; the rest wait for `/learned`."""


class SpeakerConfig(BaseModel):
    """One Bluetooth speaker for the morning playlist (docs/spotify.md, "Speakers")."""

    name: str
    kind: Literal["ue_ble_wake", "bt_connect"] = "bt_connect"
    """ue_ble_wake: wake a UE speaker over BLE (best effort); bt_connect: connect only."""
    address: str
    """Bluetooth address (find it with `python -m personal_claude_assistant.spotify.speakers scan`)."""
    host_address: str = "auto"
    """ue_ble_wake: the Mac's own Bluetooth address; "auto" reads it from the system."""


class SpotifyConfig(BaseModel):
    """Spotify (Web API, PKCE login, no client secret): music tools, /music, /api/v1/music/*.
    See docs/spotify.md. Listening data stays on this machine; only what a turn needs reaches the model."""

    enabled: bool = False
    client_id: str | None = None
    redirect_uri: str = "http://127.0.0.1:8787/spotify/callback"
    """Must be a loopback IP (127.0.0.1), not "localhost", and match the Spotify app's setting exactly."""
    default_device: str | None = None
    phone_name: str | None = None
    """The phone's Spotify device name (optional; learned automatically once it has been seen online)."""
    playlists: dict[str, str] = Field(default_factory=dict)
    """Aliases: "focus" -> playlist name, URI or open.spotify.com link."""
    after_briefing: SpotifyAfterBriefing | None = None
    """Start this playlist quietly after the morning briefing posts."""
    speakers: list[SpeakerConfig] = Field(default_factory=list)
    """Tried in order for the morning playlist; the Mac's Spotify app plays via the first that comes up."""
    fallback: Literal["phone", "none"] = "phone"
    """When no speaker comes up: wake the phone's Spotify ("none": stay silent)."""
    mac_player: bool = False
    """Play on the Mac's Spotify desktop app routed to a speaker (needed for `speakers`)."""
    speaker_timeout: float = Field(25.0, gt=0)
    """Seconds each speaker gets to come up."""
    french_days_playlist: str | None = None
    """Used instead of after_briefing.playlist on French days (needs the learning feature)."""


class CaptureConfig(BaseModel):
    """Quick capture (`POST /api/v1/capture`): local rules route a line to shopping / reminder / idea / todo /
    note; the model is only asked when the rules are unsure."""

    enabled: bool = True
    use_model: bool = True
    """Ask the model to classify a line the rules cannot place (otherwise it becomes a note)."""
    keep_days: float = Field(2, gt=0)
    """How long a capture can still be undone."""


class MemoConfig(BaseModel):
    """Voice memo to tasks: a long or "memo ..." voice message is split into todos, shopping items,
    appointments, reminders and notes, shown on one confirm card; nothing is saved before Save."""

    enabled: bool = True
    min_seconds: float = Field(20, gt=0)
    """A voice message at least this long is a memo (channels without a duration: ~2.5 words per second)."""
    max_items: int = Field(20, ge=1, le=24)
    model: str = ""
    """Alias from agent.models for the split call; empty = the agent's default model."""


class CareConfig(BaseModel):
    """Medication and routine reminders (`/meds`): a "Taken" button, one follow-up, then stop. Local only."""

    enabled: bool = True
    followup_minutes: int = Field(30, ge=1, le=600)
    grace_hours: float = Field(6, gt=0)
    """A slot missed by more than this (e.g. the assistant was off) is skipped, not announced."""
    refill_days: int = Field(7, ge=1, le=60)
    """A28: a tracked medication (pack size set) that runs out within this many days goes on the shopping list
    (and a "Get new prescription" todo when it needs one); kind `care.refill`."""


class CheckupsConfig(BaseModel):
    """Checkups due (A25): dentist, eye doctor, skin check, GP, vaccinations, car inspection: a list with the
    last visit and an interval; due soon = a todo "Book ... appointment" (kind `checkups.book_todo`)."""

    enabled: bool = True
    lead_days: int = Field(28, ge=1, le=180)
    """A todo is created this many days before the due date."""
    check_hours: float = Field(12, gt=0)
    """How often the due check (and the calendar history scan) runs."""
    calendar_days: int = Field(90, ge=7, le=400)
    """The calendar history scan looks this far back for a visit of a listed checkup."""


class DeviceActionsConfig(BaseModel):
    """Tools that hand an action to the phone (timer, alarm): `set_timer`, `set_alarm`."""

    enabled: bool = True


class ZoneConfig(BaseModel):
    name: str
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    radius_m: float = Field(150, gt=0)
    placeholder: bool = False
    """Template value, not a real place: ignored (treated as unset) until replaced."""

    @field_validator("name")
    @classmethod
    def _n(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("zone name must not be empty")
        return v


class LocationConfig(BaseModel):
    """Phone location via OwnTracks (HTTP mode) posted to the dashboard's ``/owntracks`` endpoint.
    Credentials: OWNTRACKS_USER / OWNTRACKS_PASSWORD in .env (``uv run owntracks-setup``)."""

    enabled: bool = False
    history_days: float = Field(7, gt=0)
    """Points and zone events older than this are deleted (checked hourly)."""
    zones: list[ZoneConfig] = Field(default_factory=list)
    """Named circles; ``home`` is used for "distance to home" and "not at home" checks."""
    notify_zones: bool = False
    """Post a short chat note on arrived/left zone events (they are always logged)."""
    fresh_minutes: float = Field(15, gt=0)
    """A position counts as current (transit origin, weather warnings) for this long ..."""
    fresh_accuracy_m: float = Field(200, gt=0)
    """... and only when at least this accurate."""
    zone_accuracy_m: float = Field(500, gt=0)
    """Points less accurate than this don't change the zone state (avoids flapping)."""
    max_body_kb: int = Field(64, ge=1, le=1024)
    rate_per_minute: int = Field(60, ge=1)
    nominatim_url: str = "https://nominatim.openstreetmap.org"


class RegressionConfig(BaseModel):
    """Weekly tool-choice regression (regression/requests.yaml): each request goes through the real agent
    as a dry run (tools recorded and denied). Runs on the admin instance only; reports only on changes."""

    enabled: bool = True
    """Default on for the admin instance; never runs on a user instance."""
    model: str | None = "haiku"
    """Model for the sweep (a cheap one); None = the agent's model."""
    weekday: int = Field(6, ge=0, le=6)
    """0 = Monday ... 6 = Sunday."""
    hour: int = Field(23, ge=0, le=23)
    max_requests: int = Field(40, ge=1, le=60)
    skip_above_percent: float = Field(70, ge=0, le=100)
    """Skip the run when a plan window (5-hour / 7-day) is used above this."""
    requests_file: Path = Path("regression/requests.yaml")


class ConnectivityConfig(BaseModel):
    """Mac Tailscale watchdog (app running + `tailscale serve` of the dashboard port, repaired when
    possible) and a phone-location freshness reminder. Notes go to the reminder chat, on transitions only."""

    enabled: bool = True
    tailscale_cli: Path = Path("/Applications/Tailscale.app/Contents/MacOS/Tailscale")
    """Tailscale CLI; the check is skipped when missing or not on macOS."""
    manage_serve: bool = True
    """Re-add `tailscale serve --bg <dashboard.port>` when the serve config is missing."""
    serve_https_port: int | None = None
    """HTTPS port of that serve (`--https=<n>`); default 443, for a managed instance on another dashboard
    port that port, so several instances don't replace each other's serve."""
    check_minutes: float = Field(10, gt=0)
    start_wait_seconds: float = Field(30, ge=0)
    """After `open -a Tailscale`, wait this long for the backend to be Running."""
    location_stale_hours: float = Field(6, gt=0)
    """Remind (waking hours only) when the last phone point is older than this (location.enabled)."""
    location_repeat_hours: float = Field(12, gt=0)
    waking_start_hour: int = Field(8, ge=0, le=23)
    waking_end_hour: int = Field(23, ge=1, le=24)
    """Reminders only when waking_start_hour <= local hour < waking_end_hour (routines.timezone)."""

    @field_validator("tailscale_cli")
    @classmethod
    def _expand_cli(cls, v: Path) -> Path:
        return v.expanduser()


class AppUpdateConfig(BaseModel):
    """Self-update of the companion app: the server offers a newer APK (``GET /app/update``, ``/app/apk``)."""

    enabled: bool = True
    apk_path: Path | None = None
    """None: the app published for this machine (``<JARVIS_ROOT>/shared/app/``, ``scripts/publish_app.py``),
    else the checkout's own Gradle build. A path of your own (relative to the base dir) wins over both;
    ``output-metadata.json`` sits next to the APK."""
    channel: Literal["every", "major", "manual"] | None = None
    """Which versions this instance's phone is offered: every (default for everyone), major (only a higher
    minor/major version, or one the admin released), manual (only released ones)."""


class AppInboxConfig(BaseModel):
    """What the app's action inbox lists (``app_api/inbox_rules.py``): only real asks from the chat;
    information expires. The same defaults apply to every instance."""

    only_asks: bool = True
    """Chat cards enter the inbox only when they ask something (false: informational cards too)."""
    info_ttl_hours: float = Field(24, ge=0)
    """Digests and other information leave the inbox after this many hours (0 = never)."""
    card_max_age_days: float = Field(3, ge=0)
    """Chat cards with buttons older than this no longer count (still clickable in the chat; 0 = no limit)."""


class AppConfig(BaseModel):
    """Companion phone app: JSON API under ``/api/v1`` on the dashboard server (``docs/app-api.md``).
    Devices pair with a one-time code (``/app pair`` or ``uv run app-pair``) and use a bearer token."""

    enabled: bool = False
    user_id: str = ""
    """Allowlisted owner the app speaks as; empty: the first Discord allowed user (else "owner")."""
    session: Literal["separate", "shared"] = "separate"
    """separate: own conversation ``app:<user>``; shared: the Discord main channel's conversation."""
    rate_per_minute: int = Field(120, ge=1)
    """Requests per device per minute (pairing and failed auth have their own, stricter limits)."""
    max_upload_mb: float = Field(20, gt=0)
    keep_events: int = Field(200, ge=10)
    """Events kept for ``Last-Event-ID`` resume."""
    app_update: AppUpdateConfig = Field(default_factory=AppUpdateConfig)
    inbox: AppInboxConfig = Field(default_factory=AppInboxConfig)


class HueConfig(BaseModel):
    host: str | None = None
    """Bridge host/IP; null: discover via mDNS (`_hue._tcp`, macOS dns-sd) or Philips' discovery service."""
    credentials: Path = Path("hue/credentials.json")
    """``{"username", "clientkey"}`` from pairing; relative to data_dir (or to ``<root>/shared/home/`` for a
    member of the ``home`` share point); made absolute at load time."""
    cache_seconds: float = Field(30, ge=0)


class SmarthomeAutoConfig(BaseModel):
    """Lights that follow you home (autonomy kinds ``smarthome.arrive_lights_on`` and
    ``smarthome.leave_lights_off``, default level "tell"; change it with ``autonomy.levels``).
    Needs ``location`` with a saved home."""

    enabled: bool = False
    arrive_on: bool = True
    """Arriving home between sunset and `dark_until_hour`: lights on (sunset computed locally)."""
    arrive_scene: str = ""
    """Hue scene to recall (empty: just switch `arrive_rooms` on)."""
    arrive_rooms: list[str] = Field(default_factory=list)
    """Rooms/zones/lights for the scene's room or for plain switching on; empty and no scene: nothing."""
    dark_until_hour: int = Field(1, ge=0, le=6)
    """Local hour (after midnight) when "after dark" ends."""
    leave_off: bool = True
    """You left: lights off. In effect only with `unknown_is_away`."""
    leave_rooms: list[str] = Field(default_factory=list)
    """What to switch off; empty: every light."""
    unknown_is_away: bool = False
    """Jarvis only knows where you are. True: lights off when you leave, also when somebody else may still be
    home. Default: do nothing."""
    only_admin: bool = False
    """Only the admin instance acts (default: any instance for its own person; a claim file next to the Hue
    credentials makes sure a shared home is switched once)."""


class GlideConfig(BaseModel):
    """The light mode "Colour glide" (smarthome/glide.py): colour lamps move softly from colour to colour."""

    enabled: bool = True
    lights: list[str] = Field(default_factory=list, max_length=20)
    """What "colour glide" means when no lamp or room is named: lights, rooms or light groups by name; empty =
    the colour lamps that are on."""
    hours: float = Field(6, gt=0, le=24)
    """It ends by itself after so many hours."""
    night: str = Field("01:00-06:00", pattern=r"^(([01]\d|2[0-3]):[0-5]\d-([01]\d|2[0-3]):[0-5]\d)?$")
    """In this window it ends when nobody has used it for an hour; "" = never."""


class SmarthomeConfig(BaseModel):
    """Philips Hue lights: Jarvis tools (home_status, light_set, scene_activate), `/light` and
    ``/api/v1/home`` for the app."""

    enabled: bool = False
    hue: HueConfig = Field(default_factory=HueConfig)
    aliases: dict[str, list[str]] = Field(default_factory=dict)
    """Light groups by your own name -> light/room names, e.g. ``{"TV lights": ["Lamp A", "Lamp B"]}``.
    "turn on TV lights" / "TV-Licht aus" switches all of them together (same state; colours, dimming,
    scenes of their room); members stay addressable by their own names. ``auto.arrive_rooms`` and
    ``leave_rooms`` accept them too. Jarvis can create one from chat (admin only)."""
    auto: SmarthomeAutoConfig = Field(default_factory=SmarthomeAutoConfig)
    glide: GlideConfig = Field(default_factory=GlideConfig)


class KitchenConfig(BaseModel):
    """Shopping list, stock and recipes (`data/kitchen.db`): Jarvis tools, `/shop` `/stock` `/cook`,
    ``/api/v1/kitchen`` and a best-before line in the briefing."""

    enabled: bool = False
    expiring_days: int = Field(2, ge=0, le=30)
    """Briefing line for stock whose best-before is within this many days."""
    open_food_facts: bool = True
    """Barcode lookups on world.openfoodfacts.org (results cached in the products table)."""
    staples: list[str] = Field(
        default_factory=lambda: ["Salz", "Pfeffer", "Wasser", "Pflanzenöl", "Olivenöl", "Zucker"]
    )
    """Products always counted as available for "what can I cook" (name or alias); [] turns it off."""
    nonfood_keywords: list[str] = Field(default_factory=list)
    """Extra name keywords for non-food (kitchen/nonfood.py): such products go to the "household" location,
    which recipes, cookable, use-it-up and eat-soon skip."""
    storage_only: bool = False
    """The stock is only the storage room and is kept by hand: ticking off the shopping list and receipts add
    nothing, there is no fridge or freezer, and recipes judge only what is kept there (the rest counts as "not
    tracked", not as missing). Instances that share the kitchen need the same value."""
    db: Path = Path("kitchen.db")
    """Relative to data_dir (or to ``<root>/shared/kitchen/`` for a member of the ``kitchen`` share
    point); made absolute at load time."""


class MessagesConfig(BaseModel):
    """Messages between Jarvis instances on one machine (``messages`` share point, ``docs/instances.md``):
    `send_message` tool, `/tell`. Active only for a member of ``shared.messages`` in ``instances.yaml``."""

    enabled: bool = True
    """False: off even for a member."""
    poll_seconds: float = Field(5.0, ge=1, le=300)
    """How often the shared db is checked for due messages and delivery/read receipts."""
    db: Path | None = None
    """Set at load time: ``<root>/shared/messages/messages.db`` for a member, else None (feature off)."""


class AdminConsoleConfig(BaseModel):
    """Admin console (``docs/instances.md`` "Admin console"): ``/admin`` pages and ``/admin/api/v1`` on the
    admin instance for the Mac admin app; built only when ``instance.role`` is admin."""

    enabled: bool = True
    networks: list[str] = Field(
        default_factory=lambda: ["127.0.0.0/8", "::1/128", "100.64.0.0/10", "fd7a:115c:a1e0::/48"]
    )
    """Client networks allowed to reach ``/admin`` (loopback + Tailscale by default); others get 404."""
    session_days: int = Field(30, ge=1, le=365)
    """Lifetime of the console window's cookie (the device token itself never expires until revoked)."""


class InstanceConfig(BaseModel):
    """This Jarvis among several on one machine (``docs/instances.md``); shown by the app."""

    name: str = ""
    """Default: the instance folder name (the config directory)."""
    color: str = ""
    """Accent colour for the app header, ``#rrggbb``; empty: none."""
    managed: bool = False
    """Set at load time: running as a ``jarvis-instances`` instance (``JARVIS_HOME``)."""
    role: Literal["admin", "user"] = "admin"
    """Set at load time from ``instances.yaml`` (``role:`` / ``admin:``); classic mode: admin. A user
    instance hides admin commands and panels, denies system tools to sub-agents and hands system notices
    to the admin instance (docs/instances.md "Roles")."""
    household: bool = False
    """Set at load time (``role: household`` in ``instances.yaml``): belongs to nobody, runs only what a
    shared display needs (``instances/household.py``). Its ``role`` here is ``user``, so no admin rights. Its
    own config.yaml says it too, so a damaged registry cannot turn it into an ordinary instance."""
    admin_instance: str = ""
    """Set at load time: the admin instance's name ("" in classic mode or without an admin)."""
    admin_name: str = ""
    """Set at load time: the admin's display name (``person``), e.g. for "That one is for Alex"."""
    person: str = ""
    """Set at load time: this instance's person (registry ``person``, else the name capitalised)."""
    overrides_loaded: str = ""
    """Set at load time: digest of the ``admin.overrides.yaml`` values in effect ("" for none); the ops
    summary compares it with the file to show "restart needed"."""

    @field_validator("color")
    @classmethod
    def _hex(cls, v: str) -> str:
        v = v.strip()
        if v and not re.fullmatch(r"#[0-9a-fA-F]{6}", v):
            raise ValueError("instance.color must be #rrggbb")
        return v


class NoticeConfig(NotificationsConfig):
    """Notifications v2 (per instance): quiet hours, digests and the language of fixed system texts."""

    quiet: str = Field("", pattern=r"^(([01]\d|2[0-3]):[0-5]\d-([01]\d|2[0-3]):[0-5]\d)?$")
    """Quiet window ``"22:00-07:00"`` ("" = off): only safety and approvals get through; the rest is held
    and listed in the briefing's "while you slept" block or in a digest."""
    digests: list[str] = Field(default_factory=list)
    """Digest times (``["12:30", "18:30"]``): low-tier reports and nudges wait for them ([] = no digests)."""
    language: Literal["de", "en"] = "de"
    """Language of titles and buttons (learning content is unaffected)."""


class FastpathIntentsConfig(BaseModel):
    """Per-intent switches of the local fast path."""

    lights: bool = True
    shopping: bool = True
    timers: bool = True
    reminders: bool = True
    stock: bool = True
    calendar: bool = True
    """"Dentist Tuesday 3 pm": a Yes/No confirm card, then the event (needs the calendar)."""
    notes: bool = True
    """"note: buy a gift for Sam #ideas" / "notiere: ...": saved as a local note (needs notes.enabled)."""
    ideas: bool = True
    """"idea: smart plugs for the lamps" / "Idee: ...": saved to this instance's ideas.md."""
    lists: bool = True
    """"add socks to the packing list" / "Socken auf die Packliste": only if that list exists."""

    workouts: bool = True
    """"bench 3x8 @ 60": logged at once with a card and Undo (needs the workouts feature)."""
    settings: bool = True
    """"Sprachausgabe aus", "dark mode on": a settings change with Undo (usersettings/)."""


class FastpathConfig(BaseModel):
    """Local fast path (fastpath/): simple, unambiguous commands ("kitchen light off", "milk on the shopping
    list", "timer 10 minutes") are matched against German/English templates and run without a Claude turn;
    anything unsure goes to Claude unchanged."""

    enabled: bool = True
    intents: FastpathIntentsConfig = Field(default_factory=FastpathIntentsConfig)


class BirthdaysConfig(BaseModel):
    """Birthdays from the phone's contacts (name and birthday only, kept locally) with gift ideas per person
    (birthdays/). A reminder `lead_days` ahead and on the day, at `hour`; nothing leaves this machine.
    Needs the app's Contacts connection."""

    enabled: bool = True
    lead_days: int = Field(7, ge=1, le=60)
    hour: int = Field(9, ge=0, le=23)
    """Local hour from which the daily check runs (quiet hours still apply)."""
    sync_hours: float = Field(24.0, ge=1, le=720)
    """How old the saved birthday list may get before the phone is asked again."""


class FindPhoneConfig(BaseModel):
    """ "Find my phone": make a paired phone ring (findphone/). Needs the app event stream to be open; a phone
    that is offline or unreachable cannot ring, and Jarvis says so."""

    enabled: bool = True
    min_interval_seconds: float = Field(10.0, ge=0, le=600)
    """At most one ring per this many seconds."""
    ack_seconds: float = Field(8.0, ge=1, le=60)
    """How long to wait for the phone to confirm that it is ringing."""
    auto_stop_seconds: int = Field(60, ge=10, le=300)
    """The phone stops ringing by itself after this long."""


class HealthWeeklyConfig(BaseModel):
    """One calm weekly card (steps, sleep, activity vs the previous week; no scores, no streaks), from the
    health archive (health_weekly/). Needs health.enabled."""

    enabled: bool = True
    day: Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun"] = "sun"
    time: str = Field("19:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")


class NotesConfig(BaseModel):
    """Quick notes (#tags, pin) and an optional daily journal line, searchable (notes/). Local only
    (`notes.db`, per instance); Claude sees a note only when you ask about your notes in chat."""

    enabled: bool = True
    journal_enabled: bool = False
    """Ask "one line about today?" once a day at `journal_time` (a nudge: quiet hours and tiers apply)."""
    journal_time: str = Field("21:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    answer_window_hours: float = Field(4.0, ge=0.5, le=24)
    """How long the next plain message counts as the answer."""


class DevbridgeConfig(BaseModel):
    """Developer inbox (devbridge/, admin instance only): hints, tasks and questions between Jarvis and the
    Claude Code dev session in `<workspace>/dev-inbox.jsonl`. Reads and writes that file only."""

    enabled: bool = False


class IdeasConfig(BaseModel):
    """Ideas inbox (ideas/): ideas and wishes for Jarvis or the app go to `<workspace>/ideas.md` of this
    instance (never to PLAN.md or other plan files); the developer session reads the file later."""

    enabled: bool = True
    weekly_line: bool = True
    """Admin only: weekly-review line with the notes other household members added this week."""


class InterestsConfig(BaseModel):
    """Interests (interests/): what you follow (a club, a band, a show ...), kept locally in `interests.db`
    per instance. Sources poll free public APIs with the interest's public name or id only (zero tokens); a
    local score picks at most `max_for_you` items for the morning brief's "For you" block. No push
    notifications."""

    enabled: bool = True
    capture_phrases: bool = True
    """"I like X" / "ich mag X" / "follow X" / "forget X as interest" in chat -> one confirm card (no
    model call)."""
    poll_minutes: int = Field(60, ge=5, le=1440)
    """How often the background loop checks which sources are due (each source has its own interval)."""
    threshold: float = Field(0.5, ge=0.0, le=5.0)
    """Score from which an event is a "For you" candidate (strength x weight x freshness x nearness)."""
    today_threshold: float = Field(0.8, ge=0.0, le=5.0)
    """Score from which a today's event also shows as a My day item in the app."""
    max_for_you: int = Field(3, ge=1, le=6)
    dedupe_days: int = Field(30, ge=1, le=365)
    """An event shown in the brief is not shown again on a later day for this long."""
    fold_football: bool = True
    """The football interests replace the brief's separate Football section (their lines go to "For you")."""
    live_enabled: bool = True
    """Match-day live mode: a My day card (score, minute, last goal) for a followed club's match. No push."""
    live_poll_seconds: int = Field(120, ge=30, le=900)
    live_before_min: int = Field(15, ge=0, le=120)
    """The live card starts this many minutes before kick-off ..."""
    live_after_min: int = Field(120, ge=30, le=360)
    """... and stops this many minutes after it (or at the final whistle)."""
    markets_enabled: bool = True
    """Big stock/crypto moves for `stock` interests (Yahoo quotes, no key); For you only."""
    move_pct_stock: float = Field(5.0, ge=0.5, le=50.0)
    move_pct_crypto: float = Field(8.0, ge=0.5, le=80.0)
    """Daily move (percent, up or down) that counts as big."""
    market_52w: bool = True
    """Also report a new 52-week high or low."""
    learn_enabled: bool = True
    """Nightly local pass over Spotify, notes, mail senders and recurring calendar titles: suggests a new
    interest as a Yes / No / Never card. No model call."""
    learn_max_per_week: int = Field(3, ge=1, le=10)
    small_talk: bool = True
    """Adds at most 3 followed names that fit the message to the prompt (local match, no model call)."""
    tv_country: str = Field("DE", min_length=2, max_length=2)
    """ISO country code for the TV schedule (TVmaze web/broadcast picks)."""


class PaperworkConfig(BaseModel):
    """Paperwork scanner (paperwork/): a scanned letter is read (PDF text layer locally, otherwise one model
    call), confirmed, filed into the library under paperwork/<type>/<year>/ and its deadlines are reminded
    `lead_days` ahead (quiet hours apply). Needs library.enabled."""

    enabled: bool = True
    lead_days: list[int] = Field(default_factory=lambda: [7, 1])
    hour: int = Field(9, ge=0, le=23)
    """Local hour from which the daily reminder check runs."""
    auto_file_confidence: float = Field(0.85, ge=0.5, le=1.0)
    """A scan read with at least this confidence files itself (autonomy kind paperwork.file_scan)."""


class ListsConfig(BaseModel):
    """Named checklists (packing list, films to watch; lists/). Private per instance (`lists.db`); a list can
    be shared with the partner through the `us` share point (`shared.us` in instances.yaml)."""

    enabled: bool = True


class WorkoutsConfig(BaseModel):
    """Gym workout tracking (workouts/): sets, reps and weights per exercise in this instance's own
    ``workouts.db``; chat tools, fast path, phone API, weekly line (docs/workouts.md)."""

    enabled: bool = True
    db: str = "workouts.db"
    """File under data_dir (never shared between instances)."""
    unit: Literal["kg", "lb"] = "kg"
    """Default display unit until the phone sets one (weights are stored in kg)."""
    share_partner: bool = False
    """Default of "share workout summaries with partner" (sessions per week only) until the phone sets it."""
    stale_hours: float = Field(4.0, gt=0)
    """An open workout idle this long is closed at its last set."""
    weekly_line: bool = True
    """Add the training line (sessions, sets, volume, PRs) to the weekly review."""
    briefing_line: bool = True
    """Add "Next up: <type> (last done N days ago)" to the daily briefing when a workout type exists and
    no workout was started today (rotation in list order)."""
    rest_seconds: int = Field(120, ge=0, le=900)
    """Default rest timer on the phone."""


class MealPlanConfig(BaseModel):
    """Weekly dinner plan (mealplan/, R20): proposed from your own recipes (`kitchen.db`), preferring what is
    at home and expiring, fitted to this instance's own calendar (busy evening = quick recipe, booked out =
    eating out). Needs kitchen.enabled. The partner is only asked through messages, never read."""

    enabled: bool = False
    days: int = Field(7, ge=1, le=7)
    """Dinners per week, from Monday (5 = Mon-Fri)."""
    propose_day: Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun"] = "sun"
    propose_time: str = Field("18:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    """When next week's plan is proposed (a card in chat; quiet hours hold it)."""
    leftovers: bool = True
    """One evening uses up the leftovers of the day before (that day is cooked double)."""
    budget_eur: float | None = Field(None, ge=0)
    """Weekly hint: the estimated cost of the missing items (receipt prices) is shown against this."""
    ask_partner: bool = True
    """One-tap "Pasta on Tuesday?" to the partner's Jarvis (messages share point)."""
    partner: str = ""
    """The partner's instance name; empty = the only other member of the messages share point."""
    ask_max: int = Field(2, ge=0, le=7)
    """Partner questions per week at most."""
    quick_max_min: int = Field(30, ge=5, le=240)
    """A recipe counts as quick up to this many minutes (busy evenings get quick ones)."""
    dinner_start: str = Field("18:30", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    dinner_end: str = Field("20:30", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    """An event covering most of this window books the evening out; one running into it makes it busy."""
    busy_after: str = Field("18:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    """An event ending after this time makes the evening busy (quick recipe)."""
    default_cook: Literal["admin", "partner", "together"] = "admin"
    cooks: dict[
        Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun"], Literal["admin", "partner", "together"]
    ] = Field(default_factory=dict)
    """Who usually cooks per weekday (else `default_cook`); editable per day in the app."""
    nudge_time: str = Field("16:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    """The day's cook gets a nudge at this time when something is missing or the recipe takes long."""
    prep_min: int = Field(60, ge=10, le=600)
    """A recipe at least this long counts as "needs prep" for the nudge."""
    min_recipes: int = Field(3, ge=1, le=50)
    """Fewer fitting recipes than this: no plan, a hint to add recipes instead."""


class MailTriageConfig(BaseModel):
    """Mail triage for the app's Post tab (mail_triage/): new mail sorted locally from headers into needs
    reply / info / bulk (no model). Uses the mail_listener account (config.yaml or the app link). Bodies stay
    on the mail server; Claude sees one mail, redacted, only when it is opened for a summary or a draft."""

    enabled: bool = True
    """Active only when a mail account exists."""
    folders: list[str] = Field(default_factory=list)
    """Folders to sort; empty = all folders except trash, spam, drafts, sent and archive."""
    poll_minutes: float = 5
    initial_per_folder: int = 30
    """First run: at most this many of the newest mails per folder."""
    keep_days: int = 30
    """Sorted entries older than this are dropped from the tab (the mail itself stays)."""
    summaries: bool = True
    """Summarise a mail when it is opened (one redacted Claude call)."""
    unsubscribe: bool = True
    """Offer the unsubscribe helper for bulk mail with a List-Unsubscribe header."""
    mark_read_on_archive: bool = True
    archive_folders: list[str] = Field(
        default_factory=lambda: ["Archive", "Archiv", "[Gmail]/All Mail", "INBOX.Archive", "INBOX/Archive"]
    )
    """First existing folder is the archive target."""
    sent_folders: list[str] = Field(
        default_factory=lambda: [
            "Sent",
            "Gesendet",
            "Sent Items",
            "Sent Messages",
            "[Gmail]/Sent Mail",
            "INBOX.Sent",
        ]  # fmt: skip
    )
    """Recipients of your sent mail count as known senders (stored hashed)."""
    addresses: list[str] = Field(default_factory=list)
    """Your own addresses (besides the login name), for the "addressed to me" rule."""
    known_senders: list[str] = Field(default_factory=list)
    """Extra addresses or domains (`@example.org`) always sorted as needs reply."""
    redact_names: list[str] = Field(default_factory=list)
    """Names always replaced before a mail goes to Claude (your own, family)."""
    contacts_known: bool = True
    """Senders found in the phone's contacts (Contacts connection) count as known: sorted as needs reply,
    never as ad words. Asked from the phone, kept locally as hashes."""
    contacts_refresh_hours: float = 24
    """How often the contacts are asked for again (retried every poll while the phone is unreachable)."""
    on_new_mail: bool = True
    """Sort right when the IMAP IDLE listener (mail_listener) sees new mail, not only every `poll_minutes`."""


class TravelAutoConfig(BaseModel):
    """Calendar and travel automations (travel_auto/): travel blocks before located events, a morning commute
    check, trip prep (packing list + todos) and birthday gift prep. Each is an autonomy kind
    (``travel.block``, ``travel.commute_check``, ``travel.trip_prep``, ``birthdays.gift_prep``); its level is
    set in ``autonomy.levels`` ("off" = does nothing)."""

    enabled: bool = True
    check_minutes: int = Field(10, ge=1, le=240)
    travel_lookahead_hours: int = Field(48, ge=1, le=168)
    """Own events starting within this many hours get a "Travel" block."""
    travel_buffer_min: int = Field(5, ge=0, le=60)
    travel_min_minutes: int = Field(10, ge=1, le=120)
    """No block for trips shorter than this."""
    commute_leave: str = "07:30"
    """Your usual leave time on workdays (HH:MM); the check runs `commute_lead_min` before it."""
    commute_lead_min: int = Field(60, ge=10, le=240)
    commute_delay_min: int = Field(10, ge=3, le=120)
    """Traffic or train delay (minutes) that counts as "something is off"."""
    trip_lead_days: int = Field(3, ge=1, le=14)
    packing_template: list[str] = Field(
        default_factory=lambda: [
            "ID / passport", "Tickets and bookings", "Phone charger", "Toiletries", "Medication",
            "Underwear and socks", "Clothes for each day", "Wallet and cards",
        ]
    )  # fmt: skip
    birthday_lead_days: int = Field(10, ge=2, le=60)
    gift_ideas: int = Field(3, ge=1, le=6)

    @field_validator("commute_leave")
    @classmethod
    def _leave(cls, v: str) -> str:
        return _hhmm(v)


class MailAutoConfig(BaseModel):
    """Mail automations (mail_auto/, needs mail_triage): deliveries on My day, appointment -> calendar draft,
    invoice -> paperwork + pay-by todo, folder rules learned from your moves, unsubscribe from ignored
    newsletters, reply drafts. Each is an autonomy kind (``mail.*``); its level is set in ``autonomy.levels``.
    Parsing is local; only an appointment no local rule can read goes to the model (redacted, one call)."""

    enabled: bool = True
    appointment_model: bool = True
    """An appointment mail the local parser can't read: one redacted model call (False: skip it)."""
    rule_after_moves: int = Field(3, ge=2, le=50)
    """Propose a folder rule after you moved this many mails from one sender to the same folder."""
    newsletter_weeks: int = Field(4, ge=1, le=52)
    """Propose unsubscribing from a newsletter none of whose issues you opened for this many weeks (the
    triage keeps entries for `mail_triage.keep_days`, so keep this below that)."""
    newsletter_min_issues: int = Field(3, ge=2, le=50)
    check_hours: float = Field(12, gt=0)
    """How often the newsletter check runs."""


class UserSettingsConfig(BaseModel):
    """Settings from chat (usersettings/): settings_get / settings_set / settings_where and the fast path
    ("Sprachausgabe aus", "dark mode on"); allow-list and tiers in usersettings/catalog.py."""

    enabled: bool = True


class ContractsConfig(BaseModel):
    """Subscriptions and contracts (contracts/): what you pay regularly, with notice deadlines. Suggestions
    come from recurring expenses and contract letters, always behind a confirm card. Reminders go out
    `lead_days` before the last day to give notice (quiet hours and tiers apply)."""

    enabled: bool = True
    lead_days: list[int] = Field(default_factory=lambda: [30, 7])
    hour: int = Field(9, ge=0, le=23)
    """Local hour from which the daily reminder check runs."""
    min_expense_count: int = Field(3, ge=2, le=12)
    """A recurring expense is suggested after this many equal-looking charges."""


class ClaudeLoginConfig(BaseModel):
    """Claude login from the app (claude_login/, admin only): status check of the CLI's subscription login,
    a "Claude login needed" notice, and the URL + code login (or a pasted `claude setup-token` token)."""

    enabled: bool = True
    check_delay_seconds: int = 45
    """First check after start (the start check)."""
    check_hours: float = 6
    """Re-check this often; an auth error in a reply re-checks at once."""
    flow_timeout_minutes: int = 10
    """A started login waits this long for the code, then is cancelled."""
    test_call: bool = True
    """After a login: one tiny `claude -p` call to prove it works (uses the subscription, a few tokens)."""


class UpdateCanaryConfig(BaseModel):
    """Update canary: weekly, in a git worktree with its own venv, `uv lock --upgrade` + sync + tests + lint;
    one report card offers Apply / Skip. Never auto-applies or pushes (docs/update-canary.md). Admin only."""

    enabled: bool = False
    day: Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun"] = "sun"
    """Weekday of the run. Default Sunday 06:00 = the end of Saturday night, after the night shift."""
    time: str = Field("06:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    repo: Path | None = None
    """Git repo to work on (default: the config directory)."""
    base_branch: str = "main"
    worktrees_dir: Path = Path("~/.cache/personal-claude-assistant/update-canary")
    max_minutes: int = Field(60, ge=5)
    """Runtime cap for the whole run; a step that would exceed it is cut off and the run counts as failed."""
    keep_days: int = Field(7, ge=1)
    """Worktrees and `deps/<date>` branches older than this are removed."""
    lock_command: list[str] = Field(default_factory=lambda: ["uv", "lock", "--upgrade"])
    sync_command: list[str] = Field(default_factory=lambda: ["uv", "sync"])
    test_command: list[str] = Field(default_factory=lambda: ["uv", "run", "pytest", "-q"])
    lint_command: list[str] = Field(default_factory=lambda: ["uv", "run", "ruff", "check", "."])
    gradle_command: list[str] = Field(default_factory=list)
    """Optional report-only check of outdated Android dependencies (run in `android/`; empty = off)."""
    security_hours: float = Field(24.0, ge=0)
    """Out-of-schedule check (autonomy kind update_canary.security_update): every this many hours the locked
    dependencies are looked up in the OSV database (names + versions only); a vulnerability with a fix runs
    the canary at once and the result comes as an ask card. 0 = off."""
    poll_seconds: float = Field(60.0, ge=0.05)


class OverviewConfig(BaseModel):
    """On/off overview in chat (overview/): `/status all`, tool overview_get, automation_set_level."""

    enabled: bool = True


class AutonomyConfig(BaseModel):
    """What Jarvis may do on its own (core/autonomy.py, docs/plugins.md): action kinds with a level each
    (off | ask | tell | silent). Levels set here lower a kind freely; raising stops at the kind's cap, and
    the hard-never list (pay, delete data, read the partner's data; outside mail needs an approval) can't be
    raised at all. The admin console's overlay may set ``autonomy.levels`` / ``autonomy.kill_switch``."""

    enabled: bool = True
    kill_switch: bool = False
    """Pause every automatic action (asks still queue)."""
    levels: dict[str, Literal["off", "ask", "tell", "silent"]] = Field(default_factory=dict)
    """Kind name (or glob like ``kitchen.*``) -> level."""
    budget_pct: float = Field(90.0, ge=1, le=100)
    """Defer non-urgent background model work while the 5-hour window is used at least this much (A32)."""
    feed_limit: int = Field(50, ge=1, le=500)


class PlugDeviceConfig(BaseModel):
    name: str
    host: str
    """Hostname/IP on the LAN (no scheme)."""
    gen: Literal[1, 2, 3] | None = None
    """Shelly generation; null = auto-detect (Gen2+/Gen3 RPC first, Gen1 fallback)."""
    user_env: str = ""
    """NAME of the env var holding the auth user (never the user itself)."""
    password_env: str = ""
    """NAME of the env var holding the password; empty = no auth."""
    critical: bool = False
    """Fridge/freezer etc.: switching off needs an explicit confirm."""
    light: bool = False
    """A lamp or decoration: counts as a light ("all lights off", GET /home extra_lights)."""
    aliases: list[str] = Field(default_factory=list)
    provider: Literal["shelly", "http_ir"] = "shelly"
    """`http_ir`: an IR/RF blaster behind an HTTP endpoint (Tasmota IRsend, Broadlink REST bridge, ...);
    no state feedback, so the state is tracked optimistically."""
    commands: dict[str, str | dict[str, Any]] = Field(default_factory=dict)
    """http_ir only: keys on/off/toggle -> "/path?query" (GET) or {method, path, json}."""


class PlugRuleConfig(BaseModel):
    """Plug power drives lights: the device behind `plug` going off/on switches `lights` (edge-triggered)."""

    plug: str
    lights: str  # anything light_set resolves: light, room, zone or alias group
    on_above_w: float = Field(8.0, ge=0)
    off_below_w: float = Field(3.0, ge=0)
    off_delay_seconds: float = Field(30.0, ge=0)
    on_delay_seconds: float = Field(0.0, ge=0)
    enabled: bool = True

    @model_validator(mode="after")
    def _band(self) -> PlugRuleConfig:
        if self.off_below_w > self.on_above_w:
            raise ValueError("plugs.rules: off_below_w must be <= on_above_w")
        return self


class PlugAlertConfig(BaseModel):
    """Generic appliance alert on one plug's power (edge-triggered, off until `enabled: true`).

    cycle_done: power >= start_above_w for start_minutes, then <= done_below_w for done_minutes ->
    "done" notice (washer, dryer, dishwasher). still_on: power >= above_w for `minutes` while everyone
    is away -> ask notice."""

    plug: str
    kind: Literal["cycle_done", "still_on"] = "cycle_done"
    enabled: bool = False
    label: str = ""  # shown in the notice; default = the plug name
    start_above_w: float = Field(20.0, ge=0)
    start_minutes: float = Field(2.0, ge=0)
    done_below_w: float = Field(4.0, ge=0)
    done_minutes: float = Field(3.0, ge=0)
    above_w: float = Field(20.0, ge=0)  # still_on
    minutes: float = Field(10.0, ge=0)  # still_on

    @model_validator(mode="after")
    def _band(self) -> PlugAlertConfig:
        if self.done_below_w > self.start_above_w:
            raise ValueError("plugs.alerts: done_below_w must be <= start_above_w")
        return self


class PlugsConfig(BaseModel):
    """Shelly smart plugs, local HTTP API: tools plug_status / plug_set, `/plug`, GET/POST /api/v1/plugs."""

    enabled: bool = False
    devices: list[PlugDeviceConfig] = Field(default_factory=list)
    timeout_seconds: float = Field(4.0, gt=0, le=30)
    readings_interval_seconds: int = Field(60, ge=0)  # poll + store every reading in plugs.db; 0 = off
    rules: list[PlugRuleConfig] = Field(default_factory=list)  # plug power drives lights (needs smarthome)
    rules_poll_seconds: float = Field(1.0, ge=0.5, le=30)  # how often the rules' plugs are checked
    rules_push: bool = True  # Gen2+/Gen3: websocket push for the rules' plugs, polling relaxed meanwhile
    alerts: list[PlugAlertConfig] = Field(default_factory=list)  # appliance alerts (cycle done, still on)
    weekly_line: bool = True  # kWh per plug in the weekly review


class PartyHueConfig(BaseModel):
    """Hue lamps that join the party: they glide from one strong colour to the next, never flash."""

    lights: list[str] = Field(default_factory=list, max_length=8)
    """Names of colour lamps, rooms or light groups, exactly as Jarvis knows them; empty = no lamps."""
    step_seconds: float = Field(2.5, ge=2, le=10)
    """A new colour every so many seconds (2 at least: no strobe)."""
    transition_seconds: float = Field(2.3, ge=1, le=10)
    """How long the glide takes; never longer than a step."""


class PartyConfig(BaseModel):
    """`party`: "party party" (kiosk, app, any chat) makes the named plugs blink for a moment, then puts them
    back (party/). The pace of the plugs, the 60 seconds and the parties per hour are limits in the code."""

    enabled: bool = False
    # Only plugs named here blink. Never name one with a lamp that has a heating bulb (halogen, projector), a
    # TV, a computer or anything with a motor (fridge, fan, pump): switching these every second breaks them.
    # LED decoration such as a Christmas tree is fine.
    plugs: list[str] = Field(default_factory=list, max_length=4)
    seconds: float = Field(15, ge=3, le=60)
    phrases: list[str] = Field(default_factory=lambda: ["party party"], min_length=1, max_length=10)
    """What starts it; the whole message must be the phrase. "party" also matches as "Partei", "parti"..."""
    hue: PartyHueConfig = Field(default_factory=PartyHueConfig)

    @field_validator("phrases")
    @classmethod
    def _phrases(cls, v: list[str]) -> list[str]:
        if any(not re.search(r"\w", p) or len(p) > 60 for p in v):
            raise ValueError("party.phrases: each phrase needs a word and at most 60 characters")
        return v


class GuestWifiConfig(BaseModel):
    """`kiosk.guest_wifi`: the guest network shown as a QR code on the kiosk (`GET /api/v1/kiosk/wifi`).
    `source: current` reads the Wi-Fi the host is connected to right now from NetworkManager (no ssid/password
    needed); `source: config` (default) uses the fixed values below. Use a GUEST network only: the kiosk is a
    shared display."""

    source: Literal["config", "current"] = "config"
    ssid: str = ""
    password: str = ""
    security: Literal["WPA", "WEP", "nopass"] = "WPA"
    hidden: bool = False

    @model_validator(mode="after")
    def _check(self) -> GuestWifiConfig:
        if self.source == "current":
            return self
        if not 1 <= len(self.ssid) <= 32:
            raise ValueError("kiosk.guest_wifi.ssid must be 1-32 characters")
        if self.security == "nopass":
            if self.password:
                raise ValueError("kiosk.guest_wifi.password must be empty for security: nopass")
        elif self.security == "WPA" and not 8 <= len(self.password) <= 63:
            raise ValueError("kiosk.guest_wifi.password must be 8-63 characters for WPA")
        elif not self.password:
            raise ValueError("kiosk.guest_wifi.password is required for WEP")
        return self


class WakeWordConfig(BaseModel):
    """Local "Hey Jarvis" wake word for the kiosk (`kiosk/wake.py`, openWakeWord, `uv sync --extra wake`).
    Linux only, the microphone of the machine the server runs on; off by default."""

    enabled: bool = False
    model: str = "hey_jarvis"
    """A pretrained model name (`hey_jarvis`, ...) or a path to a custom `.onnx` model."""
    threshold: float = Field(default=0.5, ge=0.1, le=0.99)
    cooldown_seconds: float = Field(default=8.0, ge=0.0, le=3600.0)
    command: list[str] = Field(
        default_factory=lambda: ["pw-record", "--rate", "16000", "--channels", "1", "--format", "s16", "-"]
    )
    """Capture argv (no shell): must write raw 16 kHz mono s16le to stdout. Fallback:
    `parec --rate=16000 --channels=1 --format=s16le`."""
    min_consecutive: int = Field(default=1, ge=1, le=20)
    """Frames (80 ms each) in a row above the threshold before it fires."""

    @field_validator("command")
    @classmethod
    def _command(cls, v: list[str]) -> list[str]:
        if not v or not all(isinstance(a, str) and a.strip() for a in v):
            raise ValueError("kiosk.wake_word.command must be a non-empty argv list (no shell)")
        return v

    @field_validator("model")
    @classmethod
    def _model(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("kiosk.wake_word.model must not be empty")
        if "/" in v or "\\" in v or v.endswith(".onnx"):
            if not v.endswith(".onnx"):
                raise ValueError("kiosk.wake_word.model: a path must end in .onnx")
        elif not re.fullmatch(r"[A-Za-z0-9_.-]+", v):
            raise ValueError("kiosk.wake_word.model: a model name (letters, digits, _ - .) or a .onnx path")
        return v


class KioskConfig(BaseModel):
    """Kiosk page host (docs/kiosk.md). `display_control`: let a kiosk token set the host screen brightness
    (`GET/POST /api/v1/kiosk/display`, KDE PowerDevil over the session D-Bus; Linux only, off by default)."""

    display_control: bool = False
    auto_pair_local: bool = False
    """Self-healing pairing: a kiosk page opened on the server's own machine (loopback peer, loopback Host, no
    proxy headers) may fetch a kiosk token without a code (`POST /api/v1/kiosk/pair/local`).
    Off by default."""
    wake_word: WakeWordConfig = Field(default_factory=WakeWordConfig)
    guest_wifi: GuestWifiConfig | None = None
    """Optional guest network for the Settings QR; absent = feature off. The password is masked in the
    diagnostics bundle (key name `password`)."""


class Settings(BaseModel):
    channels: ChannelsConfig = Field(default_factory=ChannelsConfig)
    notify: NotifyConfig = Field(default_factory=NotifyConfig)
    agent: AgentConfig = Field(default_factory=AgentConfig)
    plugins: dict[str, dict[str, Any]] = Field(default_factory=dict)
    delegation: DelegationConfig = Field(default_factory=DelegationConfig)
    reminders: RemindersConfig = Field(default_factory=RemindersConfig)
    dashboard: DashboardConfig = Field(default_factory=DashboardConfig)
    desktop: DesktopConfig = Field(default_factory=DesktopConfig)
    discord_board: DiscordBoardConfig = Field(default_factory=DiscordBoardConfig)
    notifications: NoticeConfig = Field(default_factory=NoticeConfig)
    routines: RoutinesConfig = Field(default_factory=RoutinesConfig)
    credits: CreditsConfig = Field(default_factory=CreditsConfig)
    calendar: CalendarConfig = Field(default_factory=CalendarConfig)
    connections: ConnectionsConfig = Field(default_factory=ConnectionsConfig)
    health: HealthConfig = Field(default_factory=HealthConfig)
    context: ContextConfig = Field(default_factory=ContextConfig)
    doctor: DoctorConfig = Field(default_factory=DoctorConfig)
    media: MediaConfig = Field(default_factory=MediaConfig)
    tts: TtsConfig = Field(default_factory=TtsConfig)
    library: LibraryConfig = Field(default_factory=LibraryConfig)
    files: FilesConfig = Field(default_factory=FilesConfig)
    mail_listener: MailListenerConfig = Field(default_factory=MailListenerConfig)
    logging: LoggingConfig = Field(default_factory=LoggingConfig)
    debugger: DebuggerConfig = Field(default_factory=DebuggerConfig)
    warnings: WarningsConfig = Field(default_factory=WarningsConfig)
    transit: TransitConfig = Field(default_factory=TransitConfig)
    driving: DrivingConfig = Field(default_factory=DrivingConfig)
    commute: CommuteConfig = Field(default_factory=CommuteConfig)
    location: LocationConfig = Field(default_factory=LocationConfig)
    parking: ParkingConfig = Field(default_factory=ParkingConfig)
    spotify: SpotifyConfig = Field(default_factory=SpotifyConfig)
    jokes: JokesConfig = Field(default_factory=JokesConfig)
    nightshift: NightShiftConfig = Field(default_factory=NightShiftConfig)
    security: SecurityCheckConfig = Field(default_factory=SecurityCheckConfig)
    feedback: FeedbackConfig = Field(default_factory=FeedbackConfig)
    backup: BackupConfig = Field(default_factory=BackupConfig)
    power: PowerConfig = Field(default_factory=PowerConfig)
    us: UsConfig = Field(default_factory=UsConfig)
    expenses: ExpensesConfig = Field(default_factory=ExpensesConfig)
    lidl: LidlConfig = Field(default_factory=LidlConfig)
    capture: CaptureConfig = Field(default_factory=CaptureConfig)
    memo: MemoConfig = Field(default_factory=MemoConfig)
    learned: LearnedConfig = Field(default_factory=LearnedConfig)
    birthdays: BirthdaysConfig = Field(default_factory=BirthdaysConfig)
    findphone: FindPhoneConfig = Field(default_factory=FindPhoneConfig)
    health_weekly: HealthWeeklyConfig = Field(default_factory=HealthWeeklyConfig)
    notes: NotesConfig = Field(default_factory=NotesConfig)
    ideas: IdeasConfig = Field(default_factory=IdeasConfig)
    devbridge: DevbridgeConfig = Field(default_factory=DevbridgeConfig)
    interests: InterestsConfig = Field(default_factory=InterestsConfig)
    care: CareConfig = Field(default_factory=CareConfig)
    checkups: CheckupsConfig = Field(default_factory=CheckupsConfig)
    device_actions: DeviceActionsConfig = Field(default_factory=DeviceActionsConfig)
    learning: LearningConfig = Field(default_factory=LearningConfig)
    connectivity: ConnectivityConfig = Field(default_factory=ConnectivityConfig)
    regression: RegressionConfig = Field(default_factory=RegressionConfig)
    app: AppConfig = Field(default_factory=AppConfig)
    smarthome: SmarthomeConfig = Field(default_factory=SmarthomeConfig)
    plugs: PlugsConfig = Field(default_factory=PlugsConfig)
    party: PartyConfig = Field(default_factory=PartyConfig)
    kiosk: KioskConfig = Field(default_factory=KioskConfig)
    kitchen: KitchenConfig = Field(default_factory=KitchenConfig)
    messages: MessagesConfig = Field(default_factory=MessagesConfig)
    instance: InstanceConfig = Field(default_factory=InstanceConfig)
    admin_console: AdminConsoleConfig = Field(default_factory=AdminConsoleConfig)
    fastpath: FastpathConfig = Field(default_factory=FastpathConfig)
    paperwork: PaperworkConfig = Field(default_factory=PaperworkConfig)
    lists: ListsConfig = Field(default_factory=ListsConfig)
    workouts: WorkoutsConfig = Field(default_factory=WorkoutsConfig)
    mealplan: MealPlanConfig = Field(default_factory=MealPlanConfig)
    mail_triage: MailTriageConfig = Field(default_factory=MailTriageConfig)
    mail_auto: MailAutoConfig = Field(default_factory=MailAutoConfig)
    travel_auto: TravelAutoConfig = Field(default_factory=TravelAutoConfig)
    usersettings: UserSettingsConfig = Field(default_factory=UserSettingsConfig)
    contracts: ContractsConfig = Field(default_factory=ContractsConfig)
    claude_login: ClaudeLoginConfig = Field(default_factory=ClaudeLoginConfig)
    update_canary: UpdateCanaryConfig = Field(default_factory=UpdateCanaryConfig)
    autonomy: AutonomyConfig = Field(default_factory=AutonomyConfig)
    overview: OverviewConfig = Field(default_factory=OverviewConfig)

    secrets: SecretsConfig = Field(default_factory=SecretsConfig)

    base_dir: Path = Path(".")
    data_dir: Path = Path("data")
    discord_token: str | None = None


def load_settings(config_path: str | Path = "config.yaml") -> Settings:
    from .instances.home import active_home
    from .instances.home import base_dir as home_dir

    config_path = Path(config_path).expanduser()
    if not config_path.is_absolute():
        config_path = home_dir() / config_path  # JARVIS_HOME, else the working directory
    config_path = config_path.resolve()
    base_dir = config_path.parent
    load_dotenv(base_dir / ".env")
    # An empty key in .env would override the Claude Code login with an invalid one.
    if os.environ.get("ANTHROPIC_API_KEY", None) == "":
        del os.environ["ANTHROPIC_API_KEY"]

    if not config_path.exists():
        raise FileNotFoundError(
            f"{config_path} not found. Copy config.example.yaml to config.yaml and fill it in."
        )
    raw = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
    household = _is_household(raw, base_dir.name if active_home() == base_dir else None)
    settings, applied = _with_overrides(raw, base_dir, household=household)

    settings.base_dir = base_dir
    _apply_instance(settings, raw, managed=active_home() == base_dir)
    settings.instance.overrides_loaded = applied
    if bind := os.environ.get("JARVIS_BIND_HOST"):  # the Docker image listens on all container interfaces
        settings.dashboard.host = bind
    ws = settings.agent.workspace.expanduser()
    settings.agent.workspace = ws if ws.is_absolute() else (base_dir / ws).resolve()
    dd = settings.data_dir.expanduser()
    settings.data_dir = dd if dd.is_absolute() else (base_dir / dd).resolve()
    from .util import secrets as _secrets

    _secrets.configure(settings.secrets.backend, settings.data_dir / _secrets.FILE_NAME)
    from .connections.home import apply_home_override

    apply_home_override(settings)  # "Set home here" from the app (data/home.json) wins over config
    lib = (settings.library.dir or settings.data_dir / "library").expanduser()
    settings.library.dir = lib if lib.is_absolute() else (base_dir / lib).resolve()
    ld = settings.logging.dir.expanduser()
    settings.logging.dir = ld if ld.is_absolute() else (base_dir / ld).resolve()
    reg = settings.delegation.registry.expanduser()
    settings.delegation.registry = reg if reg.is_absolute() else (base_dir / reg).resolve()
    settings.debugger.worktrees_dir = settings.debugger.worktrees_dir.expanduser()
    if (repo := settings.debugger.repo) is not None:
        repo = repo.expanduser()
        settings.debugger.repo = repo if repo.is_absolute() else (base_dir / repo).resolve()
    cd = (settings.calendar.credentials_dir or settings.data_dir / "google").expanduser()
    settings.calendar.credentials_dir = cd if cd.is_absolute() else (base_dir / cd).resolve()
    ml = settings.mail_listener
    for attr in ("rules_file", "log_file"):
        if (p := getattr(ml, attr)) is not None:
            p = p.expanduser()
            setattr(ml, attr, p if p.is_absolute() else (base_dir / p).resolve())
    _apply_shared(settings)
    child_env.register(child_env.configured_names(settings))
    settings.discord_token = os.environ.get("DISCORD_TOKEN")
    return settings


def _is_household(raw: dict[str, Any], name: str | None) -> bool:
    """By the registry (``name`` = the managed instance) or by its own config.yaml."""
    if (raw.get("instance") or {}).get("household") is True:
        return True
    if name is None:
        return False
    from .instances.registry import find

    try:
        entry = find(name)
    except Exception:  # noqa: BLE001 - a broken registry must not stop the instance
        entry = None
    return entry is not None and entry.household


def _with_overrides(raw: dict[str, Any], base_dir: Path, *, household: bool = False) -> tuple[Settings, str]:
    """config.yaml with the admin console's ``admin.overrides.yaml`` merged in (instances/overrides.py);
    an overlay that does not validate is ignored (logged) so it can never keep an instance from starting.
    Returns the settings and the digest of the overrides that were applied ("" for none). A household
    instance gets its fixed profile on top (instances/household.py), so neither file can add to it."""
    from .instances import overrides

    def build(values: dict[str, Any]) -> Settings:
        if not household:
            return Settings.model_validate(values)
        from .instances.household import profile

        out = Settings.model_validate(profile(values, Settings.model_fields))
        out.instance.household = True
        return out

    values = overrides.load(base_dir)
    if values:
        try:
            return build(overrides.merge(raw, values)), overrides.digest(values)
        except ValidationError as e:
            logging.getLogger(__name__).warning("admin.overrides.yaml ignored: %s", e)
    return build(raw), ""


def _apply_shared(settings: Settings) -> None:
    """Kitchen db and Hue credentials: absolute; under ``<root>/shared/<feature>/`` for a managed instance
    that is a member of that share point (``instances.yaml`` ``shared:``), else under data_dir. The messages
    db is set only for a member (else None: feature off). An ``ideas`` member's guard also allows the shared
    ideas file."""
    shared: dict[str, Path | None] = {"kitchen": None, "home": None, "messages": None, "ideas": None}
    if settings.instance.managed:
        from .instances.shared import shared_dir

        shared = {f: shared_dir(f, settings.base_dir.name) for f in shared}
    kc, hue = settings.kitchen, settings.smarthome.hue
    db = kc.db.expanduser()
    kc.db = db if db.is_absolute() else (shared["kitchen"] or settings.data_dir) / db
    cred = hue.credentials.expanduser()
    hue.credentials = cred if cred.is_absolute() else (shared["home"] or settings.data_dir) / cred
    settings.messages.db = shared["messages"] / "messages.db" if shared["messages"] else None
    ag = settings.agent
    extra = (e.expanduser() for e in ag.extra_paths)
    ag.extra_paths = [p if p.is_absolute() else settings.base_dir / p for p in extra]
    if shared["ideas"] and (ideas := shared["ideas"] / "ideas.md") not in ag.extra_paths:
        ag.extra_paths.append(ideas)  # workspace/plans/ideas.md is a symlink to it


def _apply_role(inst: InstanceConfig, entry: Any, name: str) -> None:
    """Role, admin and person from ``instances.yaml`` (the registry is the single source of truth)."""
    from .instances.registry import admin_instance, role_of

    try:
        inst.role = "user" if inst.household else role_of(name)  # type: ignore[assignment]
        admin = admin_instance()
    except Exception:  # noqa: BLE001 - a broken registry must not stop the instance
        return
    if admin is not None:
        inst.admin_instance, inst.admin_name = admin.name, admin.display_name
    if entry is not None:
        inst.person = entry.display_name


def _apply_instance(settings: Settings, raw: dict[str, Any], *, managed: bool) -> None:
    """Instance name/colour, and per-instance defaults (port and colour from instances.yaml, launchd
    label, log paths, serve port) for a managed instance; explicit config.yaml values win, except the
    registry port, which is the single source of truth."""
    from .instances.home import label, log_file

    inst = settings.instance
    inst.managed = managed
    inst.name = inst.name or settings.base_dir.name
    # classic mode; a managed instance takes its role from the registry
    inst.role = "user" if inst.household else "admin"
    inst.person = inst.person or inst.name.capitalize()
    if (fl := settings.library.finder_link) is not None and "{instance}" in str(fl):
        settings.library.finder_link = Path(str(fl).replace("{instance}", inst.name))
    given = {k: set((raw.get(k) or {}).keys()) for k in ("dashboard", "doctor", "logging", "debugger")}
    if managed:
        from .instances.registry import find

        try:
            entry = find(settings.base_dir.name)
        except Exception:  # noqa: BLE001 - a broken registry must not stop the instance
            entry = None
        if entry is not None:
            settings.dashboard.port = entry.port
            inst.color = inst.color or entry.color
        _apply_role(inst, entry, settings.base_dir.name)
        if "log_files" not in given["doctor"]:
            settings.doctor.log_files = [log_file(inst.name)]
        if "dir" not in given["logging"]:
            settings.logging.dir = log_root() / f"personal-claude-assistant-{inst.name}"
        if "worktrees_dir" not in given["debugger"]:
            settings.debugger.worktrees_dir = settings.debugger.worktrees_dir / inst.name
        code_repo = Path(__file__).resolve().parents[2]
        if settings.debugger.repo is None and (code_repo / ".git").exists():
            settings.debugger.repo = code_repo  # the instance folder is not the git repo
        cc = settings.connectivity
        if cc.serve_https_port is None and settings.dashboard.port != 8787:
            cc.serve_https_port = settings.dashboard.port
    if not settings.debugger.service_label:
        settings.debugger.service_label = label(inst.name if managed else None)
