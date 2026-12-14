"""ConsoleService: console devices (own token store, separate from the dashboard token and the phones),
one-time pairing codes, one-time window-login nonces, the audit log and the network allow-list."""

from __future__ import annotations

import secrets
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..app_api.devices import Device, DeviceStore
from .audit import AuditLog
from .netguard import parse_networks

USER_ID = "admin_console"
ONCE_TTL = 60.0
FAILED_PAIRS_PER_MINUTE = 10


def audit_path(settings: Any) -> Path:
    """``<root>/shared/admin/audit.db`` for a managed instance (shared by every instance on the machine),
    else ``data/admin_audit.db``."""
    if getattr(settings.instance, "managed", False):
        from ..instances.home import jarvis_root

        return jarvis_root() / "shared" / "admin" / "audit.db"
    return Path(settings.data_dir) / "admin_audit.db"


class ConsoleService:
    def __init__(
        self,
        cfg: Any,
        data_dir: Path,
        audit: AuditLog,
        local_url: str = "",
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.cfg = cfg
        self.networks = parse_networks(cfg.networks)
        self.devices = DeviceStore(Path(data_dir) / "admin_console.db", clock=clock)
        self.audit = audit
        self.local_url = local_url.rstrip("/")
        self.clock = clock
        self._once: dict[str, tuple[str, float]] = {}
        self.notify_user: Callable[[str, str], None] | None = None
        """(instance, line): tell the affected user about a console change (wired to the messages share)."""
        self._failed: list[float] = []
        self.findphone: Any = None
        """findphone.service.FindPhoneService of this instance (None when that feature is off)."""

    # ---- pairing ------------------------------------------------------------------------------

    def new_code(self, actor: str) -> tuple[str, float]:
        code, expires = self.devices.new_code(USER_ID)
        self.audit.record(actor, "console.pair_code", "console", result="code issued (10 min)")
        return code, expires

    def throttled(self) -> bool:
        now = self.clock()
        self._failed[:] = [t for t in self._failed if now - t < 60]
        return len(self._failed) >= FAILED_PAIRS_PER_MINUTE

    def redeem(self, code: str, device_name: str) -> tuple[str, Device] | None:
        """A new console device for a valid code: (token, device); the token is shown exactly once."""
        if self.throttled():
            return None
        got = self.devices.redeem(code, device_name or "Console")
        if got is None:
            self._failed.append(self.clock())
            return None
        self.audit.record("pairing", "console.paired", got[1].name, result="device added")
        return got

    def authenticate(self, token: str) -> Device | None:
        return self.devices.authenticate(token) if token else None

    def list_devices(self) -> list[Device]:
        return self.devices.list()

    def revoke(self, name: str, actor: str) -> int:
        n = self.devices.revoke(name)
        self.audit.record(actor, "console.revoke", name, result=f"{n} device(s) revoked")
        return n

    # ---- window login: a short-lived nonce instead of the token in a URL ----------------------------

    def issue_once(self, token: str) -> str:
        now = self.clock()
        self._once = {k: v for k, v in self._once.items() if v[1] > now}
        nonce = secrets.token_urlsafe(24)
        self._once[nonce] = (token, now + ONCE_TTL)
        return nonce

    def take_once(self, nonce: str) -> str | None:
        item = self._once.pop(nonce, None)
        if item is None or item[1] < self.clock():
            return None
        return item[0]

    async def ring(self, actor: str, device: str = "", stop: bool = False) -> tuple[bool, str]:
        """Ring (or silence) this instance's own phone(s) via the findphone service; (ok, honest text).
        No requester/owner is passed on purpose: the command queue only reaches this instance's own phones."""
        if self.findphone is None:
            return False, "Find my phone is not available on this instance."
        res = await (self.findphone.stop(device) if stop else self.findphone.ring(device))
        self.audit.record(actor, "console.ring_stop" if stop else "console.ring", device or "my phone",
                          result=res.text[:200])  # fmt: skip
        return res.ok, res.text

    # ---- hooks ----------------------------------------------------------------------------------

    def restart_requested(self, name: str, line: str) -> None:
        """instances/ops.spawn_restart hook: every restart (dashboard, app, chat, console) is audited."""
        self.audit.record("admin", "instance.restart", name, result=line)

    async def command(self, _msg: Any, arg: str) -> str:
        """/console: a pairing code for the Mac admin app (or a browser on this machine / the tailnet)."""
        code, _ = self.new_code("chat")
        url = f"{self.local_url}/admin/pair?code={code}" if self.local_url else f"/admin/pair?code={code}"
        return (
            f"Admin console pairing code: {code} (valid 10 minutes, once).\n"
            f"On this Mac: uv run jarvis-admin pair {url}\n"
            f"Or open {url} in a browser here (from another device use this machine's Tailscale address).\n"
            "A QR code is on the dashboard under /admin/pairing."
        )

    def close(self) -> None:
        self.devices.close()
        self.audit.close()
