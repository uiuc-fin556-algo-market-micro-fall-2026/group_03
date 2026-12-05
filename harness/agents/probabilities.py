"""Driver probabilities used by the aggregator (phase-2.md §2d).

ASSUMPTION (open question §16.1, docs/decisions.md "Aggregator: v1 rules"): the probability of
a driver is the mid ``(bid + ask) / 2`` of its latest quote on the venue of record at ``as_of``;
``last`` when a side is missing; none (the forecast is then pending) when there is no price.
Venues are never blended. Each probability keeps the quote it came from, for its footnote.

Phase 4c (``aggregation: bayesian``): :func:`bayes_inputs` gathers the probability bands, the
copula's history and the market evidence, all as visible at ``as_of``.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Literal

import pandas as pd

from harness.core.models import DriverMarket, MarketEvidence
from harness.core.scenario_config import AnalysisSettings
from harness.data.interfaces import DataSource, Quote
from harness.quant.align import probability_series
from harness.quant.band import ProbabilityBand, band_sd
from harness.quant.bayesian import BayesInputs
from harness.quant.joint import (
    CorrelationEstimate,
    GaussianCopula,
    IndependentOutcomes,
    JointOutcomeModel,
    logit_change_correlation,
)

if TYPE_CHECKING:
    from harness.store import StoreView

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class DriverProbability:
    contract_id: str
    venue: str
    p: float | None
    method: Literal["mid", "last"] | None
    quote_ts: datetime | None = None
    bid: float | None = None
    ask: float | None = None
    last: float | None = None
    note: str | None = None


def driver_probabilities(
    data: DataSource, markets: Sequence[DriverMarket], as_of: datetime
) -> dict[str, DriverProbability]:
    out: dict[str, DriverProbability] = {}
    for m in markets:
        q = data.markets.get_snapshot(m.contract_id, as_of=as_of).get(m.venue)
        if q is None:
            out[m.contract_id] = DriverProbability(
                contract_id=m.contract_id,
                venue=m.venue,
                p=None,
                method=None,
                note=f"no quote on {m.venue} at or before {as_of.isoformat()}",
            )
            continue
        p: float | None
        method: Literal["mid", "last"] | None
        if q.bid is not None and q.ask is not None:
            p, method = (q.bid + q.ask) / 2.0, "mid"
        elif q.last is not None:
            p, method = q.last, "last"
        else:
            p, method = None, None
        note = None if p is not None else f"quote on {m.venue} has no bid/ask or last"
        if p is not None:
            p = min(max(p, 0.0), 1.0)
        log.info("driver %s: p=%s by %s on %s (venue of record)", m.contract_id, p, method, m.venue)
        out[m.contract_id] = DriverProbability(
            contract_id=m.contract_id,
            venue=m.venue,
            p=p,
            method=method,
            quote_ts=q.ts,
            bid=q.bid,
            ask=q.ask,
            last=q.last,
            note=note,
        )
    return out


# ------------------------------------------------------------------ phase 4c: aggregation inputs


def _quote_p(q: Quote) -> float | None:
    if q.bid is not None and q.ask is not None:
        return (q.bid + q.ask) / 2.0
    return q.last


def probability_bands(
    data: DataSource,
    markets: Sequence[DriverMarket],
    as_of: datetime,
    probabilities: Mapping[str, float | None],
    *,
    fallback_spread: float,
) -> dict[str, ProbabilityBand]:
    """Each driver's band at ``as_of`` (docs/decisions.md "Probability band").

    Centred on ``probabilities`` (the venue of record, or 1 / 0 once resolved); the width comes
    from that venue's latest spread and the other venues' latest quotes, all at or before ``as_of``.
    """
    out: dict[str, ProbabilityBand] = {}
    for m in markets:
        p = probabilities.get(m.contract_id)
        if p is None:
            continue
        if p <= 0.0 or p >= 1.0:
            out[m.contract_id] = ProbabilityBand(m.contract_id, p, 0.0, note="certain")
            continue
        snap = data.markets.get_snapshot(m.contract_id, as_of=as_of)
        rec = snap.get(m.venue)
        spread = (
            rec.ask - rec.bid
            if rec is not None and rec.bid is not None and rec.ask is not None
            else None
        )
        others = [q for v, q in sorted(snap.items()) if v != m.venue and _quote_p(q) is not None]
        other_ps = [float(_quote_p(q)) for q in others]  # type: ignore[arg-type]
        gap = max((abs(p - q) for q in other_ps), default=0.0)
        out[m.contract_id] = ProbabilityBand(
            m.contract_id,
            p,
            band_sd(p, spread, other_ps, fallback_spread),
            spread=spread,
            cross_venue_gap=gap,
            note=None if spread is not None else f"empty book: fallback spread {fallback_spread:g}",
        )
    return out


def probability_history(
    data: DataSource, markets: Sequence[DriverMarket], as_of: datetime, lookback: timedelta
) -> dict[str, pd.Series]:
    """Venue-of-record probability per quote over ``[as_of - lookback, as_of]``."""
    out: dict[str, pd.Series] = {}
    for m in markets:
        q = data.markets.get_history(m.contract_id, as_of - lookback, as_of=as_of, venue=m.venue)
        out[m.contract_id] = (
            probability_series(q, venue=m.venue) if len(q) else pd.Series(dtype=float)
        )
    return out


def bayes_inputs(
    data: DataSource,
    view: StoreView,
    markets: Sequence[DriverMarket],
    as_of: datetime,
    probabilities: Mapping[str, float | None],
    analysis: AnalysisSettings,
) -> tuple[BayesInputs, CorrelationEstimate]:
    """Everything ``aggregation: bayesian`` needs, read through the data interfaces at ``as_of``.

    Market evidence comes from ``view`` (the store as it was at ``as_of``). The joint model is
    the Gaussian copula ASSUMPTION (docs/decisions.md "Joint outcomes: Gaussian copula").
    """
    # 7c v3: the copula joins the unscoped drivers only; scoped ones are drawn independently
    core = [m for m in markets if m.target_scope is None]
    ids = [m.contract_id for m in core]
    hist = probability_history(data, core, as_of, timedelta(days=analysis.copula_lookback_days))
    corr = logit_change_correlation(hist, ids, min_obs=analysis.copula_min_obs)
    if corr.note:
        log.info("copula: %s", corr.note)
    joint: JointOutcomeModel = GaussianCopula(corr.corr) if ids else IndependentOutcomes()
    bands = probability_bands(
        data, markets, as_of, probabilities, fallback_spread=analysis.band_fallback_spread
    )
    return (
        BayesInputs(
            bands=bands,
            joint=joint,
            market_evidence=view.query(MarketEvidence),
            mc_draws=analysis.mc_draws,
            neutral_prior_sd=analysis.neutral_prior_sd,
            min_prior_sd=analysis.min_prior_sd,
            shape=analysis.forecast_shape,
            unpassed_prior=analysis.market_prior_from_unpassed,
        ),
        corr,
    )
