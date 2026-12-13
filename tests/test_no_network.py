"""The suite-wide guard in conftest.py: tests never look up or connect to a non-local host."""

import socket

import pytest


def test_lookup_of_a_real_host_is_refused_and_recorded(_no_real_network):
    with pytest.raises(OSError, match="look up"):
        socket.getaddrinfo("example.com", 443)
    assert _no_real_network == ["example.com"]
    _no_real_network.clear()  # expected here; anywhere else the leftover entry fails the test


def test_connect_to_a_public_address_is_refused(_no_real_network):
    with socket.socket() as s, pytest.raises(OSError, match="connect"):
        s.connect(("192.0.2.1", 9))
    assert _no_real_network == ["192.0.2.1"]
    _no_real_network.clear()


def test_local_and_literal_lookups_still_work(_no_real_network):
    assert socket.getaddrinfo("127.0.0.1", 80)
    assert socket.getaddrinfo("192.0.2.1", 80)  # parsing a literal sends nothing
    with socket.socket() as server, socket.socket() as client:
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        client.connect(server.getsockname())
    assert _no_real_network == []
