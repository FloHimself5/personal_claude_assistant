"""The capture feature: `POST /api/v1/capture {text}` -> {routed_to, id, undo_token}; `POST /capture/undo`.

Local rules route a line to shopping / reminder / idea / todo / note; the model only classifies a
line the rules cannot place (and the result says so)."""

import logging
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request

from ..config import CaptureConfig
from ..core.feature import ApiDeps, Feature, FeatureContext
from ..ideas.service import author_name
from ..ideas.store import IdeasStore
from .service import CaptureService

log = logging.getLogger("assistant")

CLASSIFY_PROMPT = (
    "Classify this short note from the user. Answer with exactly one word: shopping (groceries to buy), "
    "reminder (needs a time), idea, todo (an action to do), or note (anything else).\n\nNote: {text}"
)


class CaptureFeature(Feature):
    name = "capture"
    config_model = CaptureConfig
    config_section = "capture"
    app_capability = "capture"
    after = ("kitchen", "todos")

    def __init__(self) -> None:
        self.svc: CaptureService | None = None
        self.ctx: FeatureContext | None = None

    def build(self, ctx: FeatureContext, cfg: CaptureConfig) -> Any:
        todos = ctx.get("todos")
        if todos is None:
            return None
        self.ctx = ctx
        self.svc = CaptureService(
            cfg,
            ctx.data_dir / "capture.db",
            ctx.settings.agent.workspace,
            todos,
            ctx.get("kitchen"),
            self._classify,
            ideas=IdeasStore(ctx.settings.agent.workspace, by=author_name(ctx.settings)),
        )
        return self.svc

    async def _classify(self, text: str) -> str | None:
        agent = self.ctx.agent if self.ctx else None
        if agent is None or not hasattr(agent, "oneshot"):
            return None
        answer = await agent.oneshot(
            CLASSIFY_PROMPT.format(text=text),
            source="capture",
            ref="classify",
            model=self.ctx.settings.agent.models.get("haiku"),
            minimal=True,  # one word about one note: no persona, memory or notes needed
        )
        word = (answer or "").strip().lower().split()[:1]
        return word[0].strip(".,:;") if word else None

    def api_routes(self, router: APIRouter, deps: ApiDeps) -> None:
        from ..app_api.api import SMALL_BODY, read_json

        Authed = Annotated[Any, Depends(deps.auth)]
        svc = self.svc

        @router.post("/capture")
        async def capture(request: Request, device: Authed) -> dict[str, Any]:
            data = await read_json(request, SMALL_BODY)
            text = data.get("text")
            if not isinstance(text, str) or not text.strip():
                raise HTTPException(400, "text required")
            assert svc is not None
            try:
                return await svc.capture(text, data.get("client_id"), data.get("at"))
            except ValueError as e:
                raise HTTPException(400, str(e)) from None

        @router.post("/capture/undo")
        async def undo(request: Request, device: Authed) -> dict[str, Any]:
            data = await read_json(request, SMALL_BODY)
            token = data.get("undo_token")
            if not isinstance(token, str) or not token:
                raise HTTPException(400, "undo_token required")
            assert svc is not None
            if not svc.undo(token):
                raise HTTPException(404, "nothing to undo")
            return {"ok": True}

    async def close(self) -> None:
        if self.svc is not None:
            self.svc.close()
