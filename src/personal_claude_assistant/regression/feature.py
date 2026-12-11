"""Weekly tool-choice regression (Sunday night, admin instance only); `/regression` runs it now."""

from __future__ import annotations

import logging
import time
from typing import Any

from ..config import RegressionConfig
from ..core.feature import BackgroundTask, Feature, FeatureContext
from ..core.interfaces import Card, CardSection, CommandHandler, IncomingMessage, admin_only
from ..usage.plan import combine, read_plan_file

log = logging.getLogger("assistant")


class RegressionFeature(Feature):
    name = "regression"
    config_model = RegressionConfig
    config_section = "regression"

    def __init__(self) -> None:
        self.svc: Any = None
        self.ctx: FeatureContext | None = None

    def enabled(self, cfg: Any) -> bool:
        return bool(cfg.enabled)

    def build(self, ctx: FeatureContext, cfg: RegressionConfig) -> Any:
        from .service import RegressionService

        s = ctx.settings
        if s.instance.role != "admin" or ctx.notify is None:
            return None
        self.ctx = ctx

        async def probe(prompt: str, hook: Any) -> None:
            agent = ctx.agent
            if agent is None:
                raise RuntimeError("agent not built")
            await agent.probe(prompt, hook, model=agent.model_aliases().get(cfg.model or "", cfg.model))

        async def post(text: str) -> None:
            card = Card(
                title="Tool-choice regression", sections=[CardSection("Changes", [text])], kind="report"
            )
            await ctx.notify.send(text, card=card, importance="normal", kind="report", audience="system")

        def usage_percent() -> float | None:
            agent = ctx.agent
            limits = agent.rate_limit_store.all() if agent and agent.rate_limit_store else []
            view = combine(read_plan_file(s.dashboard.plan_usage_file), limits, time.time())
            pcts = [w.percent for w in view.windows if w.percent is not None]
            return max(pcts) if pcts else None

        repo = s.base_dir
        path = cfg.requests_file if cfg.requests_file.is_absolute() else repo / cfg.requests_file
        self.svc = RegressionService(
            cfg, path, ctx.data_dir / "regression_last.json", probe, post, usage_percent, role=s.instance.role
        )
        return self.svc

    def commands(self) -> dict[str, CommandHandler]:
        async def cmd(msg: IncomingMessage, arg: str) -> str:
            return "Regression: " + await self.svc.run_once(force=True)

        return {"regression": admin_only(cmd)}

    def background(self) -> list[BackgroundTask]:
        return [self.svc.run]
