"""Smoke test: the package imports and we are on the pinned Python version."""

import sys


def test_harness_imports() -> None:
    import harness

    assert harness.__name__ == "harness"


def test_python_is_312() -> None:
    assert sys.version_info[:2] == (3, 12)
