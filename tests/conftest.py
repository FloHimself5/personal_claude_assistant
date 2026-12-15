"""Shared fixtures; the fakes live in tests/fakes.py and are imported here so test files can use either."""

from __future__ import annotations

import ipaddress
import socket
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

from fakes import FakeAgent, FakeChannel  # noqa: E402

_LOCAL = ("localhost", "0.0.0.0", "::", "")
_real_getaddrinfo = socket.getaddrinfo
_real_connect = socket.socket.connect


def _host_text(host: object) -> str:
    return host.decode() if isinstance(host, bytes) else str(host or "")


def _literal(host: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        return ipaddress.ip_address(host.split("%")[0])
    except ValueError:
        return None


def _is_local(host: str) -> bool:
    ip = _literal(host)
    return host in _LOCAL or (ip is not None and ip.is_loopback)


@pytest.fixture
def no_real_network_attempts() -> list[str]:
    """What the guard below refused during this test (only the guard's own test empties it)."""
    return []


@pytest.fixture(autouse=True)
def no_real_network(monkeypatch: pytest.MonkeyPatch, no_real_network_attempts: list[str]) -> Iterator[None]:
    """Tests use fakes: a DNS lookup or a connection that would leave this machine fails the test.

    The attempt raises at once and is checked again at teardown, because code under test often catches
    network errors and carries on."""
    attempts = no_real_network_attempts

    def getaddrinfo(host, *args, **kw):
        name = _host_text(host)
        if not _is_local(name) and _literal(name) is None:  # a literal address needs no lookup
            attempts.append(f"resolve {name}")
            raise RuntimeError(f"test tried to resolve {name!r}: use a fake transport")
        return _real_getaddrinfo(host, *args, **kw)

    def connect(self, address):
        host = _host_text(address[0]) if isinstance(address, tuple) and address else ""
        if self.family in (socket.AF_INET, socket.AF_INET6) and not _is_local(host):
            attempts.append(f"connect {host}")
            raise RuntimeError(f"test tried to connect to {host!r}: use a fake transport")
        return _real_connect(self, address)

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    monkeypatch.setattr(socket.socket, "connect", connect)
    yield
    assert not attempts, f"test reached for the network: {attempts}"


@pytest.fixture
def fake_channel() -> FakeChannel:
    return FakeChannel()


@pytest.fixture
def fake_agent() -> FakeAgent:
    return FakeAgent()


@pytest.fixture(autouse=True)
def _no_real_claude_json(monkeypatch):
    """Building a sub-agent's options looks up its MCP servers in `~/.claude.json` by default. In tests the
    developer's own file (it can hold server secrets) is never read; a path a test passes itself is."""
    from personal_claude_assistant.delegation import registry

    real, own = registry._read_json, Path.home() / ".claude.json"
    monkeypatch.setattr(registry, "_read_json", lambda path: {} if Path(path) == own else real(path))
