"""Shared fixtures; the fakes live in tests/fakes.py and are imported here so test files can use either."""

from __future__ import annotations

import ipaddress
import socket
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

from fakes import FakeAgent, FakeChannel  # noqa: E402


@pytest.fixture
def fake_channel() -> FakeChannel:
    return FakeChannel()


@pytest.fixture
def fake_agent() -> FakeAgent:
    return FakeAgent()


_LOCAL_HOSTS = ("", "localhost", "0.0.0.0", "::", "::1")


def _is_local(host: object) -> bool:
    if host is None:
        return True
    name = host.decode("ascii", "replace") if isinstance(host, bytes) else str(host)
    return name in _LOCAL_HOSTS or name.startswith("127.")


@pytest.fixture(autouse=True)
def _no_real_network(monkeypatch):
    """Fakes only: a name lookup or connection that leaves this machine raises, and the test fails even
    when the code under test swallows the error (most network code here falls back quietly)."""
    blocked: list[str] = []
    real_connect, real_connect_ex = socket.socket.connect, socket.socket.connect_ex
    real_getaddrinfo = socket.getaddrinfo

    def check(host: object) -> None:
        if not _is_local(host):
            blocked.append(str(host))
            raise OSError(f"tests must not use the real network (tried {host!r}); inject a fake")

    def connect(self, address, *args):
        if isinstance(address, tuple):  # AF_INET/AF_INET6; unix socket paths stay allowed
            check(address[0])
        return real_connect(self, address, *args)

    def connect_ex(self, address, *args):
        if isinstance(address, tuple):
            check(address[0])
        return real_connect_ex(self, address, *args)

    def getaddrinfo(host, *args, **kwargs):
        try:
            ipaddress.ip_address(host.decode() if isinstance(host, bytes) else str(host))
        except ValueError:
            check(host)  # a name: would ask DNS (an address literal is resolved locally)
        return real_getaddrinfo(host, *args, **kwargs)

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket.socket, "connect_ex", connect_ex)
    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    yield blocked
    if blocked:
        pytest.fail(f"real network access attempted: {sorted(set(blocked))}")


@pytest.fixture(autouse=True)
def _no_real_claude_json(monkeypatch):
    """Building a sub-agent's options looks up its MCP servers in `~/.claude.json` by default. In tests the
    developer's own file (it can hold server secrets) is never read; a path a test passes itself is."""
    from personal_claude_assistant.delegation import registry

    real, own = registry._read_json, Path.home() / ".claude.json"
    monkeypatch.setattr(registry, "_read_json", lambda path: {} if Path(path) == own else real(path))
