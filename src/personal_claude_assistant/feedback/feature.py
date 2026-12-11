"""Weekly review of thumbs-down replies (M05): the app posts thumbs on Jarvis replies; once a week the
thumbs-down turns (user request + reply text, redacted locally) go to the model in ONE call that suggests at
most five concrete fixes (prompt tweaks, missing tools, wrong tool choices). Posted to the admin only."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from ..config import FeedbackConfig
from ..core.feature import BackgroundTask, Feature, FeatureContext
from ..core.interfaces import Card, CardSection
from ..debugger.soft_failures import SoftFailureStore
from ..diagnostics.redact import hide_personal

log = logging.getLogger("assistant")

MAX_FIXES = 5
MAX_TURNS = 30
CLIP = 600
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")

PROMPT = """You review a personal assistant ("Jarvis"). Below are turns from the last week that the user
rated with a thumbs-down: the user's request and the assistant's reply (personal details are removed).
Suggest at most {n} concrete fixes: prompt tweaks, missing tools, or wrong tool choices. One line each,
format `- <fix> (turn <number>)`. No preface, no closing remarks.

{turns}"""


def _clip(text: str, n: int = CLIP) -> str:
    text = " ".join(hide_personal(text).split())
    return text if len(text) <= n else text[: n - 1] + "…"


def build_prompt(rows: list[dict[str, Any]]) -> str:
    """Only the request and the reply (and the user's note), redacted; capped."""
    parts = []
    for i, r in enumerate(rows[:MAX_TURNS], 1):
        note = f"\nUser's note: {_clip(r['note'], 200)}" if r.get("note") else ""
        parts.append(f"Turn {i}\nRequest: {_clip(r['request'])}\nReply: {_clip(r['reply'])}{note}")
    return PROMPT.format(n=MAX_FIXES, turns="\n\n".join(parts))


def parse_fixes(answer: str) -> list[str]:
    lines = [ln.strip().lstrip("-*• ").strip() for ln in (answer or "").splitlines()]
    return [ln for ln in lines if ln][:MAX_FIXES]


Post = Callable[[str, Card], Awaitable[None]]


class WeeklyReview:
    def __init__(
        self,
        cfg: FeedbackConfig,
        log_: Callable[[], Any],
        agent: Callable[[], Any],
        post: Post,
        state_path: Path,
        clock: Callable[[], datetime] | None = None,
        soft: Callable[[float], list[Any]] | None = None,
    ) -> None:
        self.soft = soft
        """since (epoch) -> soft failures kept by the nightly self-check (redacted; R05)."""
        self.cfg = cfg
        self.log_ = log_
        self.agent = agent
        self.post = post
        self.state_path = state_path
        self.clock = clock or (lambda: datetime.now().astimezone())

    def _last(self) -> str:
        try:
            return str(json.loads(self.state_path.read_text(encoding="utf-8")).get("last", ""))
        except (OSError, ValueError):
            return ""

    def due(self, now: datetime) -> bool:
        hh, mm = (int(x) for x in self.cfg.time.split(":"))
        if DAYS[now.weekday()] != self.cfg.day or (now.hour, now.minute) < (hh, mm):
            return False
        return self._last() != now.date().isoformat()

    async def review(self, now: datetime | None = None) -> bool:
        """One weekly pass; True when a card was posted (nothing to review = nothing sent, no model call)."""
        now = now or self.clock()
        applog = self.log_()
        agent = self.agent()
        self.state_path.write_text(json.dumps({"last": now.date().isoformat()}), encoding="utf-8")
        since = now.timestamp() - 7 * 86400
        rows = applog.feedback_since(since, -1) if applog is not None else []
        soft = self.soft_lines(since)
        fixes: list[str] = []
        if rows and agent is not None:
            answer = await agent.oneshot(
                build_prompt(rows), source="routine", ref="feedback_review", minimal=True
            )
            fixes = parse_fixes(answer or "")
        if not fixes and not soft:
            return False
        sections, text = [], ["Weekly feedback review"]
        if fixes:
            numbered = [f"{i}. {f}" for i, f in enumerate(fixes, 1)]
            sections.append(CardSection("Suggested fixes", numbered))
            text += numbered
        if soft:
            head = "Soft failures (proposals only, nothing applied)"
            sections.append(CardSection(head, soft))
            text += [head, *soft]
        n = len(rows)
        card = Card(
            title="Weekly feedback review",
            subtitle=f"{n} thumbs-down turn{'s' if n != 1 else ''}, {len(soft)} soft failure(s) this week",
            sections=sections,
        )
        await self.post("\n".join(text), card)
        return True

    def soft_lines(self, since: float) -> list[str]:
        """The week's soft failures (could not do it / tool error / asked twice), redacted again on output."""
        if self.soft is None:
            return []
        try:
            items = self.soft(since)
        except Exception:
            log.exception("feedback review: soft failures unavailable")
            return []
        return [f"{i}. {_clip(f.line(), 700)}" for i, f in enumerate(items[:MAX_TURNS], 1)]

    async def run(self, stop: asyncio.Event, every: float = 300.0) -> None:
        while not stop.is_set():
            try:
                if self.due(self.clock()):
                    await self.review()
            except Exception:
                log.exception("feedback review failed")
            try:
                await asyncio.wait_for(stop.wait(), every)
            except TimeoutError:
                pass


class FeedbackFeature(Feature):
    name = "feedback"
    config_model = FeedbackConfig
    config_section = "feedback"

    def __init__(self) -> None:
        self.svc: WeeklyReview | None = None
        self.agent: Any = None
        self.channels: dict[str, Any] = {}

    def build(self, ctx: FeatureContext, cfg: FeedbackConfig) -> Any:
        notify = ctx.notify
        if notify is None:
            return None
        self.channels = ctx.channels

        async def post(text: str, card: Card) -> None:
            # the admin only: on a user instance this goes to the admin, the user sees nothing
            await notify.send(text, None, card=card, kind="report", open="chat", audience="system")

        self.svc = WeeklyReview(
            cfg,
            lambda: getattr(self.channels.get("app"), "log", None),
            lambda: self.agent,
            post,
            ctx.data_dir / "feedback_review.json",
            soft=SoftFailureStore(ctx.data_dir / "soft_failures.json").since,
        )
        log.info("feedback review on (%s %s)", cfg.day, cfg.time)
        return self.svc

    def started(self, ctx: FeatureContext) -> None:
        self.agent = ctx.agent

    def background(self) -> list[BackgroundTask]:
        return [self.svc.run] if self.svc else []
