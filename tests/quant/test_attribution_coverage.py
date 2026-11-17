"""Coverage of the attributor's beta over many generated seeds (phase-4.md §4b; user request).

150 seeds of a test-only generator config (``coverage_world``; never ``truth/``). Measured with
the default se (leverage-adjusted Newey-West, ``hac_hc3``); numbers in docs/decisions.md
"Market attributor". 80% intervals ``beta +- 1.2816 se`` must contain the planted beta
(return per 1.00 change in probability) 75-85% of the time, for the effect and the zero-beta
target. Also measured: how often each target passes all three conditions (the zero-beta
target's rate is the false-pass rate, which must stay at or below 5%).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from coverage_world import PLANTED, load

from harness.quant.align import BETA_UNITS
from harness.quant.attribution import attribute

SEEDS = range(150)
Z80 = 1.2816


@pytest.fixture(scope="module")
def results(tmp_path_factory: pytest.TempPathFactory) -> dict[str, dict[str, float]]:
    root = tmp_path_factory.mktemp("coverage")
    out = {t: {"cover": 0.0, "passed": 0.0, "n": 0.0} for t in PLANTED}
    for seed in SEEDS:
        for ticker, s in load(root, seed).items():
            a = attribute(
                s.returns,
                s.dp,
                s.factors,
                move_pts=float(s.dp.abs().max() * 100),
                min_move_pts=5.0,
                alpha=0.05,
                confound_factor_sd=3.0,
                window_bars=3,
                placebo_n=200,
                seed=seed,
            )
            assert a.beta_units == BETA_UNITS
            r = out[ticker]
            r["n"] += 1
            if a.beta is not None and a.se is not None:
                r["cover"] += abs(a.beta - PLANTED[ticker]) <= Z80 * a.se
            r["passed"] += a.passed
    rates = {
        t: {"coverage_80": r["cover"] / r["n"], "pass_rate": r["passed"] / r["n"]}
        for t, r in out.items()
    }
    print("attributor coverage over", len(SEEDS), "seeds:", json.dumps(rates))  # shown with -s
    (Path(root) / "coverage.json").write_text(json.dumps(rates))
    return rates


@pytest.mark.parametrize("ticker", sorted(PLANTED))
def test_80_percent_intervals_cover_the_planted_beta(
    results: dict[str, dict[str, float]], ticker: str
) -> None:
    assert 0.75 <= results[ticker]["coverage_80"] <= 0.85, results


def test_the_zero_beta_target_rarely_passes_all_three_conditions(
    results: dict[str, dict[str, float]],
) -> None:
    assert results["SYN_NUL1"]["pass_rate"] <= 0.05, results  # false-pass rate


def test_the_planted_effect_usually_passes(results: dict[str, dict[str, float]]) -> None:
    assert results["SYN_ENRG"]["pass_rate"] >= 0.8, results  # power
