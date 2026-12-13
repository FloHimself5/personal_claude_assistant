"""The suite-wide guard in conftest.py: tests can't reach the real network, this machine stays reachable."""

from __future__ import annotations

import socket

import pytest


def test_names_and_outside_addresses_are_blocked_and_recorded(_no_real_network):
    blocked = _no_real_network
    with pytest.raises(OSError, match="real network"):
        socket.getaddrinfo("host.example", 443)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        with pytest.raises(OSError, match="real network"):
            s.connect(("192.0.2.1", 9))  # TEST-NET-1, never routed
        with pytest.raises(OSError, match="real network"):
            s.connect_ex(("192.0.2.1", 9))
    assert blocked == ["host.example", "192.0.2.1", "192.0.2.1"]  # would fail this test at teardown
    blocked.clear()


def test_this_machine_and_address_literals_stay_usable(_no_real_network):
    assert socket.getaddrinfo("192.0.2.1", 80)  # a literal needs no DNS (the web tool's private-range check)
    assert socket.getaddrinfo("localhost", 80)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as client:
            client.connect(server.getsockname())
    assert _no_real_network == []
