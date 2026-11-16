"""Generated datasets shared by the generator sanity tests (built once per test session)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from harness.synthetic.config import SyntheticConfig, with_seed
from harness.synthetic.configs import MIDTERMS_V1, MINI

# The default seed plus nine more: the sanity checks must hold across >= 5 seeds (phase-1.md).
# Ten, not five, so the seed-averaged checks (weak-target |t|) are not at the mercy of one draw.
# Fixed and never tuned to make a test pass. A dataset takes ~0.1 s to generate.
SEEDS = [MIDTERMS_V1.seed, *range(1, 10)]


@pytest.fixture(scope="session")
def generate_once(tmp_path_factory: pytest.TempPathFactory) -> Callable[[SyntheticConfig], Path]:
    """Generate a config into a session temp dir, caching by (name, seed)."""
    from harness.synthetic.generator import generate

    cache: dict[tuple[str, int], Path] = {}

    def run(config: SyntheticConfig) -> Path:
        key = (config.name, config.seed)
        if key not in cache:
            out = tmp_path_factory.mktemp(f"{config.name}_{config.seed}") / "dataset"
            generate(config, out)
            cache[key] = out
        return cache[key]

    return run


@pytest.fixture(scope="session")
def midterms(generate_once: Callable[[SyntheticConfig], Path]) -> dict[int, Path]:
    return {seed: generate_once(with_seed(MIDTERMS_V1, seed)) for seed in SEEDS}


@pytest.fixture(scope="session")
def mini_generated(generate_once: Callable[[SyntheticConfig], Path]) -> Path:
    return generate_once(MINI)
