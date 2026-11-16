"""Configuration of the synthetic dataset generator (phase-1.md §1c).

A ``SyntheticConfig`` fully determines a dataset: the same config (including ``seed``) always
produces byte-identical files. Named configs live in :mod:`harness.synthetic.configs`.

Units:
- probabilities are in [0, 1]; a "point" is 0.01;
- driver volatility and jumps are on the **logit** scale;
- returns are simple returns per bar; ``beta`` is return per unit of probability change, so a
  10-point move (Δp = 0.10) with ``beta = -0.10`` moves the target by -1%.
"""

from __future__ import annotations

from datetime import date, time, timedelta
from typing import Literal, Self

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, model_validator

from harness.core.timeutils import UtcDatetime


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True, allow_inf_nan=False)


class VenueSpec(_Frozen):
    """One venue quoting a driver contract."""

    venue: str
    opens_at: UtcDatetime | None = None  # None: the start of the timeline
    # When the resolution becomes public on this venue, after ``resolution_published_at``.
    # If that is after the end of the timeline, the dataset holds no resolution for this row.
    resolution_lag: timedelta = timedelta(0)


class DriverSpec(_Frozen):
    """A driver contract and its latent probability path."""

    contract_id: str
    title: str
    outcome_label: str
    race_name: str  # used in document text, e.g. "the House"
    start_prob: float = Field(gt=0.0, lt=1.0)
    sigma: float = Field(ge=0.0)  # hourly logit volatility
    venues: tuple[VenueSpec, VenueSpec]  # (A, B): A tracks the latent, B adds a slow gap


class FactorSpec(_Frozen):
    factor_id: str
    sd: float = Field(gt=0.0)  # per-bar return sd


class TargetSpec(_Frozen):
    ticker: str
    name: str
    role: Literal["effect", "local", "weak", "null"]
    start_price: float = Field(gt=0.0)
    noise_sd: float = Field(gt=0.0)  # idiosyncratic per-bar return sd
    beta: dict[str, float] = {}  # contract_id -> return per unit Δp (absent = 0)
    lam: dict[str, float] = {}  # factor_id -> loading (absent = 0)
    sector: str
    hq_state: str
    exposures: dict[str, float] = {}  # descriptive revenue-exposure attributes
    # Policies that help / hurt the company; stance documents use them so that what actors say
    # agrees with the sign of the planted betas. Required unless the target is a null.
    policy_up: str | None = None
    policy_down: str | None = None


class JumpDay(_Frozen):
    """A scheduled news day (debate, scandal) with a larger move in the driver latents."""

    at: UtcDatetime  # the hour the jump lands in the quotes
    kind: Literal["debate", "scandal"]
    jump_sd: dict[str, float]  # contract_id -> logit jump sd (absent = no jump)


class ShockDay(_Frozen):
    """A macro shock that moves factors *and* a driver in the same hour (a confounder)."""

    at: UtcDatetime  # must fall inside equity hours so a bar contains it
    factor_size: dict[str, float]  # factor_id -> return per unit shock
    driver_size: dict[str, float]  # contract_id -> logit move per unit shock


class ActorSpec(_Frozen):
    entity_id: str
    name: str
    role: str
    party: Literal["D", "R"]
    race: str  # contract_id of the race the actor is linked to


