"""The four design checks (design §15, phase-4.md §4e) on hand-built records. No I/O, no truth."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from harness.eval.checks import (
    Z80,
    CellRecord,
    EvidenceVersionRecord,
    ForecastRecord,
    ShockBar,
    confounding,
    coverage,
    forecast_hits,
    gap_hits,
    null_control,
    raw_beta_hits,
    recovery,
    unselected_gap_hits,
    zero_cells,
)

T0 = datetime(2026, 10, 1, 14, tzinfo=UTC)


def cell(**kw: object) -> CellRecord:
    base: dict[str, object] = dict(
        seed=0,
        ticker="T_EFF",
        contract_id="C1",
        role="effect",
        planted=-0.08,
        status="passed",
        accepted=True,
        failed=(),
        beta=-0.08,
        se=0.02,
        gap_mean=-0.08,
        gap_sd=0.02,
        n_windows=2,
    )
    base.update(kw)
    return CellRecord(**base)  # type: ignore[arg-type]


def null_cell(**kw: object) -> CellRecord:
    base: dict[str, object] = dict(
        ticker="T_NUL",
        role="null",
        planted=0.0,
        status="no_detectable_market_evidence",
        accepted=False,
        failed=("placebo_clear",),
        beta=0.001,
        gap_mean=None,
        gap_sd=None,
    )
    base.update(kw)
    return cell(**base)


# ------------------------------------------------------------------ recovery


def test_recovery_passes_when_every_effect_is_found_with_the_right_sign() -> None:
    cells = [cell(seed=s, gap_mean=-0.08 + (0.01 if s % 3 else 0.03)) for s in range(10)]
    r = recovery(cells, exclude=set())
    # seeds 0, 3, 6, 9 miss by 0.03 (> 1 se = 0.02): 6 of 10 within, share 0.60 = the line
    assert r.passed
    assert r.summary["n"] == 10
    assert r.summary["within_1se"] == 6
    assert r.summary["outside_1se"] == 4
    assert r.summary["wrong_sign"] == 0 and r.summary["missed"] == 0


def test_recovery_fails_on_a_missed_effect() -> None:
    cells = [cell(seed=s) for s in range(9)] + [
        cell(
            seed=9,
            status="no_detectable_market_evidence",
            accepted=False,
            gap_mean=None,
            gap_sd=None,
        )
    ]
    r = recovery(cells, exclude=set())
    assert not r.passed
    assert r.summary["missed"] == 1
    assert "missed" in r.summary["reasons"][0]


def test_recovery_fails_on_a_wrong_sign() -> None:
    cells = [cell(seed=s) for s in range(9)] + [cell(seed=9, gap_mean=0.01)]
    r = recovery(cells, exclude=set())
    assert not r.passed and r.summary["wrong_sign"] == 1


def test_recovery_fails_below_the_within_share() -> None:
    cells = [cell(seed=s, gap_mean=-0.15) for s in range(10)]  # right sign, all > 1 se
    r = recovery(cells, exclude=set(), min_within_share=0.60)
    assert not r.passed and r.summary["within_share"] == 0.0


def test_recovery_ignores_zero_cells_and_the_excluded_target() -> None:
    cells = [cell(), null_cell(), cell(ticker="T_WEAK", status="none", gap_mean=None)]
    r = recovery(cells, exclude={"T_WEAK"})
    assert r.summary["n"] == 1 and r.passed


def test_recovery_counts_an_unaccepted_pass_as_missed() -> None:
    r = recovery([cell(accepted=False, gap_mean=None, gap_sd=None)], exclude=set())
    assert r.summary["missed"] == 1 and not r.passed


# ------------------------------------------------------------------ null control


def test_null_control_passes_when_no_null_cell_has_accepted_evidence() -> None:
    r = null_control([null_cell(seed=s) for s in range(5)] + [cell()], null_tickers={"T_NUL"})
    assert r.passed and r.summary["n"] == 5 and r.summary["false_passes"] == 0


def test_null_control_is_judged_as_a_rate() -> None:
    bad = dict(status="passed", accepted=True, gap_mean=0.03, gap_sd=0.01)
    cells = [null_cell(seed=s) for s in range(19)] + [null_cell(seed=19, **bad)]
    r = null_control(cells, null_tickers={"T_NUL"})  # 1 of 20 = 5%: at the line
    assert r.passed and r.summary["false_passes"] == 1 and r.summary["rate"] == 0.05
    assert r.summary["false_pass_cells"] == [{"seed": 19, "ticker": "T_NUL", "contract_id": "C1"}]
    worse = cells + [null_cell(seed=20, **bad)]  # 2 of 21 = 9.5%
    assert not null_control(worse, null_tickers={"T_NUL"}).passed
    assert not null_control(cells, null_tickers={"T_NUL"}, max_rate=0.0).passed


def test_zero_cells_diagnostic_counts_every_zero_cell() -> None:
    cells = [
        null_cell(),
        cell(
            planted=0.0, contract_id="C2", status="passed", accepted=True
        ),  # effect target, zero cell
        cell(),
    ]
    z = zero_cells(cells)
    assert z["n"] == 2 and z["passed"] == 1
    assert z["by_kind"]["null_target"] == {"n": 1, "passed": 0}
    assert z["by_kind"]["zero_cell_of_effect_target"] == {"n": 1, "passed": 1}


# ------------------------------------------------------------------ coverage


def test_coverage_band() -> None:
    assert coverage("x", [True] * 8 + [False] * 2).passed
    assert not coverage("x", [True] * 9 + [False]).passed
    assert not coverage("x", [True] * 7 + [False] * 3).passed
    assert coverage("x", [True] * 75 + [False] * 25).passed
    assert coverage("x", [True] * 85 + [False] * 15).passed
    empty = coverage("x", [])
    assert not empty.passed and empty.summary["n"] == 0


def test_raw_beta_hits_use_the_80pct_normal_interval_on_every_cell() -> None:
    inside = cell(beta=-0.08 + 1.2 * 0.02, status="no_detectable_market_evidence", accepted=False)
    outside = cell(beta=-0.08 + 1.4 * 0.02)
    no_number = cell(beta=None, se=None, status="insufficient_data")
    assert raw_beta_hits([inside, outside, no_number]) == [True, False]
    assert 1.2 < Z80 < 1.4


def test_gap_hits_only_where_evidence_was_combined() -> None:
    a = cell(gap_mean=-0.08 + 1.2 * 0.02)
    b = cell(gap_mean=-0.08 - 1.4 * 0.02)
    c = cell(gap_mean=None, gap_sd=None, accepted=False)
    assert gap_hits([a, b, c]) == [True, False]


def test_forecast_hits_need_a_number() -> None:
    base = ForecastRecord(
        seed=0,
        ticker="T",
        role="effect",
        arm="b_honest",
        floor=0.02,
        status="estimated",
        mean=0.0,
        low=-0.01,
        high=0.02,
        true_value=0.01,
    )
    assert forecast_hits(
        [
            base,
            replace(base, true_value=0.05),
            replace(base, status="no_detectable_effect", low=None, high=None, mean=None),
        ]
    ) == [True, False]


# ------------------------------------------------------------------ confounding


def version(**kw: object) -> EvidenceVersionRecord:
    base: dict[str, object] = dict(
        seed=0,
        ticker="T_EFF",
        contract_id="C1",
        version=1,
        as_of=T0 + timedelta(days=5),
        lookback_start=T0 - timedelta(days=60),
        status="passed",
        window_bars=(T0 + timedelta(hours=1), T0 + timedelta(hours=2), T0 + timedelta(hours=3)),
        excluded_bars=(T0,),
    )
    base.update(kw)
    return EvidenceVersionRecord(**base)  # type: ignore[arg-type]


def test_confounding_passes_when_the_shock_bar_is_excluded() -> None:
    r = confounding([version(), version(version=2)], [ShockBar(seed=0, bar_ts=T0)])
    assert r.passed
    assert r.summary["shock_bars_in_lookback"] == 2 and r.summary["shock_bars_excluded"] == 2
    assert r.summary["unique_shock_bars_seen"] == 1
    assert r.summary["unique_shock_bars_past_threshold"] == 0


def test_confounding_fails_when_a_passed_version_kept_a_shock_bar_past_the_threshold() -> None:
    bar = T0 + timedelta(days=1)
    quiet = version(version=1)
    big = version(version=2, big_move_bars=(bar,), window_bars=())
    r = confounding([quiet, big], [ShockBar(seed=0, bar_ts=bar)])
    assert not r.passed  # 4f: kept in the regression sample of a passed version
    assert r.summary["unique_shock_bars_unflagged_past_threshold"] == 1
    assert r.summary["unique_shock_bars_past_threshold"] == 1
    excluded = version(version=2, big_move_bars=(bar,), excluded_bars=(bar,), window_bars=())
    assert confounding([excluded], [ShockBar(seed=0, bar_ts=bar)]).passed
    failed = version(status="no_detectable_market_evidence", big_move_bars=(bar,), window_bars=())
    r = confounding([failed], [ShockBar(seed=0, bar_ts=bar)])
    assert r.passed and r.summary["other_versions_with_shock_window"] == 1


def test_confounding_fails_when_a_passed_window_contains_a_shock_bar() -> None:
    shock = ShockBar(seed=0, bar_ts=T0 + timedelta(hours=2))
    r = confounding([version()], [shock])
    assert not r.passed and r.summary["passed_versions_with_shock_window"] == 1


def test_confounding_ignores_failed_versions_but_reports_them() -> None:
    shock = ShockBar(seed=0, bar_ts=T0 + timedelta(hours=2))
    r = confounding([version(status="no_detectable_market_evidence")], [shock])
    assert r.passed and r.summary["other_versions_with_shock_window"] == 1


def test_confounding_matches_seeds_and_lookbacks() -> None:
    other_seed = ShockBar(seed=1, bar_ts=T0 + timedelta(hours=2))
    too_old = ShockBar(seed=0, bar_ts=T0 - timedelta(days=90))
    r = confounding([version()], [other_seed, too_old])
    assert r.passed and r.summary["shock_bars_in_lookback"] == 0


@pytest.mark.parametrize("status", ["passed", "insufficient_data"])
def test_confounding_reports_unflagged_shock_bars(status: str) -> None:
    shock = ShockBar(seed=0, bar_ts=T0 + timedelta(days=1))  # in the lookback, not excluded
    r = confounding([version(status=status)], [shock])
    assert r.passed and r.summary["shock_bars_not_flagged"] == 1


def test_unselected_gap_hits_count_every_effect_cell() -> None:
    passed = cell(unselected_gap_mean=-0.08, unselected_gap_sd=0.02)
    missed = cell(accepted=False, gap_mean=None, unselected_gap_mean=-0.03, unselected_gap_sd=0.02)
    zero = null_cell(unselected_gap_mean=0.0, unselected_gap_sd=0.02)
    assert unselected_gap_hits([passed, missed, zero]) == [True, False]
    assert unselected_gap_hits([passed, missed, zero], effect_only=False) == [True, False, True]
