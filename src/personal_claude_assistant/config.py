"""Settings: config.yaml (structure) + .env (secrets)."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Literal

import yaml
from dotenv import load_dotenv
from pydantic import BaseModel, Field, field_validator

DEFAULT_PROMPT_FILES = ["IDENTITY.md", "SOUL.md", "USER.md", "AGENTS.md", "TOOLS.md", "MEMORY.md"]


class DiscordConfig(BaseModel):
    enabled: bool = True
    allowed_users: list[int] = Field(default_factory=list)
    """Discord user IDs allowed to talk to the bot. Empty = nobody (fail closed)."""
    main_channel: int | list[int] | None = None
    """Server channel ID(s) where the bot answers every message. Elsewhere it only answers when @mentioned."""

    @property
    def main_channels(self) -> set[int]:
        if self.main_channel is None:
            return set()
        if isinstance(self.main_channel, int):
            return {self.main_channel}
        return set(self.main_channel)


class ChannelsConfig(BaseModel):
    discord: DiscordConfig = Field(default_factory=DiscordConfig)


class WebConfig(BaseModel):
    enabled: bool = True
    search_backend: Literal["ddgs", "brave", "searxng"] = "ddgs"
    searxng_url: str | None = None
    fetch_max_chars: int = 4000


class AgentConfig(BaseModel):
    model: str | None = None
    """Claude model ID. None = Claude Code's default."""
    workspace: Path = Path("workspace")
    builtin_tools: list[str] = Field(default_factory=list)
    web: WebConfig = Field(default_factory=WebConfig)
    prompt_files: list[str] = Field(default_factory=lambda: list(DEFAULT_PROMPT_FILES))
    models: dict[str, str] = Field(
        default_factory=lambda: {"haiku": "claude-haiku-5-5", "sonnet": "claude-sonnet-5-5"}
    )
    """Aliases usable with /model."""
    daily_reset_hour: int | None = 4
    """Local hour after which an older session is summarized and restarted. None disables."""
    recent_notes_days: int = 2
    summary_min_turns: int = 3
    """Conversations shorter than this are reset without a summary call."""
    """Daily notes of today and the previous days are included in the system prompt."""
    max_turns: int = 10
    max_budget_usd_per_message: float | None = 1.0
    timeout_seconds: float = 600


class DelegationConfig(BaseModel):
    enabled: bool = False
    registry: Path = Path("agents.yaml")
    """Agent registry file; relative paths resolve against the config directory."""
    max_concurrent: int = 2
    default_max_turns: int = 40
    default_max_budget_usd: float = 1.0
    daily_budget_usd: float = 5.0
    default_action: Literal["allow", "confirm", "deny"] = "confirm"
    """Tool calls matching no agent rule."""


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


class DashboardConfig(BaseModel):
    enabled: bool = True
    host: str = "127.0.0.1"
    port: int = 8787
    plan_usage_file: Path = Field(Path("~/.claude/plan-usage.json"), validate_default=True)
    """Written by scripts/statusline.py; account-wide plan usage."""

    @field_validator("plan_usage_file")
    @classmethod
    def _expand(cls, v: Path) -> Path:
        return v.expanduser()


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


class NotificationsConfig(BaseModel):
    vapid_subject: str = "mailto:admin@localhost"
    """Contact URI sent to push services with each message (mailto: or https:)."""
    push_kinds: list[str] = Field(
        default_factory=lambda: ["reminder", "plan_alert", "task_finished", "task_question", "approval"]
    )


class Settings(BaseModel):
    channels: ChannelsConfig = Field(default_factory=ChannelsConfig)
    agent: AgentConfig = Field(default_factory=AgentConfig)
    plugins: dict[str, dict[str, Any]] = Field(default_factory=dict)
    mcp_servers: dict[str, dict[str, Any]] = Field(default_factory=dict)
    delegation: DelegationConfig = Field(default_factory=DelegationConfig)
    reminders: RemindersConfig = Field(default_factory=RemindersConfig)
    dashboard: DashboardConfig = Field(default_factory=DashboardConfig)
    discord_board: DiscordBoardConfig = Field(default_factory=DiscordBoardConfig)
    notifications: NotificationsConfig = Field(default_factory=NotificationsConfig)

    base_dir: Path = Path(".")
    data_dir: Path = Path("data")
    discord_token: str | None = None


def load_settings(config_path: str | Path = "config.yaml") -> Settings:
    config_path = Path(config_path).expanduser().resolve()
    base_dir = config_path.parent
    load_dotenv(base_dir / ".env")
    # An empty key in .env would override the Claude Code login with an invalid one.
    if os.environ.get("ANTHROPIC_API_KEY", None) == "":
        del os.environ["ANTHROPIC_API_KEY"]

    if not config_path.exists():
        raise FileNotFoundError(
            f"{config_path} not found. Copy config.example.yaml to config.yaml and fill it in."
        )
    raw = yaml.safe_load(config_path.read_text()) or {}
    settings = Settings.model_validate(raw)

    settings.base_dir = base_dir
    ws = settings.agent.workspace.expanduser()
    settings.agent.workspace = ws if ws.is_absolute() else (base_dir / ws).resolve()
    dd = settings.data_dir.expanduser()
    settings.data_dir = dd if dd.is_absolute() else (base_dir / dd).resolve()
    reg = settings.delegation.registry.expanduser()
    settings.delegation.registry = reg if reg.is_absolute() else (base_dir / reg).resolve()
    settings.discord_token = os.environ.get("DISCORD_TOKEN")
    return settings
