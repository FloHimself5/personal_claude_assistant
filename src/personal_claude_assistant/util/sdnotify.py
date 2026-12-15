"""systemd readiness + watchdog notifications (``sd_notify``) over ``$NOTIFY_SOCKET``; stdlib only.
Without the variable (macOS, running by hand) every call is a no-op."""

from __future__ import annotations

import asyncio
import os
import socket
from collections.abc import Callable, Mapping


def notify(message: str, env: Mapping[str, str] | None = None) -> bool:
    """Send one ``KEY=value`` line to systemd; False when there is no notify socket or sending failed."""
    env = os.environ if env is None else env
    path = env.get("NOTIFY_SOCKET", "")
    if not path:
        return False
    if path.startswith("@"):  # abstract socket
        path = "\0" + path[1:]
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
            s.connect(path)
            s.sendall(message.encode())
    except OSError:
        return False
    return True


def watchdog_interval(env: Mapping[str, str] | None = None) -> float | None:
    """Seconds between WATCHDOG=1 pings (half of ``$WATCHDOG_USEC``), None when no watchdog is set."""
    env = os.environ if env is None else env
    try:
        usec = int(env.get("WATCHDOG_USEC", ""))
    except ValueError:
        return None
    return usec / 2_000_000 if usec > 0 else None


async def watchdog_loop(
    env: Mapping[str, str] | None = None,
    healthy: Callable[[], bool] | None = None,
    max_lag: float | None = None,
) -> None:
    """Announce READY=1, then ping the watchdog until cancelled. A ping is skipped (so systemd restarts the
    service after WatchdogSec) when ``healthy()`` is false or the event loop was starved: the sleep overshot
    by more than ``max_lag`` seconds (default: one interval)."""
    notify("READY=1", env)
    interval = watchdog_interval(env)
    if interval is None:
        return
    limit = interval if max_lag is None else max_lag
    loop = asyncio.get_running_loop()
    lag = 0.0
    while True:
        started = loop.time()
        if lag <= limit and (healthy is None or healthy()):
            notify("WATCHDOG=1", env)
        await asyncio.sleep(interval)
        lag = loop.time() - started - interval