class SyntheticConfig(_Frozen):
    name: str
    seed: int = Field(ge=0)
    start: UtcDatetime
    end: UtcDatetime
    resolution_published_at: UtcDatetime
    election_day: date

    # Equity session (UTC, weekdays). Bars are stamped at their close (see generator).
    session_open: time = time(13, 30)
    session_close: time = time(20, 0)

    drivers: list[DriverSpec]
    driver_corr: list[list[float]]  # correlation of hourly latent shocks, in ``drivers`` order
    venue_a_noise_sd: float = Field(ge=0.0)  # probability noise on venue A
    venue_b_gap_max: float = Field(ge=0.0)  # venue B gap stays within ±this
    venue_b_gap_persistence: float = Field(ge=0.0, lt=1.0)  # hourly AR(1) coefficient
    base_volume: float = Field(gt=0.0)
    liquidity_persistence: float = Field(ge=0.0, lt=1.0)
    thin_volume: float = Field(ge=0.0)  # below this, the book is empty: no bid/ask
    spread_base: float = Field(ge=0.0)
    spread_scale: float = Field(ge=0.0)  # spread = base + scale / sqrt(1 + volume)

    factors: list[FactorSpec]
    factor_corr: list[list[float]]
    targets: list[TargetSpec]
    jump_days: list[JumpDay] = []
    shock_days: list[ShockDay] = []

    actors: list[ActorSpec]
    n_background_docs: int = Field(ge=0)  # spread over the whole timeline
    n_cluster_docs: int = Field(ge=0)  # per jump day, within a day after it
    n_misleading_docs: int = Field(ge=0)

    weak_t_band: tuple[float, float] = (1.5, 3.0)  # expected oracle |t| of the "weak" target

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if not self.start < self.resolution_published_at:
            raise ValueError("resolution_published_at must be after start")
        if not self.start < self.end:
            raise ValueError("start must be before end")
        if self.session_open >= self.session_close:
            raise ValueError("session_open must be before session_close")
        driver_ids = [d.contract_id for d in self.drivers]
        factor_ids = [f.factor_id for f in self.factors]
        tickers = [t.ticker for t in self.targets]
        for label, ids in (("driver", driver_ids), ("factor", factor_ids), ("ticker", tickers)):
            if len(set(ids)) != len(ids):
                raise ValueError(f"duplicate {label} ids")
        _check_corr("driver_corr", self.driver_corr, len(driver_ids))
        _check_corr("factor_corr", self.factor_corr, len(factor_ids))
        for d in self.drivers:
            if len({v.venue for v in d.venues}) != 2:
                raise ValueError(f"{d.contract_id}: the two venues must differ")
            if d.venues[0].opens_at is not None:
                # Target returns are driven by venue A, so it must quote from the start.
                raise ValueError(f"{d.contract_id}: venue A must open at the start of the timeline")
            for v in d.venues:
                if v.opens_at is not None and not self.start <= v.opens_at < self.end:
                    raise ValueError(f"{d.contract_id}/{v.venue}: opens_at outside the timeline")
        for t in self.targets:
            _known(f"{t.ticker}.beta", t.beta, driver_ids)
            _known(f"{t.ticker}.lam", t.lam, factor_ids)
            if t.role == "null" and any(b != 0.0 for b in t.beta.values()):
                raise ValueError(f"{t.ticker}: a null target must have every beta = 0")
            if t.role != "null" and not (t.policy_up and t.policy_down):
                raise ValueError(f"{t.ticker}: non-null targets need policy_up and policy_down")
        for j in self.jump_days:
            _known("jump_days.jump_sd", j.jump_sd, driver_ids)
            self._inside(j.at, "jump day")
        for s in self.shock_days:
            _known("shock_days.factor_size", s.factor_size, factor_ids)
            _known("shock_days.driver_size", s.driver_size, driver_ids)
            self._inside(s.at, "shock day")
            if s.at.weekday() >= 5 or not self.session_open <= s.at.time() < self.session_close:
                raise ValueError(f"shock day {s.at} must fall inside equity hours")
        for a in self.actors:
            if a.race not in driver_ids:
                raise ValueError(f"actor {a.entity_id}: unknown race {a.race!r}")
        lo, hi = self.weak_t_band
        if not 0 < lo < hi:
            raise ValueError("weak_t_band must be (low, high) with 0 < low < high")
        return self

    def _inside(self, t: UtcDatetime, what: str) -> None:
        if not self.start <= t <= self.end:
            raise ValueError(f"{what} {t} is outside the timeline")


def _known(what: str, keys: dict[str, float], allowed: list[str]) -> None:
    unknown = sorted(set(keys) - set(allowed))
    if unknown:
        raise ValueError(f"{what}: unknown ids {unknown}")


def _check_corr(what: str, m: list[list[float]], n: int) -> None:
    a = np.asarray(m, dtype=float)
    if a.shape != (n, n):
        raise ValueError(f"{what} must be {n}x{n}")
    if not np.allclose(a, a.T) or not np.allclose(np.diag(a), 1.0):
        raise ValueError(f"{what} must be symmetric with a unit diagonal")
    if np.linalg.eigvalsh(a).min() <= 0:
        raise ValueError(f"{what} must be positive definite")


def with_seed(config: SyntheticConfig, seed: int) -> SyntheticConfig:
    """The same config with another seed."""
    if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
        raise ValueError("seed must be a non-negative int")
    return config.model_copy(update={"seed": seed})
