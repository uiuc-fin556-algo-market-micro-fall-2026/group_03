"""dp_check: the mid-vs-last diagnostic (session 4g item 2). Data only; synthetic test world."""

from __future__ import annotations

from pathlib import Path

import pytest
from eval_world import EVAL_WORLD

from harness.eval.dp_check import check_dataset, summarise
from harness.synthetic.config import SyntheticConfig, with_seed
from harness.synthetic.generator import generate

WORLD = SyntheticConfig.model_validate(EVAL_WORLD.model_dump())


def test_runs_on_a_generated_dataset(tmp_path: Path) -> None:
    ds = tmp_path / "ds"
    generate(with_seed(WORLD, 1), ds)
    drivers = [d.contract_id for d in WORLD.drivers]
    tickers = [t.ticker for t in WORLD.targets]
    row = check_dataset(
        ds,
        drivers=drivers,
        tickers=tickers,
        factor_ids=[f.factor_id for f in WORLD.factors],
        effect_cells={("SYN_ENRG", "SENATE_D")},
    )
    assert set(row["drivers"]) == set(drivers)
    for d in row["drivers"].values():
        assert d["attenuation"] >= 0 and 0 <= d["share_bars_differ"] <= 1
    assert len(row["cells"]) == len(drivers) * len(tickers)
    assert sum(c["effect"] for c in row["cells"]) == 1
    s = summarise([row])
    assert s["datasets"] == 1 and isinstance(s["confirmed"], bool)


def _row(atten: float, dbeta: float) -> dict:  # type: ignore[type-arg]
    return {
        "drivers": {"D": {"attenuation": atten, "diff_max": 0.0, "share_bars_differ": 0.0}},
        "cells": [{"effect": True, "dbeta_over_se": dbeta}, {"effect": False, "dbeta_over_se": 9}],
    }


@pytest.mark.parametrize(
    ("atten", "dbeta", "confirmed"),
    [(0.001, 0.01, False), (0.02, 0.01, True), (0.001, 0.2, True)],
)
def test_the_decision_rule(atten: float, dbeta: float, confirmed: bool) -> None:
    assert summarise([_row(atten, dbeta)])["confirmed"] is confirmed
