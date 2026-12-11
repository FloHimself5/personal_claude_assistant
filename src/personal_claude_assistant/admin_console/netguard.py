"""Who may reach ``/admin`` at all: loopback and the tailnet by default (``admin_console.networks``).

A request proxied by ``tailscale serve`` arrives from loopback with ``X-Forwarded-For`` set to the tailnet
client; that client must be inside the allowed networks too. Tailscale Funnel (public internet) requests
are always refused. Anything refused gets a 404, so the console's existence is not revealed."""

from __future__ import annotations

import ipaddress
from collections.abc import Iterable, Mapping

Network = ipaddress.IPv4Network | ipaddress.IPv6Network


def parse_networks(specs: Iterable[str]) -> list[Network]:
    out: list[Network] = []
    for spec in specs:
        try:
            out.append(ipaddress.ip_network(spec.strip(), strict=False))
        except ValueError:
            continue  # a typo must not open anything up
    return out


def _inside(host: str, networks: list[Network]) -> bool:
    try:
        ip = ipaddress.ip_address(host.strip().strip("[]"))
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return any(ip.version == n.version and ip in n for n in networks)


def is_loopback(host: str | None) -> bool:
    try:
        ip = ipaddress.ip_address((host or "").strip().strip("[]"))
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_loopback


def allowed(client_host: str | None, headers: Mapping[str, str], networks: list[Network]) -> bool:
    if not client_host or not _inside(client_host, networks):
        return False
    if headers.get("tailscale-funnel-request"):
        return False
    forwarded = headers.get("x-forwarded-for", "")
    if forwarded:
        hops = [h for h in (p.strip() for p in forwarded.split(",")) if h]
        if not hops or not all(_inside(h, networks) for h in hops):
            return False
    return True
