"""Shared fixtures for the data-layer tests."""

from __future__ import annotations

import os
import stat
from collections.abc import Iterator
from pathlib import Path

import pytest
from fixture import MiniSpec, copy_to


@pytest.fixture(scope="session")
def mini(tmp_path_factory: pytest.TempPathFactory) -> Iterator[MiniSpec]:
    """A session copy of the committed mini dataset. Its sealed folder is made unreadable
    (unless running as root), so any accidental read of it fails loudly. The copy keeps the
    committed fixture itself untouched."""
    spec = copy_to(tmp_path_factory.mktemp("mini") / "mini_dataset")
    sealed = spec.sealed_dir
    assert sealed.is_dir()
    if os.geteuid() != 0:
        sealed.chmod(0)
    yield spec
    sealed.chmod(stat.S_IRWXU)


@pytest.fixture
def mini_copy(tmp_path: Path) -> MiniSpec:
    """A fresh, writable copy of the mini dataset, for tests that break files on purpose."""
    return copy_to(tmp_path / "mini_dataset")
