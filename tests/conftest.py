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


_LOOPBACK = ("localhost", "127.", "::1")


def _text(host: object) -> str:
    return host.decode("ascii", "replace") if isinstance(host, bytes) else str(host or "")


def _is_local(host: object) -> bool:
    return not host or _text(host).lower().startswith(_LOOPBACK)


def _is_literal(host: object) -> bool:
    try:
        ipaddress.ip_address(_text(host).split("%")[0])
    except ValueError:
        return False
    return True


@pytest.fixture(autouse=True)
def _no_real_network(monkeypatch: pytest.MonkeyPatch):
    """Tests use fakes only: a lookup of or connection to a non-local host fails the test."""
    tried: list[str] = []
    real_lookup, real_connect = socket.getaddrinfo, socket.socket.connect

    def lookup(host, *args, **kwargs):
        if not _is_local(host) and not _is_literal(host):  # parsing an address literal sends nothing
            tried.append(str(host))
            raise OSError(f"test tried to look up {host!r}")
        return real_lookup(host, *args, **kwargs)

    def connect(self, address):
        if isinstance(address, tuple) and not _is_local(address[0]):
            tried.append(str(address[0]))
            raise OSError(f"test tried to connect to {address[0]!r}")
        return real_connect(self, address)

    monkeypatch.setattr(socket, "getaddrinfo", lookup)
    monkeypatch.setattr(socket.socket, "connect", connect)
    yield tried
    if tried:
        pytest.fail(f"test reached for the network: {sorted(set(tried))}")
