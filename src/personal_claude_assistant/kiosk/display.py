"""Host screen brightness for the kiosk page (KDE PowerDevil over the session D-Bus, via `gdbus`).

Fixed argv, no shell, 5 s timeout. The server runs as a systemd user service, so the session bus is
`unix:path=$XDG_RUNTIME_DIR/bus` when the environment does not name one. 0 is never set: a black screen on
a touch-only kiosk cannot be undone. Anything that fails (not Linux, no gdbus, no PowerDevil) means
"unavailable" (None), never an exception."""

from __future__ import annotations

import asyncio
import logging
import os
import re
import sys
from collections.abc import Awaitable, Callable, Mapping

log = logging.getLogger(__name__)

LEVELS = (10, 25, 50, 75, 100)
TIMEOUT = 5.0
_DEST = "org.kde.Solid.PowerManagement"
_PATH = "/org/kde/Solid/PowerManagement/Actions/BrightnessControl"
_IFACE = "org.kde.Solid.PowerManagement.Actions.BrightnessControl"

# (argv, env) -> (returncode, stdout)
Runner = Callable[[list[str], Mapping[str, str]], Awaitable[tuple[int, str]]]


def _argv(method: str, *args: str) -> list[str]:
    return [
        "gdbus",
        "call",
        "--session",
        "--dest",
        _DEST,
        "--object-path",
        _PATH,
        "--method",
        f"{_IFACE}.{method}",
        *args,
    ]


def _env() -> dict[str, str]:
    env = dict(os.environ)
    runtime = env.get("XDG_RUNTIME_DIR")
    if not env.get("DBUS_SESSION_BUS_ADDRESS") and runtime:
        env["DBUS_SESSION_BUS_ADDRESS"] = f"unix:path={runtime}/bus"
    return env


async def _subprocess_runner(argv: list[str], env: Mapping[str, str]) -> tuple[int, str]:
    proc = await asyncio.create_subprocess_exec(
        *argv,
        env=dict(env),
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), TIMEOUT)
    except TimeoutError:
        proc.kill()
        await proc.wait()
        raise
    return proc.returncode or 0, out.decode(errors="replace")


def _int(out: str) -> int | None:
    m = re.search(r"-?\d+", out)
    return int(m.group()) if m else None


class KioskDisplay:
    def __init__(self, enabled: bool = False, runner: Runner | None = None, platform: str | None = None):
        self.enabled = enabled
        self._run = runner or _subprocess_runner
        self._platform = platform or sys.platform

    async def _call(self, method: str, *args: str) -> int | None:
        if not self._platform.startswith("linux"):
            return None
        try:
            code, out = await self._run(_argv(method, *args), _env())
        except (OSError, TimeoutError) as e:
            log.debug("display %s failed: %s", method, e)
            return None
        if code != 0:
            return None
        return _int(out) if method != "setBrightness" else 0

    async def _max(self) -> int | None:
        top = await self._call("brightnessMax")
        return top if top and top > 0 else None

    async def get_percent(self) -> int | None:
        """Current brightness in percent (1..100), or None when unavailable."""
        top = await self._max()
        cur = await self._call("brightness") if top else None
        if top is None or cur is None:
            return None
        return max(1, min(100, round(100 * cur / top)))

    async def set_percent(self, percent: int) -> int | None:
        """Set brightness (clamped to 1..100); returns the applied percent or None when unavailable."""
        pct = max(1, min(100, int(percent)))
        top = await self._max()
        if top is None:
            return None
        value = max(1, min(top, round(pct / 100 * top)))
        if await self._call("setBrightness", str(value)) is None:
            return None
        return pct
