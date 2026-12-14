"""The suite-wide guard in conftest.py: tests may talk to this machine only."""

import socket

import pytest
from conftest import _is_local, _literal


def test_local_and_literal_hosts():
    assert all(_is_local(h) for h in ("localhost", "127.0.0.1", "127.0.0.53", "::1", "0.0.0.0", ""))
    assert not any(_is_local(h) for h in ("example.invalid", "10.0.0.1", "192.0.2.7", "2001:db8::1"))
    assert _literal("192.0.2.7") is not None and _literal("fe80::1%en0") is not None
    assert _literal("example.invalid") is None


def test_loopback_and_literal_lookups_still_work():
    assert socket.getaddrinfo("127.0.0.1", 80)
    assert socket.getaddrinfo("192.0.2.7", None)  # a literal: no DNS involved
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        with socket.create_connection(server.getsockname(), timeout=2):
            pass


def test_outside_lookup_and_connection_are_refused(no_real_network_attempts):
    with pytest.raises(RuntimeError, match="tried to resolve 'example.invalid'"):
        socket.getaddrinfo("example.invalid", 443)
    with socket.socket() as s, pytest.raises(RuntimeError, match="tried to connect to '192.0.2.7'"):
        s.connect(("192.0.2.7", 443))
    seen = list(no_real_network_attempts)
    no_real_network_attempts.clear()  # recorded for the teardown check; this test expects them
    assert seen == ["resolve example.invalid", "connect 192.0.2.7"]
