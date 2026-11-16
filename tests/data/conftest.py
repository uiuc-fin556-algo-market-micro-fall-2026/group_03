"""Shared fixtures for the data-layer tests."""

from __future__ import annotations

import os
import stat
from collections.abc import Iterator
from pathlib import Path

import pytest
from mini_builder import MiniSpec, build


@pytest.fixture(scope="session")
def mini(tmp_path_factory: pytest.TempPathFactory) -> Iterator[MiniSpec]:
    """The mini dataset, built once per session. Its sealed folder is made unreadable
    (unless running as root), so any accidental read of it fails loudly."""
    spec = build(tmp_path_factory.mktemp("mini") / "mini_dataset")
    sealed = spec.sealed_dir
    if os.geteuid() != 0:
        sealed.chmod(0)
    yield spec
    sealed.chmod(stat.S_IRWXU)


@pytest.fixture
def mini_copy(tmp_path: Path) -> MiniSpec:
    """A fresh, writable copy of the mini dataset, for tests that break files on purpose."""
    return build(tmp_path / "mini_dataset")
