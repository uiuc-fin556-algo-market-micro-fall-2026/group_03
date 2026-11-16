"""The repo-wide network guard in ``tests/conftest.py`` is actually in force."""

from __future__ import annotations

import socket

import pytest


def test_outbound_connections_are_blocked() -> None:
    with pytest.raises(RuntimeError, match="must not use the network"):
        socket.create_connection(("192.0.2.1", 443), timeout=0.1)
    with (
        socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s,
        pytest.raises(RuntimeError, match="must not use the network"),
    ):
        s.connect(("192.0.2.1", 443))


def test_local_socketpairs_still_work() -> None:
    a, b = socket.socketpair()
    with a, b:
        a.sendall(b"ok")
        assert b.recv(2) == b"ok"
