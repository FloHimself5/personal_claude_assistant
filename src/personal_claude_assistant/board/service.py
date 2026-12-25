"""Discord status board loop: one edited message, a daily chart and plan alerts. No model calls."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Callable
from datetime import datetime, time
from pathlib import Path
from typing import Any, Protocol

from ..config import DiscordBoardConfig
from ..core.interfaces import OutgoingMessage
from ..delegation.store import ACTIVE, JobStore
from ..todos.store import TodoStore
from ..usage.events import UsageStore
from ..usage.plan import PlanView, RateLimitStore, combine, read_plan_file
from .alerts import plan_alerts
from .chart import make_chart
from .render import BoardData, TaskLine, render_board
from .store import KvStore

log = logging.getLogger(__name__)

RETRY_SECONDS = 600


class BoardChannel(Protocol):
    """What the board needs from a channel (implemented by DiscordChannel)."""

    async def wait_ready(self) -> None: ...
    async def send(self, msg: OutgoingMessage) -> list[str]: ...
    async def find_text_channel(self, chat_id: str, name: str) -> str | None: ...
    async def edit_message(self, chat_id: str, message_id: str, text: str) -> bool: ...
    async def send_file(self, chat_id: str, data: bytes, filename: str, text: str = "") -> str: ...
    async def delete_message(self, chat_id: str, message_id: str) -> None: ...


def _task(job: Any) -> TaskLine:
    return TaskLine(job.id, job.agent, job.task, job.status)


class BoardService:
    def __init__(
        self,
        channel: BoardChannel,
        main_chat_id: str,
        cfg: DiscordBoardConfig,
        kv: KvStore,
        usage: UsageStore,
        rate_limits: RateLimitStore,
        jobs: JobStore | None,
        todos: TodoStore,
        plan_file: Path,
        daily_budget: float | None,
        started_at: datetime | None = None,
        now_fn: Callable[[], datetime] | None = None,
        notifier: Any | None = None,
        credits: Any | None = None,
    ) -> None:
        self.credits = credits
        self.notifier = notifier
        self.alert_send: Any = None
        """async send(text): set on a user instance, plan alerts go there (to the admin) instead."""
        self.channel, self.main_chat_id, self.cfg, self.kv = channel, main_chat_id, cfg, kv
        self.usage, self.rate_limits, self.jobs, self.todos = usage, rate_limits, jobs, todos
        self.plan_file, self.daily_budget = plan_file, daily_budget
        self._now = now_fn or (lambda: datetime.now().astimezone())
        self.started_at = started_at or self._now()
        self.board_chat: str | None = None
        self._next_lookup = 0.0
        self._warned = False
        self._last_text: str | None = None
        self._first_tick = True

    # --- data ---------------------------------------------------------------------------------

    def plan_view(self, now: datetime) -> PlanView:
        return combine(read_plan_file(self.plan_file), self.rate_limits.all(), now.timestamp())

    def collect(self, now: datetime, view: PlanView | None = None, credits: dict | None = None) -> BoardData:
        midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
        t = self.usage.totals_since(midnight)
        reads = t["cache_read_tokens"]
        all_in = t["input_tokens"] + t["cache_creation_tokens"] + reads
        active: list[TaskLine] = []
        last: TaskLine | None = None
        if self.jobs is not None:
            active = [_task(j) for j in reversed(self.jobs.list(active_only=True, limit=20))]
            last = next((_task(j) for j in self.jobs.list(limit=20) if j.status not in ACTIVE), None)
        return BoardData(
            now=now,
            started_at=self.started_at,
            plan=view or self.plan_view(now),
            cost_today=float(t["cost_usd"]),
            budget=self.daily_budget,
            cache_share=reads / all_in if all_in else None,
            active=active,
            last_finished=last,
            todos=self.todos.list(),
            credits=credits,
        )

    # --- loop ---------------------------------------------------------------------------------

    async def run(self, stop: asyncio.Event) -> None:
        await self.channel.wait_ready()
        if getattr(self.channel, "refused", ""):
            return  # Discord turned the bot away: there is no board to update
        offline = False
        while not stop.is_set():
            try:
                await self.tick()
                if offline:
                    log.info("board tick recovered (network back)")
                    offline = False
            except (OSError, TimeoutError) as e:  # transient network/DNS outage: one warning, no traceback
                if not offline:
                    log.warning("board tick skipped (network): %s", e)
                    offline = True
            except Exception:
                log.exception("board tick failed")
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), self.cfg.update_seconds)

    async def tick(self) -> None:
        now = self._now()
        view = self.plan_view(now)
        await self._alerts(view, now)
        if not await self._ensure_board_chat():
            return
        est = None
        if self.credits is not None:
            try:
                est = await self.credits.aestimate()
            except Exception:
                log.exception("credit estimate failed")
        await self._update_board(self.collect(now, view, est), now)
        await self._maybe_chart(view, now)
        self._first_tick = False

    async def _ensure_board_chat(self) -> bool:
        if self.board_chat is not None:
            return True
        loop_now = asyncio.get_running_loop().time()
        if loop_now < self._next_lookup:
            return False
        self.board_chat = await self.channel.find_text_channel(self.main_chat_id, self.cfg.channel_name)
        if self.board_chat is None:
            if not self._warned:
                log.warning(
                    "discord_board: text channel #%s not found; create it (retrying every %d min)",
                    self.cfg.channel_name,
                    RETRY_SECONDS // 60,
                )
                self._warned = True
            self._next_lookup = loop_now + RETRY_SECONDS
            return False
        self._warned = False
        return True

    async def _update_board(self, data: BoardData, now: datetime) -> None:
        assert self.board_chat is not None
        text = render_board(data)
        msg_id = self.kv.get("board_msg_id")
        if msg_id and text == self._last_text:
            return
        if msg_id and await self.channel.edit_message(self.board_chat, msg_id, text):
            self._last_text = text
            return
        ids = await self.channel.send(OutgoingMessage(chat_id=self.board_chat, text=text))
        self.kv.set("board_msg_id", ids[0])
        self._last_text = text

    # --- chart --------------------------------------------------------------------------------

    def _chart_due(self, now: datetime) -> bool:
        if self.kv.get("chart_date") == now.date().isoformat():
            return False
        h, m = map(int, self.cfg.chart_time.split(":"))
        return self._first_tick or now.time() >= time(h, m)

    async def _maybe_chart(self, view: PlanView, now: datetime) -> None:
        if not self._chart_due(now):
            return
        assert self.board_chat is not None
        png = make_chart(self.usage.daily(14, now.tzinfo), view, now.date())
        new_id = await self.channel.send_file(
            self.board_chat, png, f"usage-{now.date().isoformat()}.png", "📈 Daily usage"
        )
        old = self.kv.get("chart_msg_id")
        self.kv.set("chart_msg_id", new_id)
        self.kv.set("chart_date", now.date().isoformat())
        if old:
            try:
                await self.channel.delete_message(self.board_chat, old)
            except Exception:
                log.exception("could not delete previous chart")

    # --- alerts -------------------------------------------------------------------------------

    async def _alerts(self, view: PlanView, now: datetime) -> None:
        for key, text in plan_alerts(view, self.rate_limits.all(), self.cfg.alert_percent, now):
            if self.kv.get(f"alert:{key}"):
                continue
            if self.alert_send is not None:  # a user instance: plan alerts are the admin's
                try:
                    await self.alert_send(text)
                except Exception:
                    log.exception("could not send plan alert")
                    continue
                self.kv.set(f"alert:{key}", now.isoformat(timespec="seconds"))
                continue
            try:
                await self.channel.send(OutgoingMessage(chat_id=self.main_chat_id, text=text))
            except Exception:
                log.exception("could not send plan alert")
                continue
            self.kv.set(f"alert:{key}", now.isoformat(timespec="seconds"))
            if self.notifier is not None:
                await self.notifier.notify("plan_alert", "Plan usage", text)
