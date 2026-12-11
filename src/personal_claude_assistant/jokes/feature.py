"""The jokes feature: shared inside-jokes database (share point `jokes`), tools, `/jokes`, `/api/v1/jokes`.

Active only for a member of ``instances.yaml shared.jokes`` (non-members: feature off); the db lives at
``<root>/shared/jokes/jokes.db``."""

import logging
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request

from ..config import JokesConfig
from ..core.feature import ApiDeps, BackgroundTask, Collector, Feature, FeatureContext, McpServer
from ..core.interfaces import CommandHandler, IncomingMessage
from ..core.notice import tagged

log = logging.getLogger("assistant")

DB_NAME = "jokes.db"


class JokesFeature(Feature):
    name = "jokes"
    config_model = JokesConfig
    config_section = "jokes"
    app_capability = "jokes"
    share_point = "jokes"

    def __init__(self) -> None:
        self.svc: Any = None
        self.cfg: JokesConfig | None = None
        self._last: dict[str, str] = {}

    def build(self, ctx: FeatureContext, cfg: JokesConfig) -> Any:
        settings = ctx.settings
        if not settings.instance.managed:
            return None
        from ..instances.registry import load
        from ..instances.shared import members, shared_dir
        from .service import JokeService
        from .store import JokeStore

        me = settings.base_dir.name
        shared = shared_dir("jokes", me)
        if shared is None:
            return None  # not a member of the share point
        try:
            people = {i.name: i.display_name for i in load()}
        except Exception:  # noqa: BLE001 - a broken registry must not stop the instance
            people = {}
        names = members("jokes") or [me]
        self.cfg = cfg
        self.svc = JokeService(
            JokeStore(shared / DB_NAME),
            me,
            people.get(me) or me.capitalize(),
            {n: people.get(n) or n.capitalize() for n in names},
            tagged(ctx.alert, "nudge", open="chat"),
            cfg.poll_seconds,
            cfg.repeat_days,
            cfg.frequency.per_replies,
            cfg.frequency.per_day,
            cfg.min_score,
        )
        log.info("jokes on (%d jokes)", self.svc.store.count())
        return self.svc

    def prompt(self) -> str:
        from .tools import JOKES_PROMPT

        return JOKES_PROMPT

    def mcp_servers(self) -> dict[str, McpServer]:
        from .tools import create_jokes_server

        return {"jokes": create_jokes_server(self.svc)}

    def commands(self) -> dict[str, CommandHandler]:
        return {"jokes": self.svc.command}

    def incoming_hooks(self):
        async def hook(msg: IncomingMessage) -> None:
            if msg.text and not msg.text.startswith("/"):
                self._last[msg.session_key] = msg.text
                if len(self._last) > 50:
                    self._last.pop(next(iter(self._last)))

        return [hook]

    def reply_hooks(self):
        async def hook(channel: str, chat_id: str, text: str, ids: list[str], user_turn: bool) -> None:
            if self.svc is not None and user_turn:
                self.svc.note_reply(f"{channel}:{chat_id}")

        return [hook]

    async def turn_context(self, chat_key: str, now: datetime) -> str | None:
        text = self._last.pop(chat_key, "")
        if self.svc is None or not text:
            return None
        return self.svc.context_line(text, chat_key)

    def background(self) -> list[BackgroundTask]:
        return [self.svc.run]

    def collectors(self) -> dict[str, Collector]:
        if self.cfg is None or not self.cfg.weekly_throwback:
            return {}
        from ..routines.collectors import KINDS

        if "jokes_throwback" not in KINDS["weekly"]:
            KINDS["weekly"].append("jokes_throwback")

        async def jokes_throwback(ctx: Any, kind: str) -> Any:
            line = self.svc.throwback_line() if self.svc is not None and kind == "weekly" else None
            return [line] if line else None

        return {"jokes_throwback": jokes_throwback}

    def api_routes(self, router: APIRouter, deps: ApiDeps) -> None:
        from ..app_api.api import SMALL_BODY, read_json

        Authed = Annotated[Any, Depends(deps.auth)]
        svc = self.svc

        @router.get("/jokes")
        async def jokes_list(device: Authed, q: str = "", limit: int = 50) -> dict[str, Any]:
            """Recent inside jokes (newest first), or the matches for `q`."""
            found = svc.find(q, limit) if q.strip() else svc.store.recent(max(1, min(limit, 200)))
            return {"jokes": [j.as_dict() for j in found]}

        @router.post("/jokes")
        async def jokes_add(request: Request, device: Authed) -> dict[str, Any]:
            """Body {title, story?, tags?: [..], date?: YYYY-MM-DD, people?} -> {ok, joke}."""
            data = await read_json(request, SMALL_BODY)
            tags = data.get("tags")
            if tags is not None and not (isinstance(tags, list) and all(isinstance(t, str) for t in tags)):
                raise HTTPException(400, "tags must be a list of strings")
            for k in ("title", "story", "date", "people"):
                if data.get(k) is not None and not isinstance(data[k], str):
                    raise HTTPException(400, f"{k} must be a string")
            try:
                j = svc.add(
                    data.get("title") or "",
                    data.get("story") or "",
                    tags,
                    data.get("date"),
                    data.get("people") or "",
                )
            except ValueError as e:
                raise HTTPException(400, str(e)) from e
            return {"ok": True, "joke": j.as_dict()}

    async def close(self) -> None:
        if self.svc is not None:
            self.svc.store.close()
