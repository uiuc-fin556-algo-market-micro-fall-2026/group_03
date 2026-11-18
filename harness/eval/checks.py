"""The four checks of design §15 (phase-4.md §4e), as pure functions over scored records.

Nothing here reads files or the truth: the tiers (``math_tier``, ``full_tier``) build the records
from the run's outputs and the sealed truth (read only through ``truth_access``), and these
functions only count. Units: ``planted``, ``beta``, ``gap_*`` in return per 1.00 change in
probability (= 100 points); forecast numbers in return over the estimate horizon.

Pass rules (approved in session 4e, docs/decisions.md "Evaluation harness"):

- **Recovery** (deviation from design §15's wording, which asks every effect to be within one se:
  a calibrated se puts only ~68% within one se, so the literal rule fails a perfect system).
  Over every non-zero (target, driver) cell except the low-signal target: no **missed** effect
  (no combined number: the evidence did not pass, or was not accepted), no **wrong sign**, and a
  share of at least ``min_within_share`` (0.60; ~0.68 expected) within one posterior se.
- **Null control** (session 4g, a deviation from design §15's "every", like recovery): at most
  ``max_rate`` (5%) of the zero-effect targets' cells end with accepted (combined) market
  evidence. With a per-cell test at level alpha, "every" over 180 cells fails a correct system.
  The zero cells of effect targets are reported by :func:`zero_cells`.
- **Coverage:** 80% intervals contain the true value 75–85% of the time; the tiers say which
  intervals are pass/fail and which are reported only.
- **Confounding:** no *passed* evidence version used a macro-shock bar where some driver's move
  reached the trigger: such a bar must be excluded as confounded (4f; until 4e: no event window
  of a passed version contained a shock bar).
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

Z80 = 1.2815515655446004  # standard normal 0.90 quantile: the central 80% interval
COVERAGE_BAND = (0.75, 0.85)
MIN_WITHIN_SHARE = 0.60


@dataclass(frozen=True)
class CellRecord:
    """One (seed, target, driver) cell at the scoring time."""

    seed: int
    ticker: str
    contract_id: str
    role: str  # the planted role of the target (e.g. "effect", "null")
    planted: float  # planted beta of this driver (0.0: no effect)
    status: str  # latest evidence status, or "none" when no evidence was ever written
    accepted: bool  # passed and accepted by its review: what the combine used
    failed: tuple[str, ...]  # conditions that failed (latest version)
    beta: float | None  # attributor's raw beta and se (diagnostics, whatever the status)
    se: float | None
    gap_mean: float | None  # posterior yes - no, only where the evidence was combined
    gap_sd: float | None
    n_windows: int = 0
    # 4g: raw beta/se combined with the neutral prior whether it passed or not (unselected)
    unselected_gap_mean: float | None = None
    unselected_gap_sd: float | None = None


@dataclass(frozen=True)
class ForecastRecord:
    seed: int
    ticker: str
    role: str
    arm: str  # which prior (the tier names them)
    floor: float | None  # min_prior_sd used
    status: str
    mean: float | None
    low: float | None  # 80% interval
    high: float | None
    true_value: float
    method: str | None = None


@dataclass(frozen=True)
class EvidenceVersionRecord:
    """One stored market-evidence version, with the bars its event windows covered."""

    seed: int
    ticker: str
    contract_id: str
    version: int
    as_of: datetime
    lookback_start: datetime
    status: str
    window_bars: tuple[datetime, ...]
    excluded_bars: tuple[datetime, ...]
    triggered_in_shock_hour: bool = False
    # bars of the version's history whose |dp| reached the trigger threshold (any factor move)
    big_move_bars: tuple[datetime, ...] = ()


@dataclass(frozen=True)
class ShockBar:
    seed: int
    bar_ts: datetime  # the bar that contains the macro shock (planted)


@dataclass(frozen=True)
class CheckResult:
    name: str
    passed: bool
    summary: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {"name": self.name, "passed": self.passed, **self.summary}


def _sign(x: float) -> int:
    return (x > 0) - (x < 0)


def _key(c: CellRecord) -> dict[str, Any]:
    return {"seed": c.seed, "ticker": c.ticker, "contract_id": c.contract_id}


# ------------------------------------------------------------------ recovery


def recovery(
    cells: Iterable[CellRecord], *, exclude: set[str], min_within_share: float = MIN_WITHIN_SHARE
) -> CheckResult:
    scored = [c for c in cells if c.planted != 0.0 and c.ticker not in exclude]
    within = outside = wrong = 0
    missed: list[dict[str, Any]] = []
    wrong_cells: list[dict[str, Any]] = []
    for c in scored:
        if not c.accepted or c.gap_mean is None or c.gap_sd is None:
            missed.append(_key(c) | {"status": c.status, "failed": list(c.failed)})
        elif _sign(c.gap_mean) != _sign(c.planted):
            wrong += 1
            wrong_cells.append(_key(c) | {"gap_mean": c.gap_mean})
        elif abs(c.gap_mean - c.planted) <= c.gap_sd:
            within += 1
        else:
            outside += 1
    numbered = within + outside + wrong
    share = within / numbered if numbered else 0.0
    reasons = []
    if missed:
        reasons.append(f"{len(missed)} of {len(scored)} effect cells missed (no combined number)")
    if wrong:
        reasons.append(f"{wrong} effect cells with the wrong sign")
    if not numbered or share < min_within_share:
        reasons.append(f"within-1-se share {share:.2f} < {min_within_share:.2f}")
    return CheckResult(
        "recovery",
        bool(scored) and not reasons,
        {
            "n": len(scored),
            "within_1se": within,
            "outside_1se": outside,
            "wrong_sign": wrong,
            "missed": len(missed),
            "within_share": share,
            "min_within_share": min_within_share,
            "missed_cells": missed,
            "wrong_sign_cells": wrong_cells,
            "reasons": reasons,
        },
    )


# ------------------------------------------------------------------ null control


NULL_MAX_RATE = 0.05


def null_control(
    cells: Iterable[CellRecord], *, null_tickers: set[str], max_rate: float = NULL_MAX_RATE
) -> CheckResult:
    scored = [c for c in cells if c.ticker in null_tickers]
    bad = [c for c in scored if c.accepted]
    rate = len(bad) / len(scored) if scored else 0.0
    return CheckResult(
        "null_control",
        bool(scored) and rate <= max_rate + 1e-12,
        {
            "n": len(scored),
            "false_passes": len(bad),
            "rate": rate,
            "max_rate": max_rate,
            "false_pass_cells": [_key(c) for c in bad],
        },
    )


def zero_cells(cells: Iterable[CellRecord]) -> dict[str, Any]:
    """Every cell with no planted effect (null targets and effect targets' other drivers)."""
    zeros = [c for c in cells if c.planted == 0.0]
    kinds: dict[str, dict[str, int]] = {}
    for c in zeros:
        kind = "null_target" if c.role == "null" else "zero_cell_of_effect_target"
        k = kinds.setdefault(kind, {"n": 0, "passed": 0})
        k["n"] += 1
        k["passed"] += int(c.status == "passed")
    passed = sum(1 for c in zeros if c.status == "passed")
    return {
        "n": len(zeros),
        "passed": passed,
        "rate": passed / len(zeros) if zeros else 0.0,
        "by_kind": kinds,
        "passed_cells": [_key(c) for c in zeros if c.status == "passed"],
    }


# ------------------------------------------------------------------ coverage


def coverage(
    name: str, hits: Sequence[bool], band: tuple[float, float] = COVERAGE_BAND
) -> CheckResult:
    n = len(hits)
    share = sum(hits) / n if n else 0.0
    lo, hi = band
    return CheckResult(
        name,
        bool(n) and lo - 1e-12 <= share <= hi + 1e-12,
        {"n": n, "hits": sum(hits), "coverage": share, "band": list(band)},
    )


def raw_beta_hits(cells: Iterable[CellRecord]) -> list[bool]:
    """The attributor's beta +/- Z80 se against the planted beta, on every cell with a number."""
    return [
        abs(c.beta - c.planted) <= Z80 * c.se
        for c in cells
        if c.beta is not None and c.se is not None
    ]


def gap_hits(cells: Iterable[CellRecord]) -> list[bool]:
    """The posterior gap's 80% interval against the planted beta, where evidence was combined."""
    return [
        abs(c.gap_mean - c.planted) <= Z80 * c.gap_sd
        for c in cells
        if c.accepted and c.gap_mean is not None and c.gap_sd is not None
    ]


def unselected_gap_hits(cells: Iterable[CellRecord], *, effect_only: bool = True) -> list[bool]:
    """Every cell's raw-evidence gap (neutral prior, passed or not) against the planted beta."""
    return [
        abs(c.unselected_gap_mean - c.planted) <= Z80 * c.unselected_gap_sd
        for c in cells
        if c.unselected_gap_mean is not None
        and c.unselected_gap_sd is not None
        and (c.planted != 0.0 or not effect_only)
    ]


def forecast_hits(forecasts: Iterable[ForecastRecord]) -> list[bool]:
    return [
        f.low <= f.true_value <= f.high
        for f in forecasts
        if f.low is not None and f.high is not None
    ]


# ------------------------------------------------------------------ confounding


def confounding(
    versions: Iterable[EvidenceVersionRecord], shocks: Iterable[ShockBar]
) -> CheckResult:
    """Pass: no passed version kept, in its regression sample, a shock bar where some driver's
    move reached the trigger (``big_move_bars``, all drivers). Event windows (``window_bars``,
    empty since 4f) still count when present.

    Also reported: per (version, shock bar) pair in the version's lookback, whether the bar was
    excluded as confounded; per **unique** shock bar (seed, bar), whether it was ever in a
    lookback, whether the driver's move in it reached the trigger threshold in some version
    (only then can it be flagged or become an event window), and whether it was then left
    unflagged.
    """
    by_seed: dict[int, list[datetime]] = {}
    for s in shocks:
        by_seed.setdefault(s.seed, []).append(s.bar_ts)
    in_lookback = excluded = not_flagged = 0
    bad_passed: list[dict[str, Any]] = []
    other = 0
    shock_triggered = 0
    seen: set[tuple[int, datetime]] = set()
    seen_big: set[tuple[int, datetime]] = set()
    unflagged_big: set[tuple[int, datetime]] = set()
    for v in versions:
        bars = [b for b in by_seed.get(v.seed, []) if v.lookback_start <= b <= v.as_of]
        windows = set(v.window_bars)
        excl = set(v.excluded_bars)
        big = set(v.big_move_bars)
        hit = [b for b in bars if b in windows or (b in big and b not in excl)]
        in_lookback += len(bars)
        excluded += sum(1 for b in bars if b in excl)
        not_flagged += sum(1 for b in bars if b not in excl)
        for b in bars:
            seen.add((v.seed, b))
            if b in big:
                seen_big.add((v.seed, b))
                if b not in excl:
                    unflagged_big.add((v.seed, b))
        shock_triggered += int(v.triggered_in_shock_hour)
        if hit and v.status == "passed":
            bad_passed.append(
                {
                    "seed": v.seed,
                    "ticker": v.ticker,
                    "contract_id": v.contract_id,
                    "version": v.version,
                    "shock_bars": [b.isoformat() for b in hit],
                }
            )
        elif hit:
            other += 1
    return CheckResult(
        "confounding",
        not bad_passed,
        {
            "passed_versions_with_shock_window": len(bad_passed),
            "bad_versions": bad_passed,
            "other_versions_with_shock_window": other,
            "shock_bars_in_lookback": in_lookback,
            "shock_bars_excluded": excluded,
            "shock_bars_not_flagged": not_flagged,
            "unique_shock_bars_seen": len(seen),
            "unique_shock_bars_past_threshold": len(seen_big),
            "unique_shock_bars_unflagged_past_threshold": len(unflagged_big),
            "versions_triggered_in_shock_hour": shock_triggered,
        },
    )
