"""AdminConsoleFeature: the Mac admin app's server side, built only on the admin instance."""

from __future__ import annotations

import logging
from typing import Any

from ..config import AdminConsoleConfig
from ..core.feature import Feature, FeatureContext
from ..core.interfaces import CommandHandler, admin_only

log = logging.getLogger("assistant")


class AdminConsoleFeature(Feature):
    name = "admin_console"
    config_model = AdminConsoleConfig
    config_section = "admin_console"
    after = ("findphone",)

    def __init__(self) -> None:
        self.svc: Any = None

    def build(self, ctx: FeatureContext, cfg: AdminConsoleConfig) -> Any | None:
        settings = ctx.settings
        if settings.instance.role == "user":
            return None  # operating other instances is the admin's job (docs/instances.md "Roles")
        if not settings.dashboard.enabled:
            return None
        from .audit import AuditLog
        from .service import ConsoleService, audit_path

        local = f"http://127.0.0.1:{settings.dashboard.port}"
        self.svc = ConsoleService(cfg, ctx.data_dir, AuditLog(audit_path(settings)), local_url=local)
        self.svc.findphone = ctx.get("findphone")  # in-process "find my phone" (this instance's own user)
        log.info("admin console on (/admin, %d allowed networks)", len(self.svc.networks))
        return self.svc

    def commands(self) -> dict[str, CommandHandler]:
        return {"console": admin_only(self.svc.command)} if self.svc else {}

    def dashboard_routes(self, app: Any) -> None:
        if self.svc is None:
            return
        from .web import register

        register(app, self.svc)

    async def close(self) -> None:
        if self.svc is not None:
            self.svc.close()
