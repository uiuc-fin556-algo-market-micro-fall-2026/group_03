"""Coverage of the combined forecast interval over many generated seeds (phase-4.md §4c; user
request in session 4c). Never reads ``truth/``.

The checked interval is the whole forecast: research prior + passed market evidence + the
probability band, drawn by Monte Carlo (``aggregation: bayesian``). Per seed of the 4b test world
(``coverage_world``, 150 seeds, one driver ``SENATE_D``, targets ``SYN_ENRG`` with a planted beta
of -0.08 and ``SYN_NUL1`` with none; beta in return per 1.00 change in probability):

- ``as_of`` is one hour before the result is published; the attributor runs on the history up
  to ``as_of``; the probability and band come from the quotes at ``as_of`` (venue of record A).
- **True value** (return over the horizon, measured from just before the outcome is known): the
  planted beta times the probability jump at the reveal, ``beta * (1[yes] - p_ref)``, with
  ``p_ref`` venue A's ``last`` at ``as_of`` (what the generator prices the target on) and the
  outcome the dataset's published resolution. So the true cells are ``beta (1 - p_ref)`` (yes)
  and ``-beta p_ref`` (no), and the true gap is beta.
- **Honest prior** (Q1): a simulated analyst whose cell means are the true cells plus seeded
  ``N(0, 0.03^2)`` noise and who states sd 0.03.
- **Mis-specified prior** (user request): means shrunk to a quarter of the true cells (biased
  toward zero) with sd 0.005 (too narrow), like phase 2's real analysts. Strong market evidence
  must still pull the gap most of the way (median share >= 0.5) to the planted beta. Without a
  floor it did not (median 0.39), so the shipped ``analysis.min_prior_sd`` (0.02) floors research
  cells' sd when they are combined; both priors run with that default.

Numbers are printed (``-s``) and recorded in docs/decisions.md "Combined interval coverage".
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from statistics import median
from typing import Any

import numpy as np
import pytest
from coverage_world import PLANTED, dataset, load

from harness.agents.probabilities import driver_probabilities, probability_bands
from harness.core.models import (
    EFFECT_UNITS,
    Claim,
    DriverMarket,
    ImpactEstimate,
    ImpactTarget,
    MarketEvidence,
)
from harness.core.scenario_config import AnalysisSettings
from harness.data.filestore import FileStoreAdapter
from harness.quant.aggregate import Driver, aggregate
from harness.quant.attribution import attribute
from harness.quant.bayesian import BayesInputs
from harness.quant.joint import IndependentOutcomes

SEEDS = range(150)
AS_OF = datetime(2026, 7, 31, 5, tzinfo=UTC)  # one hour before resolution_published_at
LATER = datetime(2026, 7, 31, 21, tzinfo=UTC)
CID, VENUE = "SENATE_D", "VENUE_A"
DRIVER = Driver(CID, "out_yes", "out_no")
HONEST_SD = 0.03
BIASED_SHRINK, BIASED_SD = 0.25, 0.005
MC_DRAWS = 20_000
FLOOR = AnalysisSettings().min_prior_sd  # the shipped default (0.02 return)
NEUTRAL_SD = AnalysisSettings().neutral_prior_sd

CLAIM = Claim(
    id="clm_cov",
    created_at=AS_OF,
    text="t",
    source_id="doc_cov",
    source_url="synthetic://doc_cov",
    quoted_span="quoted words here",
    retrieved_at=AS_OF,
    published_at=AS_OF,
    confidence=0.8,
)
MARKET = DriverMarket(
    id=f"mkt_{CID}",
    created_at=AS_OF,
    contract_id=CID,
    venue=VENUE,
    title=CID,
    outcome_id="out_yes",
    resolves_at=LATER,
)


@dataclass(frozen=True)
class SeedCase:
    seed: int
    ticker: str
    p: float  # venue of record, at as_of
    p_ref: float  # venue A last at as_of
    outcome_yes: bool
    bayes: dict[str, Any]
    evidence: MarketEvidence | None

    @property
    def beta(self) -> float:
        return PLANTED[self.ticker]

    @property
    def true_cells(self) -> tuple[float, float]:
        return self.beta * (1 - self.p_ref), -self.beta * self.p_ref

    @property
    def truth(self) -> float:
        yes, no = self.true_cells
        return yes if self.outcome_yes else no


def evidence(ticker: str, a: Any) -> MarketEvidence | None:
    if not a.passed:
        return None
    return MarketEvidence(
        id=f"mev_tgt_{ticker}_{CID}",
        created_at=AS_OF,
        target_id=f"tgt_{ticker}",
        contract_id=CID,
        venue=VENUE,
        as_of=AS_OF,
        lookback_start=AS_OF - timedelta(days=60),
        status="passed",
        move_past_threshold=True,
        residual_significant=True,
        placebo_clear=True,
        move_pts=a.move_pts,
        beta=a.beta,
        se=a.se,
        placebo_p=a.placebo_p,
    )


@pytest.fixture(scope="module")
def cases(tmp_path_factory: pytest.TempPathFactory) -> list[SeedCase]:
    root = tmp_path_factory.mktemp("combined")
    out = []
    for seed in SEEDS:
        data = FileStoreAdapter(dataset(root, seed))
        p = driver_probabilities(data, [MARKET], AS_OF)[CID].p
        assert p is not None
        p_ref = data.markets.get_snapshot(CID, as_of=AS_OF)[VENUE].last
        assert p_ref is not None
        [info] = [
            c
            for c in data.markets.list_contracts(as_of=LATER)
            if (c.contract_id, c.venue) == (CID, VENUE)
        ]
        assert (
            info.resolution is not None
            and info.resolved_at is not None
            and info.resolved_at > AS_OF
        )
        bands = probability_bands(data, [MARKET], AS_OF, {CID: p}, fallback_spread=0.10)
        for ticker, s in load(root, seed, as_of=AS_OF).items():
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
            out.append(
                SeedCase(
                    seed,
                    ticker,
                    p,
                    p_ref,
                    info.resolution == "yes",
                    {"bands": bands},
                    evidence(ticker, a),
                )
            )
    return out


def estimates(ticker: str, means: tuple[float, float], sd: float) -> list[ImpactEstimate]:
    return [
        ImpactEstimate(
            id=f"est_{ticker}_{oid}",
            created_at=AS_OF,
            outcome_id=oid,
            target_id=f"tgt_{ticker}",
            status="estimated",
            mean=m,
            sd=sd,
            horizon=timedelta(days=1),
            claim_ids=[CLAIM.id],
            method="simulated analyst",
        )
        for oid, m in zip(("out_yes", "out_no"), means, strict=True)
    ]


def forecast(
    c: SeedCase, means: tuple[float, float], sd: float, min_prior_sd: float | None = FLOOR
):  # type: ignore[no-untyped-def]
    target = ImpactTarget(
        id=f"tgt_{c.ticker}", created_at=AS_OF, target_id=c.ticker, kind="asset", ticker=c.ticker
    )
    return aggregate(
        scenario_id=f"scn_cov_{c.seed}",
        as_of=AS_OF,
        targets=[target],
        drivers=[DRIVER],
        probabilities={CID: c.p},
        estimates=estimates(c.ticker, means, sd),
        claims={CLAIM.id: CLAIM},
        aggregation="bayesian",
        bayes=BayesInputs(
            bands=c.bayes["bands"],
            joint=IndependentOutcomes(),  # one driver
            market_evidence=[c.evidence] if c.evidence else [],
            mc_draws=MC_DRAWS,
            neutral_prior_sd=NEUTRAL_SD,
            min_prior_sd=min_prior_sd,
        ),
    )


def honest_means(c: SeedCase) -> tuple[float, float]:
    rng = np.random.default_rng(10_000 + c.seed * 7 + (c.ticker == "SYN_NUL1"))
    yes, no = c.true_cells
    e = rng.normal(0.0, HONEST_SD, 2)
    return yes + float(e[0]), no + float(e[1])


def _covers(lo: float, hi: float, x: float) -> bool:
    return lo <= x <= hi


@pytest.fixture(scope="module")
def honest(cases: list[SeedCase]) -> dict[str, dict[str, float]]:
    out: dict[str, dict[str, float]] = {}
    for t in PLANTED:
        mine = [c for c in cases if c.ticker == t]
        hits = {0.5: 0, 0.8: 0, 0.95: 0}
        gap_hits = combined = 0
        for c in mine:
            r = forecast(c, honest_means(c), HONEST_SD)
            f = r.forecasts[0]
            assert f.status == "estimated" and f.units == EFFECT_UNITS
            for i in f.intervals:
                hits[i.level] += _covers(i.low, i.high, c.truth)
            yes = r.cells[("out_yes", f"tgt_{t}")]
            no = r.cells[("out_no", f"tgt_{t}")]
            assert yes.mean is not None and no.mean is not None
            gap = yes.mean - no.mean
            gap_sd = yes.gap_sd if yes.gap_sd is not None else (yes.sd**2 + no.sd**2) ** 0.5  # type: ignore[operator]
            gap_hits += abs(gap - c.beta) <= 1.2816 * gap_sd
            combined += c.evidence is not None
        n = len(mine)
        out[t] = {
            "coverage_50": hits[0.5] / n,
            "coverage_80": hits[0.8] / n,
            "coverage_95": hits[0.95] / n,
            "gap_coverage_80": gap_hits / n,
            "share_with_market_evidence": combined / n,
            "n": n,
        }
    print("combined forecast coverage (honest prior):", json.dumps(out))  # shown with -s
    return out


@pytest.mark.parametrize("ticker", sorted(PLANTED))
def test_80_percent_combined_intervals_cover_the_true_value(
    honest: dict[str, dict[str, float]], ticker: str
) -> None:
    assert 0.75 <= honest[ticker]["coverage_80"] <= 0.85, honest


def pull(c: SeedCase, min_prior_sd: float | None) -> float:
    yes_t, no_t = c.true_cells
    r = forecast(c, (BIASED_SHRINK * yes_t, BIASED_SHRINK * no_t), BIASED_SD, min_prior_sd)
    yes, no = r.cells[("out_yes", f"tgt_{c.ticker}")], r.cells[("out_no", f"tgt_{c.ticker}")]
    assert yes.mean is not None and no.mean is not None
    prior_gap = BIASED_SHRINK * (yes_t - no_t)
    return (prior_gap - (yes.mean - no.mean)) / (prior_gap - c.beta)


@pytest.fixture(scope="module")
def biased(cases: list[SeedCase]) -> dict[str, Any]:
    strong = [c for c in cases if c.ticker == "SYN_ENRG" and c.evidence is not None]
    out: dict[str, Any] = {"n_passed": len(strong)}
    floors = (
        ("no_floor", None),
        ("min_prior_sd_0.01", 0.01),
        ("default", FLOOR),
        ("min_prior_sd_0.03", 0.03),
    )
    for label, floor in floors:
        pulls = [pull(c, floor) for c in strong]
        out[label] = {"median_pull": median(pulls), "min_pull": min(pulls)}
    print("mis-specified prior, share of the way to the planted beta:", json.dumps(out))
    return out


def test_strong_market_evidence_pulls_a_biased_narrow_prior_most_of_the_way(
    biased: dict[str, Any],
) -> None:
    assert biased["n_passed"] >= 100, biased
    # Without a floor the narrow prior holds the gap back (median pull 0.39 when measured in 4c),
    # which is why min_prior_sd exists; with the shipped default it must be pulled most of the way.
    assert biased["default"]["median_pull"] >= 0.5, biased
    assert biased["no_floor"]["median_pull"] < biased["default"]["median_pull"], biased
