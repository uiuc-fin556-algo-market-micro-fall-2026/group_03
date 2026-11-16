"""Driver contracts: latent probability paths, two venues of quotes, outcomes (phase-1.md §1c).

Model, per driver ``d`` on an hourly grid from ``config.start`` to ``config.end``:

    x_d,t = x_d,t-1 + sigma_d * eps_d,t + jumps + shocks,   eps_t ~ N(0, driver_corr)
    p_d,t = sigmoid(x_d,t)

- Venue A ``last`` = p + N(0, venue_a_noise_sd), clipped and rounded to 4 decimals.
- Venue B ``last`` = venue A + a slowly varying gap within ±venue_b_gap_max.
- Volume follows a persistent liquidity state with a quieter US night; spreads widen as volume
  falls, and below ``thin_volume`` the book is empty (no bid / ask).
- Outcomes are drawn from the final latent probabilities through a Gaussian copula with the same
  correlation, so they are informative but not certain.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta

import numpy as np
import numpy.typing as npt
import pandas as pd

from harness.synthetic.config import SyntheticConfig

FloatArray = npt.NDArray[np.float64]

PRICE_FLOOR, PRICE_CEIL = 0.005, 0.995
NIGHT_HOURS_UTC = range(5, 12)  # US night: quieter markets
NIGHT_VOLUME_FACTOR = 0.3
LIQUIDITY_SD = 1.2  # sd of the log-volume liquidity state
VOLUME_NOISE_SD = 0.5  # hour-to-hour log-volume noise


@dataclass
class MarketsResult:
    hours: pd.DatetimeIndex
    latent: dict[str, FloatArray]  # contract_id -> logit per hour
    # contract_id -> venue A ``last`` on every grid hour, including hours outside its quoting
    # window (the generator only reads it where quotes were published)
    venue_a_last: dict[str, FloatArray]
    contracts: pd.DataFrame
    quotes: pd.DataFrame
    outcomes: dict[str, str]
    final_probs: dict[str, float]
    published: dict[str, dict[str, datetime]]  # contract_id -> venue -> resolution public time
    jumps: list[dict[str, float]] = field(default_factory=list)  # per jump day, realized


def _sigmoid(x: FloatArray) -> FloatArray:
    out: FloatArray = 1.0 / (1.0 + np.exp(-x))
    return out


def _phi(z: float) -> float:
    return 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))


def hour_index(hours: pd.DatetimeIndex, t: datetime) -> int:
    """Index of the hour that contains ``t`` (the latest grid hour <= t)."""
    i = int(hours.searchsorted(pd.Timestamp(t), side="right")) - 1
    if i < 0:
        raise ValueError(f"{t} is before the start of the timeline")
    return i


def simulate_markets(
    config: SyntheticConfig,
    rng_latent: np.random.Generator,
    rng_venues: np.random.Generator,
    rng_outcomes: np.random.Generator,
    shock_driver_moves: dict[int, dict[str, float]],
) -> MarketsResult:
    """Simulate every driver. ``shock_driver_moves``: hour index -> contract_id -> logit move."""
    hours = pd.date_range(config.start, config.end, freq="h")
    n = len(hours)
    ids = [d.contract_id for d in config.drivers]

    # --- latent logits
    chol = np.linalg.cholesky(np.asarray(config.driver_corr, dtype=float))
    eps = rng_latent.standard_normal((n, len(ids))) @ chol.T
    eps[0] = 0.0
    steps = eps * np.array([d.sigma for d in config.drivers])
    jumps: list[dict[str, float]] = []
    for j in config.jump_days:
        h = hour_index(hours, j.at)
        realized = {}
        for k, cid in enumerate(ids):
            sd = j.jump_sd.get(cid, 0.0)
            if sd == 0.0:
                continue
            # ASSUMPTION: jump size is sd * U(0.75, 1.25) with a random sign, so a scheduled
            # jump is always noticeably larger than an ordinary hour (docs/decisions.md).
            size = float(rng_latent.choice([-1.0, 1.0]) * sd * rng_latent.uniform(0.75, 1.25))
            steps[h, k] += size
            realized[cid] = size
        jumps.append(realized)
    for h, moves in shock_driver_moves.items():
        for cid, move in moves.items():
            steps[h, ids.index(cid)] += move
    start = np.array([math.log(d.start_prob / (1 - d.start_prob)) for d in config.drivers])
    logits = start + np.cumsum(steps, axis=0)
    probs = _sigmoid(logits)

    # --- outcomes and resolution times
    pub_i = hour_index(hours, config.resolution_published_at - timedelta(microseconds=1))
    final = probs[pub_i]
    z = rng_outcomes.standard_normal(len(ids)) @ chol.T
    outcomes = {cid: ("yes" if _phi(float(z[k])) < final[k] else "no") for k, cid in enumerate(ids)}
    final_probs = {cid: float(final[k]) for k, cid in enumerate(ids)}

    # --- venues
    contract_rows, quote_frames = [], []
    venue_a_last: dict[str, FloatArray] = {}
    published: dict[str, dict[str, datetime]] = {}
    phi_gap = config.venue_b_gap_persistence
    phi_liq = config.liquidity_persistence
    night = np.where(np.isin(hours.hour, list(NIGHT_HOURS_UTC)), NIGHT_VOLUME_FACTOR, 1.0)
    for k, d in enumerate(config.drivers):
        a_noise = rng_venues.normal(0.0, config.venue_a_noise_sd, n)
        last_a = np.round(np.clip(probs[:, k] + a_noise, PRICE_FLOOR, PRICE_CEIL), 4)
        gap_state = _ar1(rng_venues, n, phi_gap)
        gap = np.clip(
            np.round(config.venue_b_gap_max * np.tanh(gap_state), 4),
            -config.venue_b_gap_max,
            config.venue_b_gap_max,
        )
        last_b = np.round(np.clip(last_a + gap, PRICE_FLOOR, PRICE_CEIL), 4)
        venue_a_last[d.contract_id] = last_a
        published[d.contract_id] = {}
        for v, last in zip(d.venues, (last_a, last_b), strict=True):
            liq = _ar1(rng_venues, n, phi_liq)
            noise = rng_venues.standard_normal(n)
            volume = np.floor(
                config.base_volume
                * night
                * np.exp(LIQUIDITY_SD * liq + VOLUME_NOISE_SD * noise - 0.5 * LIQUIDITY_SD**2)
            )
            spread = config.spread_base + config.spread_scale / np.sqrt(1.0 + volume)
            thin = volume < config.thin_volume
            bid = np.where(thin, np.nan, np.round(np.maximum(last - spread / 2, 0.0), 4))
            ask = np.where(thin, np.nan, np.round(np.minimum(last + spread / 2, 1.0), 4))

            opens_at = v.opens_at or config.start
            public = config.resolution_published_at + v.resolution_lag
            published[d.contract_id][v.venue] = public
            visible = public <= config.end
            # Quotes run hourly from the open until the last hour before the result is public.
            mask = np.zeros(n, dtype=bool)
            first = int(hours.searchsorted(pd.Timestamp(opens_at), side="left"))
            mask[first : int(hours.searchsorted(pd.Timestamp(public), side="left"))] = True
            quote_frames.append(
                pd.DataFrame(
                    {
                        "ts": hours[mask],
                        "venue": v.venue,
                        "contract_id": d.contract_id,
                        "bid": bid[mask],
                        "ask": ask[mask],
                        "last": last[mask],
                        "volume": volume[mask],
                    }
                )
            )
            contract_rows.append(
                {
                    "contract_id": d.contract_id,
                    "venue": v.venue,
                    "title": d.title,
                    "outcome_label": d.outcome_label,
                    "opens_at": opens_at,
                    # ASSUMPTION: the scheduled resolution time is midnight UTC after election day.
                    "resolves_at": _midnight_after(config),
                    "resolved_at": public if visible else None,
                    "resolution": outcomes[d.contract_id] if visible else None,
                }
            )

    contracts = pd.DataFrame(contract_rows)
    for col in ("opens_at", "resolves_at", "resolved_at"):
        contracts[col] = pd.to_datetime(contracts[col], utc=True).astype("datetime64[us, UTC]")
    quotes = pd.concat(quote_frames, ignore_index=True)
    quotes["ts"] = quotes["ts"].astype("datetime64[us, UTC]")
    quotes = quotes.sort_values(["ts", "contract_id", "venue"], ignore_index=True)
    quotes = quotes.astype({"bid": "float64", "ask": "float64"})
    quotes["bid"] = quotes["bid"].astype(object).where(quotes["bid"].notna(), None)
    quotes["ask"] = quotes["ask"].astype(object).where(quotes["ask"].notna(), None)
    return MarketsResult(
        hours=hours,
        latent={cid: logits[:, k].copy() for k, cid in enumerate(ids)},
        venue_a_last=venue_a_last,
        contracts=contracts,
        quotes=quotes,
        outcomes=outcomes,
        final_probs=final_probs,
        published=published,
        jumps=jumps,
    )


def _ar1(rng: np.random.Generator, n: int, phi: float) -> FloatArray:
    """A stationary AR(1) series with unit variance."""
    out = np.empty(n)
    out[0] = rng.standard_normal()
    shocks = rng.standard_normal(n) * math.sqrt(1.0 - phi**2)
    for i in range(1, n):
        out[i] = phi * out[i - 1] + shocks[i]
    return out


def _midnight_after(config: SyntheticConfig) -> datetime:
    day = config.election_day + timedelta(days=1)
    return datetime(day.year, day.month, day.day, tzinfo=config.start.tzinfo)
