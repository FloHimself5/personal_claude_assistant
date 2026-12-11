"""MailAutoFeature: the mail automations (service.py) on top of mail triage. Listens to the mail events on
the core bus, runs the newsletter check and adds parcels to My day (today / week items)."""

from __future__ import annotations

import logging
from datetime import date, datetime
from typing import Any

from ..config import MailAutoConfig
from ..core.feature import BackgroundTask, Feature, FeatureContext

log = logging.getLogger(__name__)


class MailAutoFeature(Feature):
    name = "mail_auto"
    config_model = MailAutoConfig
    config_section = "mail_auto"
    after = ("mail_triage", "paperwork")

    def __init__(self) -> None:
        self.svc: Any = None
        self._unsubs: list[Any] = []

    def build(self, ctx: FeatureContext, cfg: MailAutoConfig) -> Any | None:
        triage = ctx.get("mail_triage")
        if triage is None:
            return None
        from ..core.events import bus
        from ..mail_triage.events import MailArrived, MailMoved
        from .service import MailAuto
        from .store import AutoStore

        rules = ctx.settings.mail_listener.rules_file
        self.svc = MailAuto(
            triage,
            AutoStore(ctx.data_dir / "mail_auto.db"),
            cfg,
            paperwork=ctx.get("paperwork"),
            todos=ctx.get("todos"),
            calendar=ctx.get("calendar"),
            rules_file=rules.expanduser() if rules is not None else None,
            notify=ctx.notify,
        )
        self._unsubs = [
            bus().subscribe(MailArrived, self.svc.on_arrived),
            bus().subscribe(MailMoved, self.svc.on_moved),
        ]
        return self.svc

    def background(self) -> list[BackgroundTask]:
        return [self.svc.run] if self.svc else []

    def today_items(self, now: datetime) -> list[dict[str, Any]]:
        return self.svc.today_items(now) if self.svc else []

    def week_items(self, start: date, days: int) -> list[dict[str, Any]]:
        return self.svc.week_items(start, days) if self.svc else []

    async def close(self) -> None:
        for un in self._unsubs:
            un()
        self._unsubs = []
        if self.svc is not None:
            self.svc.store.close()
