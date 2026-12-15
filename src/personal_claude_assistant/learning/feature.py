"""The learning feature: tools, /learn, immersion, rescue, quiz notifications, briefing, app API."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from functools import partial
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from ..config import LearningConfig
from ..core.feature import ApiDeps, Collector, Feature, FeatureContext, IncomingHook, McpServer
from ..core.interfaces import CommandHandler, IncomingMessage
from ..core.notice import tagged
from .detect import is_french
from .nudges import briefing_lines, loop
from .service import VOCAB_SOURCES, VOCAB_STATUSES, LearningService
from .store import LearningStore
from .tools import LEARNING_PROMPT, create_learning_server

log = logging.getLogger("assistant")


class ReviewBody(BaseModel):
    card_id: int
    rating: int = Field(ge=1, le=4)
    seconds: float = Field(default=20.0, ge=0, le=600)
    client_id: str | None = Field(default=None, max_length=80)  # offline retry: counted once


class PracticeBody(BaseModel):
    card_ids: list[int] = Field(min_length=1, max_length=200)


class SettingsBody(BaseModel):
    surfaces: list[str] | None = None
    french_days: list[str] | None = None
    french_days_random_per_week: int | None = Field(default=None, ge=0, le=7)
    pause_today: bool | None = None
    full_switch: bool | None = None
    rescue_switch: bool | None = None
    daily_goal_min: int | None = Field(default=None, ge=1, le=240)
    base_language: str | None = None


class LearningFeature(Feature):
    name = "learning"
    config_model = LearningConfig
    config_section = "learning"
    app_capability = "learning"
    after = ("calendar", "transit", "kitchen")

    def __init__(self) -> None:
        self.svc: LearningService | None = None

    def build(self, ctx: FeatureContext, cfg: Any) -> LearningService:
        store = LearningStore(ctx.data_dir / "learning.db")
        self.svc = LearningService(
            cfg,
            store,
            ctx.tz,
            alert=tagged(ctx.alert, "nudge", open="learn"),
            calendar=ctx.get("calendar"),
            transit=ctx.get("transit"),
            kitchen=ctx.get("kitchen"),
        )
        return self.svc

    def started(self, ctx: FeatureContext) -> None:
        if self.svc is not None and ctx.agent is not None:
            # bare words and the level only: no persona, memory or notes along with them
            self.svc.oneshot = partial(ctx.agent.oneshot, minimal=True)

    async def close(self) -> None:
        if self.svc is not None:
            self.svc.store.close()

    def prompt(self) -> str:
        return LEARNING_PROMPT

    def mcp_servers(self) -> dict[str, McpServer]:
        return {"learning": create_learning_server(self.svc)} if self.svc else {}

    # -- /learn ----------------------------------------------------------------------------
    def commands(self) -> dict[str, CommandHandler]:
        async def learn(msg: IncomingMessage, arg: str) -> str:
            svc = self.svc
            if svc is None:
                return "Learning is off."
            parts = arg.split()
            sub = parts[0].lower() if parts else ""
            try:
                if sub == "start":
                    first = svc.store.due_cards(svc.now(), 1)
                    hint = f"\nErste Karte: {first[0].front}" if first else ""
                    return "Sag „Französisch üben“, dann führe ich dich durch die Session." + hint
                if sub == "fr" and len(parts) > 1 and parts[1].lower() in ("on", "off"):
                    return svc.update_settings(full_switch=parts[1].lower() == "on")
                if sub in ("on", "off"):
                    return svc.pause_today(sub == "off")
                if sub == "days":
                    return svc.update_settings(french_days=parts[1] if len(parts) > 1 else [])
                if sub == "week":
                    return svc.week_text()
            except ValueError as e:
                return f"Error: {e}"
            return (
                svc.status_text() + "\n/learn start · /learn fr on|off · /learn off today · /learn on · "
                "/learn days sat,sun · /learn week"
            )

        return {"learn": learn}

    # -- immersion + practice --------------------------------------------------------------
    def incoming_hooks(self) -> list[IncomingHook]:
        async def hook(msg: IncomingMessage) -> None:
            svc = self.svc
            if svc is None:
                return
            voiced = msg.voice or any((a.content_type or "").startswith("audio") for a in msg.attachments)
            (svc.voice_sessions.add if voiced else svc.voice_sessions.discard)(msg.session_key)
            if msg.text and not msg.text.startswith("/") and is_french(msg.text):
                svc.practice()

        return [hook]

    async def turn_context(self, chat_key: str, now: datetime) -> str | None:
        svc = self.svc
        if svc is None:
            return None
        surface = "voice" if chat_key in svc.voice_sessions else "chat"
        return svc.immersion_line(surface, now)

    # -- background, briefing --------------------------------------------------------------
    def background(self):
        async def run(stop: asyncio.Event) -> None:
            if self.svc is not None:
                await loop(self.svc, stop)

        return [run]

    def collectors(self) -> dict[str, Collector]:
        from ..routines.collectors import KINDS

        for kind, name in (("briefing", "learning"), ("weekly", "learning_week")):
            if name not in KINDS[kind]:
                KINDS[kind].append(name)

        async def learning(ctx: Any, kind: str) -> Any:
            if self.svc is None or kind != "briefing":
                return None
            now = self.svc.now()
            return await briefing_lines(self.svc, now, getattr(ctx, "calendar", None))

        async def learning_week(ctx: Any, kind: str) -> Any:
            if self.svc is None:
                return None
            return self.svc.week_text().splitlines()

        return {"learning": learning, "learning_week": learning_week}

    # -- app API ---------------------------------------------------------------------------
    def api_routes(self, router: APIRouter, deps: ApiDeps) -> None:
        def service() -> LearningService:
            if self.svc is None:
                raise HTTPException(404, "learning is off")
            return self.svc

        @router.get("/learn/today")
        async def today(device=Depends(deps.auth)):  # noqa: B008
            return service().today_dict()

        @router.post("/learn/review")
        async def review(body: ReviewBody, device=Depends(deps.auth)):  # noqa: B008
            svc = service()
            if body.client_id and (done := svc.store.seen_review(body.client_id)) is not None:
                return done
            try:
                res = svc.review(body.card_id, body.rating, body.seconds)
                if body.client_id:
                    svc.store.remember_review(body.client_id, res)
                return res
            except KeyError:
                raise HTTPException(404, "unknown card") from None

        @router.get("/learn/progress")
        async def progress(device=Depends(deps.auth)):  # noqa: B008
            return service().progress_dict()

        @router.get("/learn/vocab")
        async def vocab(
            q: str = "",
            status: str = "",
            source: str = "",
            limit: int = 50,
            offset: int = 0,
            device=Depends(deps.auth),  # noqa: B008
        ):
            if status and status not in VOCAB_STATUSES or source and source not in VOCAB_SOURCES:
                raise HTTPException(400, "unknown status or source")
            svc = service()
            await svc.backfill_en()
            return svc.vocab(q, status, source, limit, offset)

        @router.post("/learn/practice")
        async def practice(body: PracticeBody, device=Depends(deps.auth)):  # noqa: B008
            return {"updated": service().practice_cards(body.card_ids)}

        @router.get("/learn/settings")
        async def get_settings(device=Depends(deps.auth)):  # noqa: B008
            return service().settings_dict()

        @router.post("/learn/settings")
        async def set_settings(body: SettingsBody, device=Depends(deps.auth)):  # noqa: B008
            try:
                service().update_settings(**body.model_dump(exclude_none=True))
            except (ValueError, KeyError) as e:
                raise HTTPException(400, str(e)) from None
            return service().settings_dict()
