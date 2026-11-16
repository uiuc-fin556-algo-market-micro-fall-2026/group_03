"""Sanity tests of the synthetic generator (phase-1.md §1c).

These check the *generator*, using its sealed ground truth (tests may read it; the harness may not).
Statistical rules agreed for session 1c (docs/decisions.md, "Tolerances of the generator
sanity tests"):
- recovery: every planted beta has the right sign and is within 3 se; >= 80% are within 2 se;
- nulls: <= 15% of (null target, driver, seed) betas are significant at 5%, and no null target is
  significant in most seeds;
- weak target: the expected |t| from the true parameters, and the mean realized |t|, lie in
  the band.
"""

from __future__ import annotations

import hashlib
import math
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from harness.data.filestore import FileStoreAdapter
from harness.data.schema import TABLE_PATHS, read_table
from harness.synthetic.config import SyntheticConfig, with_seed
from harness.synthetic.configs import MIDTERMS_V1, MINI
from harness.synthetic.truth import Truth, read_bar_inputs, read_truth

FAR = datetime(2100, 1, 1, tzinfo=UTC)
EARLY = datetime(2000, 1, 1, tzinfo=UTC)
Z_95 = 1.959964


def _hashes(root: Path) -> dict[str, str]:
    return {
        str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


# ------------------------------------------------------------------ determinism


def test_same_seed_gives_identical_files(
    tmp_path: Path, generate_once: Callable[[SyntheticConfig], Path]
) -> None:
    from harness.synthetic.generator import generate

    for config in (MINI, MIDTERMS_V1):
        again = tmp_path / config.name
        generate(config, again)
        first = _hashes(generate_once(config))
        assert first == _hashes(again)
        assert "truth/truth.json" in first and TABLE_PATHS["quotes"] in first


def test_different_seed_gives_different_tables(
    generate_once: Callable[[SyntheticConfig], Path],
) -> None:
    a = _hashes(generate_once(MINI))
    b = _hashes(generate_once(with_seed(MINI, MINI.seed + 1)))
    for name in ("quotes", "bars", "factors", "documents"):
        assert a[TABLE_PATHS[name]] != b[TABLE_PATHS[name]], name


def test_refuses_a_non_empty_folder(tmp_path: Path) -> None:
    from harness.synthetic.generator import generate

    (tmp_path / "x.txt").write_text("keep me")
    with pytest.raises(FileExistsError):
        generate(MINI, tmp_path)
    assert (tmp_path / "x.txt").read_text() == "keep me"


# ------------------------------------------------------------------ canonical format


def test_output_loads_through_the_adapter(midterms: dict[int, Path]) -> None:
    root = midterms[MIDTERMS_V1.seed]
    for name in TABLE_PATHS:
        read_table(root, name)  # validates every table against the canonical schema
    src = FileStoreAdapter(root)
    m = src.manifest
    assert (m.source, m.seed, m.dataset_id) == ("synthetic", MIDTERMS_V1.seed, "midterms_v1")
    assert (m.coverage_start, m.coverage_end) == (MIDTERMS_V1.start, MIDTERMS_V1.end)
    contracts = src.markets.list_contracts(as_of=FAR)
    assert {(c.contract_id, c.venue) for c in contracts} == {
        (d.contract_id, v.venue) for d in MIDTERMS_V1.drivers for v in d.venues
    }
    for t in MIDTERMS_V1.targets:
        assert len(src.prices.get_bars(t.ticker, EARLY, as_of=FAR)) > 700
    factors = src.prices.get_factor_returns(
        [f.factor_id for f in MIDTERMS_V1.factors], EARLY, as_of=FAR
    )
    assert set(factors["factor_id"]) == {f.factor_id for f in MIDTERMS_V1.factors}


def test_quotes_hourly_and_bars_in_equity_hours(midterms: dict[int, Path]) -> None:
    root = midterms[MIDTERMS_V1.seed]
    quotes = read_table(root, "quotes").to_pandas()
    for _, g in quotes.groupby(["contract_id", "venue"]):
        steps = g["ts"].sort_values().diff().dropna().unique()
        assert list(steps) == [pd.Timedelta(hours=1)]
    bars = read_table(root, "bars").to_pandas()
    ts = pd.DatetimeIndex(bars["ts"].unique())
    assert (ts.day_of_week < 5).all()
    minutes = ts.hour * 60 + ts.minute
    assert ((minutes > 13 * 60 + 30) & (minutes <= 20 * 60)).all()
    assert len(set(zip(ts.hour, ts.minute, strict=True))) == 7  # 7 bars a day
    factors = read_table(root, "factors").to_pandas()
    assert set(factors["ts"]) == set(bars["ts"])


def test_venue_b_tracks_venue_a_within_the_gap(midterms: dict[int, Path]) -> None:
    quotes = read_table(midterms[MIDTERMS_V1.seed], "quotes").to_pandas()
    wide = quotes.pivot_table(index=["ts", "contract_id"], columns="venue", values="last")
    gap = (wide["VENUE_B"] - wide["VENUE_A"]).dropna()
    assert gap.abs().max() <= MIDTERMS_V1.venue_b_gap_max + 1e-9
    assert gap.abs().mean() > 0.005  # a real gap, not noise around zero


def test_thin_liquidity_widens_spreads_and_empties_the_book(midterms: dict[int, Path]) -> None:
    quotes = read_table(midterms[MIDTERMS_V1.seed], "quotes").to_pandas()
    empty = quotes["bid"].isna()
    assert empty.any() and (quotes.loc[empty, "ask"].isna()).all()
    assert (quotes.loc[empty, "volume"] < MIDTERMS_V1.thin_volume).all()
    book = quotes[~empty]
    spread = book["ask"] - book["bid"]
    low = book["volume"] < book["volume"].quantile(0.2)
    assert spread[low].mean() > spread[~low].mean()


def test_resolutions_match_truth(midterms: dict[int, Path]) -> None:
    for root in midterms.values():
        truth = read_truth(root)
        contracts = read_table(root, "contracts").to_pandas()
        for row in contracts.itertuples():
            d = truth.drivers[row.contract_id]
            assert row.resolution == d.outcome
            assert row.resolved_at.to_pydatetime() == d.resolution_published_at[row.venue]


def test_mini_edge_cases(mini_generated: Path) -> None:
    """The fixture config exercises what the data-layer tests need."""
    contracts = read_table(mini_generated, "contracts").to_pandas()
    gov = contracts[contracts["contract_id"] == "GOV_XX"]
    assert gov["resolution"].isna().all()  # published after the dataset ends
    assert (gov["opens_at"] > MINI.start).any()  # VENUE_B opens late
    house = contracts[contracts["contract_id"] == "HOUSE_D"].set_index("venue")
    assert house.loc["VENUE_A", "resolved_at"] < house.loc["VENUE_B", "resolved_at"]
    quotes = read_table(mini_generated, "quotes").to_pandas()
    assert quotes["bid"].isna().any()
    truth = read_truth(mini_generated)
    assert truth.drivers["GOV_XX"].outcome in ("yes", "no")  # the truth still knows it


# ------------------------------------------------------------------ oracle regression


def _oracle(root: Path, truth: Truth) -> dict[str, tuple[np.ndarray, np.ndarray, int]]:
    """OLS of each target's bar returns on the true Δp and true factors, shock days excluded.

    Returns ticker -> (coefficients, standard errors, n) for the driver columns, in truth order.
    """
    inputs = read_bar_inputs(root).set_index("ts")
    bars = read_table(root, "bars").to_pandas()
    drivers = list(truth.drivers)
    factors = truth.factor_ids
    out = {}
    for ticker in truth.targets:
        b = bars[bars["ticker"] == ticker].set_index("ts")["close"].sort_index()
        ret = b.pct_change().iloc[1:]
        df = inputs.loc[ret.index].assign(ret=ret)
        df = df[~df["shock_day"]]
        x = np.column_stack(
            [np.ones(len(df))]
            + [df[f"dp_{d}"].to_numpy() for d in drivers]
            + [df[f"f_{f}"].to_numpy() for f in factors]
        )
        y = df["ret"].to_numpy()
        coef, *_ = np.linalg.lstsq(x, y, rcond=None)
        resid = y - x @ coef
        n, k = x.shape
        s2 = resid @ resid / (n - k)
        se = np.sqrt(np.diag(s2 * np.linalg.inv(x.T @ x)))
        out[ticker] = (coef[1 : 1 + len(drivers)], se[1 : 1 + len(drivers)], n)
    return out


@pytest.fixture(scope="module")
def oracle(
    midterms: dict[int, Path],
) -> dict[int, tuple[Truth, dict[str, tuple[np.ndarray, np.ndarray, int]]]]:
    out = {}
    for seed, root in midterms.items():
        truth = read_truth(root)
        out[seed] = (truth, _oracle(root, truth))
    return out


def test_oracle_recovers_planted_betas(
    oracle: dict[int, tuple[Truth, dict[str, tuple[np.ndarray, np.ndarray, int]]]],
) -> None:
    within_2se = []
    for seed, (truth, fits) in oracle.items():
        drivers = list(truth.drivers)
        for ticker, t in truth.targets.items():
            if t.role in ("null", "weak"):
                continue
            coef, se, _ = fits[ticker]
            for i, d in enumerate(drivers):
                true = t.beta[d]
                if true == 0.0:
                    continue
                err = abs(coef[i] - true) / se[i]
                assert np.sign(coef[i]) == np.sign(true), (seed, ticker, d, coef[i], true)
                assert err < 3.0, (seed, ticker, d, coef[i], true, se[i])
                within_2se.append(err < 2.0)
    assert len(within_2se) >= 5 * len(oracle)
    assert np.mean(within_2se) >= 0.8


def test_null_targets_show_no_effect(
    oracle: dict[int, tuple[Truth, dict[str, tuple[np.ndarray, np.ndarray, int]]]],
) -> None:
    significant: dict[str, list[bool]] = {}
    for truth, fits in oracle.values():
        for ticker in truth.null_targets:
            coef, se, _ = fits[ticker]
            hits = [bool(abs(c / s) > Z_95) for c, s in zip(coef, se, strict=True)]
            significant.setdefault(ticker, []).extend(hits)
    all_hits = [h for hits in significant.values() for h in hits]
    assert len(significant) == 3
    assert np.mean(all_hits) <= 0.15
    per_seed_any = {
        ticker: [
            any(abs(c / s) > Z_95 for c, s in zip(*fits[ticker][:2], strict=True))
            for _, fits in oracle.values()
        ]
        for ticker in significant
    }
    for ticker, flags in per_seed_any.items():
        assert sum(flags) <= len(flags) // 2, (ticker, flags)


def test_weak_target_is_genuinely_hard(
    midterms: dict[int, Path],
    oracle: dict[int, tuple[Truth, dict[str, tuple[np.ndarray, np.ndarray, int]]]],
) -> None:
    expected, realized = [], []
    for seed, (truth, fits) in oracle.items():
        weak = truth.targets[truth.low_snr_target]
        drivers = list(truth.drivers)
        (i,) = [k for k, d in enumerate(drivers) if weak.beta[d] != 0.0]
        coef, se, _ = fits[truth.low_snr_target]
        realized.append(abs(coef[i] / se[i]))
        expected.append(_expected_t(midterms[seed], truth, i))
    lo, hi = MIDTERMS_V1.weak_t_band
    assert lo <= float(np.mean(expected)) <= hi, expected
    assert lo <= float(np.mean(realized)) <= hi, realized


def _expected_t(root: Path, truth: Truth, i: int) -> float:
    """|beta| / se(beta) with the true noise sd and the realized design (no sampling noise)."""
    weak = truth.targets[truth.low_snr_target]
    inputs = read_bar_inputs(root).iloc[1:]
    inputs = inputs[~inputs["shock_day"]]
    x = np.column_stack(
        [np.ones(len(inputs))]
        + [inputs[f"dp_{d}"].to_numpy() for d in truth.drivers]
        + [inputs[f"f_{f}"].to_numpy() for f in truth.factor_ids]
    )
    var = weak.noise_sd**2 * np.linalg.inv(x.T @ x)[1 + i, 1 + i]
    return abs(weak.beta[list(truth.drivers)[i]]) / math.sqrt(var)


# ------------------------------------------------------------------ confounders and outcomes


def test_shock_days_move_market_and_driver_together(midterms: dict[int, Path]) -> None:
    for root in midterms.values():
        truth = read_truth(root)
        inputs = read_bar_inputs(root)
        on_shock = inputs[inputs["shock_day"]]
        assert len({t.date() for t in on_shock["ts"]}) == len(truth.shock_days) == 4
        corr = np.corrcoef(on_shock["f_MKT"], on_shock["dp_HOUSE_D"])[0, 1]
        assert corr > 0.5, corr
        # the shock bar itself is an outlier in both series
        sd_mkt = inputs["f_MKT"].std()
        typical_dp = inputs.loc[~inputs["shock_day"], "dp_HOUSE_D"].abs().median()
        for shock in truth.shock_days:
            bar = inputs[inputs["ts"] == pd.Timestamp(shock.bar_ts)].iloc[0]
            assert bar["ts"] > shock.at
            assert abs(bar["f_MKT"]) > 3 * sd_mkt
            assert abs(bar["dp_HOUSE_D"]) > 5 * typical_dp


def test_final_probabilities_are_not_foregone(midterms: dict[int, Path]) -> None:
    for root in midterms.values():
        truth = read_truth(root)
        quotes = read_table(root, "quotes").to_pandas()
        for cid, d in truth.drivers.items():
            assert 0.02 < d.final_prob < 0.98, (cid, d.final_prob)
            a = quotes[(quotes["contract_id"] == cid) & (quotes["venue"] == "VENUE_A")]
            last = a[a["ts"] < pd.Timestamp(truth.resolution_published_at)].iloc[-1]["last"]
            assert 0.02 < last < 0.98


def test_outcomes_vary_across_seeds(midterms: dict[int, Path]) -> None:
    outcomes = {tuple(d.outcome for d in read_truth(r).drivers.values()) for r in midterms.values()}
    assert len(outcomes) > 1


def test_jump_days_have_large_moves(midterms: dict[int, Path]) -> None:
    for root in midterms.values():
        truth = read_truth(root)
        for j in truth.jump_days:
            assert j.jumps, j
            assert set(j.jumps) <= set(truth.drivers)
        assert sorted(j.kind for j in truth.jump_days) == ["debate"] * 3 + ["scandal"] * 2


def test_bar_inputs_match_the_canonical_tables(midterms: dict[int, Path]) -> None:
    """The oracle's Δp is the change in venue A's ``last`` between bar times, as published."""
    root = midterms[MIDTERMS_V1.seed]
    inputs = read_bar_inputs(root).set_index("ts")
    quotes = read_table(root, "quotes").to_pandas()
    a = quotes[(quotes["contract_id"] == "HOUSE_D") & (quotes["venue"] == "VENUE_A")]
    last = a.set_index("ts")["last"].sort_index()
    ts = inputs.index
    at_bar = last.reindex(last.index.union(ts)).ffill().loc[ts]
    np.testing.assert_allclose(at_bar.diff().iloc[1:], inputs["dp_HOUSE_D"].iloc[1:], atol=1e-12)
    factors = read_table(root, "factors").to_pandas()
    mkt = factors[factors["factor_id"] == "MKT"].set_index("ts")["value_return"].sort_index()
    np.testing.assert_array_equal(mkt.to_numpy(), inputs["f_MKT"].to_numpy())
    assert inputs.index[0] - MIDTERMS_V1.start < timedelta(days=1)
