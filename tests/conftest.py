"""Repo-wide test guards.

CLAUDE.md rule 7: tests never hit the network or a real LLM. Every test runs with outbound
internet sockets disabled; local (Unix-domain) sockets still work.

Tests run in parallel (``make test`` = ``pytest -q -n auto``, pytest-xdist): every test writes
only under its own ``tmp_path`` / ``tmp_path_factory`` directory, never into the repo, and every
random draw is seeded.
"""

from __future__ import annotations

import socket
from collections.abc import Iterator
from typing import Any

import pytest
from hypothesis import settings

# Repeatable Hypothesis runs, also under pytest-xdist: examples are a fixed function of each test
# (derandomize) and no example database is shared between parallel workers.
settings.register_profile("harness", derandomize=True, database=None)
settings.load_profile("harness")


class NetworkBlocked(RuntimeError):
    pass


@pytest.fixture(autouse=True)
def _no_network(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    real_connect = socket.socket.connect

    def connect(self: socket.socket, address: Any) -> Any:
        if self.family in (socket.AF_INET, socket.AF_INET6):
            raise NetworkBlocked(f"tests must not use the network (tried {address!r})")
        return real_connect(self, address)

    def create_connection(address: Any, *args: Any, **kwargs: Any) -> Any:
        raise NetworkBlocked(f"tests must not use the network (tried {address!r})")

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket, "create_connection", create_connection)
    yield
