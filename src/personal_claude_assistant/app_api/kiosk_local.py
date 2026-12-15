"""Self-healing kiosk pairing (`POST /api/v1/kiosk/pair/local`, opt-in `kiosk.auto_pair_local`).

A kiosk page on the server's own machine may fetch a fresh kiosk token without a pairing code. The request
is honoured only when it plainly comes from a local browser: the TCP peer is loopback, the Host header is
the loopback name with the dashboard port, and no proxy header is present (`tailscale serve` connects from
loopback too, but adds forwarding headers and the public Host). Anything else is answered 404 so the route
is not revealed. Any process running as a local user can obtain a kiosk token this way (kiosk scope only)."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass

LOOPBACK_PEERS = frozenset({"127.0.0.1", "::1"})
PROXY_HEADERS = (
    "x-forwarded-for",
    "x-forwarded-host",
    "x-forwarded-proto",
    "forwarded",
    "x-real-ip",
    "tailscale-user-login",
    "tailscale-user-name",
)
PER_MINUTE = 6


@dataclass
class LocalKioskPairing:
    """What the route needs: the dashboard port and an optional audit callback `(device name) -> None`."""

    port: int
    audit: Callable[[str], None] | None = None


def is_local_request(peer: str | None, headers: Mapping[str, str], port: int) -> bool:
    """True only for a direct loopback connection with a loopback Host on `port` and no proxy headers."""
    if peer not in LOOPBACK_PEERS:
        return False
    if any(h in headers for h in PROXY_HEADERS):
        return False
    return headers.get("host", "") in {f"localhost:{port}", f"127.0.0.1:{port}", f"[::1]:{port}"}
