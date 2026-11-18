"""A small generated world for the evaluation-harness tests (imported by bare name).

The committed mini fixture spans three days, too short for the attributor's history, so these
tests generate a ~34-day variant of the ``mini`` config into a temporary directory: the same
four targets and drivers, one debate jump, one single-driver scandal, one macro shock, the
result published at the end.
Synthetic only; nothing is committed. 34 days: with Holm across 4 targets (4g) the shift placebo
needs about 80 eligible shifts before any p can reach alpha / 4; the tests use seed 1.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from harness.synthetic.config import JumpDay, ShockDay, SyntheticConfig
from harness.synthetic.configs import MINI, _drivers

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def _utc(m: int, d: int, h: int = 0) -> datetime:
    return datetime(2026, m, d, h, tzinfo=UTC)


EVAL_WORLD: SyntheticConfig = MINI.model_copy(
    update={
        "name": "eval_world",
        "seed": 0,
        "start": _utc(10, 1),
        "end": _utc(11, 4, 21),
        "resolution_published_at": _utc(11, 4, 6),
        "drivers": _drivers(gov_b_opens=_utc(10, 20), gov_lag=timedelta(0)),
        "jump_days": [
            JumpDay(
                at=_utc(10, 20, 15),
                kind="debate",
                jump_sd={"HOUSE_D": 0.5, "SENATE_D": 0.5, "GOV_XX": 0.6},
            ),
            # a move of one driver alone: with every driver in one regression (4f), a jump
            # shared by all drivers cannot separate their effects
            JumpDay(at=_utc(10, 28, 15), kind="scandal", jump_sd={"HOUSE_D": 0.6}),
        ],
        "shock_days": [
            ShockDay(
                at=_utc(10, 22, 15),
                factor_size={"MKT": 0.006, "RATES": 0.004},
                driver_size={"HOUSE_D": 0.25},
            )
        ],
    }
)


def scenario_file(tmp: Path, *, verify: bool = True) -> Path:
    """The mini test scenario with ``aggregation: bayesian`` (and verification) switched on."""
    text = (FIXTURES / "scenarios" / "mini_synthetic.yaml").read_text()
    text += "  aggregation: bayesian\n"
    if verify:
        text += "verify:\n  enabled: true\n"
    path = tmp / "eval_scenario.yaml"
    path.write_text(text)
    return path
