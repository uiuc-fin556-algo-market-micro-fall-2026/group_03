"""Analysis tools (phase-4.md §4a; design §8 "Analysis"): thin wrappers over ``harness.quant``.

Each tool reads through ``ctx.data`` at ``as_of`` only: the driver's quotes on its venue of
record (from the stored ``DriverMarket``), the target's bar returns and the factor returns named
in the scenario's ``analysis.factor_ids`` (or the call's ``factor_ids``). It aligns the two
clocks (:func:`harness.quant.align.align_driver_to_bars`), flags confounded bars, and returns
numbers only, never raw series. Units are labelled in every output: ``dp`` in probability
(1.00 = 100 points), ``beta`` as return per 1.00 change in probability.

Seeds are derived from the scenario id, ``as_of``, the tool and its subject, so a call repeats.

**Placebo statistic (ASSUMPTION, docs/decisions.md "Analysis tools"):** the signed abnormal
return over each event window, ``sign(sum dp) * sum AR``, averaged over the windows, where
``AR`` comes from a factor model without ``dp`` fitted on the non-confounded bars. A beta-based
placebo would be wrong here: a real beta applies on every bar, so random windows would show it
too. Default event windows: bars whose ``|dp|`` reaches the scenario's ``min_move_pts``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from hashlib import sha256
from typing import Any

import numpy as np
import pandas as pd
from pydantic import Field

from harness.core.models import DriverMarket, NonBlankStr, Scenario, TriggerRules
from harness.core.timeutils import UtcDatetime
from harness.quant.align import BETA_UNITS, DP_UNITS, align_driver_to_bars, probability_series
from harness.quant.attribution import abnormal_returns, event_windows, signed_abnormal_statistic
from harness.quant.bootstrap import bootstrap_ci
from harness.quant.confound import ConfoundResult, flag_confounded
from harness.quant.event_study import event_study as run_event_study
from harness.quant.placebo import placebo_test as run_placebo
from harness.quant.regression import InsufficientData
from harness.quant.regression import factor_regression as run_regression
from harness.tools.context import ToolContext
from harness.tools.registry import LookbackInput, Tool, ToolOutput, ToolRejected

QUOTE_LOOKBACK = timedelta(days=7)  # quotes read before `start`, for the first bar's previous p
AR_UNITS = "signed abnormal simple return over the window"

# ------------------------------------------------------------------ inputs


class _SubjectIn(LookbackInput):
    ticker: NonBlankStr = Field(description="Target ticker.")
    start: UtcDatetime = Field(description="Earliest bar of the history (ISO 8601 with zone).")
    factor_ids: list[NonBlankStr] | None = Field(
        default=None, description="Factor controls. Default: the scenario's analysis.factor_ids."
    )


class _PairIn(_SubjectIn):
    contract_id: NonBlankStr = Field(description="Driver contract (a driver of this scenario).")


class FactorRegressionIn(_PairIn):
    exclude_confounded: bool = Field(
        default=True, description="Drop bars where a driver move met a factor shock."
    )


class EventStudyIn(_SubjectIn):
    event_time: UtcDatetime = Field(description="Event time; the window starts at the next bar.")
    estimation_bars: int | None = Field(default=None, ge=10)
    event_bars: int | None = Field(default=None, ge=1)


class PlaceboTestIn(_PairIn):
    event_times: list[UtcDatetime] = Field(
        default_factory=list,
        description="Event times. Default: every bar whose driver move reaches the trigger size.",
    )
    n: int | None = Field(default=None, ge=10, description="Placebo draws (default: settings).")


class BootstrapCiIn(_PairIn):
    level: float = Field(default=0.8, gt=0.0, lt=1.0)
    block_len: int | None = Field(default=None, ge=1)
    n_boot: int | None = Field(default=None, ge=100)


# ------------------------------------------------------------------ outputs


class ConfoundedBar(ToolOutput):
    ts: str
    dp: float
    factor_id: str
    factor_return: float
    z: float


class _PairOut(ToolOutput):
    ticker: str
    contract_id: str
    venue: str
    dp_units: str = DP_UNITS
    bars: int  # bars with both a return and a dp
    dropped_bars: int  # bars without a probability at both closes
    confounded: list[ConfoundedBar]


class FactorRegressionOut(_PairOut):
    beta: float
    se: float
    t: float
    p_value: float
    beta_units: str = BETA_UNITS
    n: int
    excluded: int
    intercept: float
    loadings: dict[str, float]
    loading_se: dict[str, float]
    r2: float
    hac_lags: int
    se_method: str  # "hac_hc3" (leverage-adjusted Newey-West, the default) or "hac"


class EventStudyOut(ToolOutput):
    ticker: str
    car: float
    se: float
    t: float
    p_value: float
    units: str
    n_estimation: int
    estimation_start: str
    estimation_end: str
    event_start: str
    event_end: str
    abnormal: list[dict[str, Any]]


class PlaceboTestOut(_PairOut):
    statistic: str = AR_UNITS
    event_windows: list[str]  # first bar of each window
    window_bars: int
    real: float
    p_value: float
    n: int
    seed: int
    placebo_mean: float
    placebo_sd: float
    placebo_q05: float
    placebo_q95: float


class BootstrapCiOut(_PairOut):
    beta: float
    low: float
    high: float
    level: float
    beta_units: str = BETA_UNITS
    block_len: int
    n_boot: int
    seed: int


# ------------------------------------------------------------------ loading


@dataclass(frozen=True)
class _Pair:
    venue: str
    returns: pd.Series
    dp: pd.Series
    factors: pd.DataFrame
    dropped: int
    rules: TriggerRules
    confound: ConfoundResult


def analysis_seed(ctx: ToolContext, as_of: datetime, *parts: str) -> int:
    """A repeatable seed from the scenario id, ``as_of`` and the call's subject."""
    key = "|".join((ctx.scenario_id, as_of.isoformat(), *parts))
    return int.from_bytes(sha256(key.encode()).digest()[:4], "big")


def _factors(
    ctx: ToolContext, ids: list[str] | None, start: datetime, as_of: datetime
) -> pd.DataFrame:
    wanted = list(ids if ids is not None else ctx.analysis.factor_ids)
    if not wanted:
        raise ToolRejected(
            "rejected", "no factor controls: the scenario's analysis.factor_ids is empty"
        )
    raw = ctx.data.prices.get_factor_returns(wanted, start, as_of=as_of)
    if raw.empty:
        raise ToolRejected("rejected", f"no factor returns for {wanted} in the window")
    wide = raw.pivot_table(index="ts", columns="factor_id", values="value_return", aggfunc="last")
    missing = sorted(set(wanted) - set(wide.columns))
    if missing:
        raise ToolRejected("rejected", f"unknown factor(s) {missing}")
    wide.index = pd.DatetimeIndex(wide.index)
    return wide[wanted]


def _returns(
    ctx: ToolContext, ticker: str, start: datetime, as_of: datetime
) -> tuple[pd.Series, pd.DatetimeIndex]:
    bars = ctx.data.prices.get_bars(ticker, start, as_of=as_of)
    if bars.empty:
        raise ToolRejected("rejected", f"no bars for {ticker} in the window")
    rets = ctx.data.prices.get_returns(ticker, start, as_of=as_of, freq="bar")
    r = pd.Series(rets["ret"].to_numpy(), index=pd.DatetimeIndex(rets["ts"]), name="ret")
    return r, pd.DatetimeIndex(bars["ts"])


def scenario_rules(ctx: ToolContext, as_of: datetime) -> TriggerRules:
    """The scenario's trigger rules as stored at ``as_of`` (defaults if absent)."""
    s = ctx.store.objects.as_of(as_of).get(ctx.scenario_id)
    return s.trigger_rules if isinstance(s, Scenario) else TriggerRules()


ALL_HISTORY = timedelta(days=3650)  # "all history up to as_of" (4f): earlier rows are simply absent


def attribution_start(ctx: ToolContext, as_of: datetime) -> datetime:
    """Start of the attributor's history: ``attribution_lookback_days`` back, or all of it."""
    days = ctx.analysis.attribution_lookback_days
    return as_of - (ALL_HISTORY if days is None else timedelta(days=days))


def driver_controls(
    ctx: ToolContext,
    *,
    exclude: str,
    index: pd.DatetimeIndex,
    start: datetime,
    as_of: datetime,
) -> pd.DataFrame:
    """Every other driver's dp on ``index`` (columns named by contract id), read at ``as_of``.

    The attributor's controls (4f): the scenario's drivers estimated in one regression. Bars
    without a probability stay NaN, so the regression drops them (never set to 0).
    """
    cols: dict[str, pd.Series] = {}
    for m in sorted(
        ctx.store.objects.as_of(as_of).query(DriverMarket), key=lambda m: m.contract_id
    ):
        if m.contract_id == exclude or m.target_scope is not None:
            continue  # 7c v3: scoped drivers are independent; they are not controls
        quotes = ctx.data.markets.get_history(
            m.contract_id, start - QUOTE_LOOKBACK, as_of=as_of, venue=m.venue
        )
        prob = probability_series(quotes, venue=m.venue)
        if prob.empty:
            continue
        aligned = align_driver_to_bars(prob, index)
        s = pd.Series(aligned["dp"].to_numpy(), index=pd.DatetimeIndex(aligned["ts"]))
        cols[m.contract_id] = s.reindex(index)
    return pd.DataFrame(cols, index=index)


def load_pair(
    ctx: ToolContext,
    *,
    ticker: str,
    contract_id: str,
    start: datetime,
    as_of: datetime,
    factor_ids: list[str] | None = None,
) -> _Pair:
    """A target's returns, the driver's aligned dp and the factors, read at ``as_of``.

    Shared by the analysis tools and the market attributor (4b). Raises ToolRejected.
    """
    found = ctx.store.objects.as_of(as_of).query(DriverMarket, contract_id=contract_id)
    if not found:
        raise ToolRejected("rejected", f"{contract_id} is not a driver of this scenario")
    venue = found[0].venue
    quotes = ctx.data.markets.get_history(
        contract_id, start - QUOTE_LOOKBACK, as_of=as_of, venue=venue
    )
    prob = probability_series(quotes, venue=venue)
    if prob.empty:
        raise ToolRejected("rejected", f"no quotes for {contract_id} on {venue}")
    returns, bar_ts = _returns(ctx, ticker, start, as_of)
    aligned = align_driver_to_bars(prob, bar_ts)
    dp = pd.Series(aligned["dp"].to_numpy(), index=pd.DatetimeIndex(aligned["ts"]), name="dp")
    factors = _factors(ctx, factor_ids, start, as_of)
    rules = scenario_rules(ctx, as_of)
    common = returns.index.intersection(dp.index).intersection(factors.index)
    returns, dp, factors = returns.loc[common], dp.loc[common], factors.loc[common]
    confound = flag_confounded(
        dp,
        factors,
        min_move_pts=rules.min_move_pts,
        confound_factor_sd=ctx.analysis.confound_factor_sd,
    )
    return _Pair(venue, returns, dp, factors, int(aligned.attrs["dropped_bars"]), rules, confound)


def _load(ctx: ToolContext, args: _PairIn, as_of: datetime) -> _Pair:
    return load_pair(
        ctx,
        ticker=args.ticker,
        contract_id=args.contract_id,
        start=args.start,
        as_of=as_of,
        factor_ids=args.factor_ids,
    )


def _common(args: _PairIn, pair: _Pair) -> dict[str, Any]:
    return {
        "ticker": args.ticker,
        "contract_id": args.contract_id,
        "venue": pair.venue,
        "bars": len(pair.dp),
        "dropped_bars": pair.dropped,
        "confounded": [ConfoundedBar(**f.summary()) for f in pair.confound.flags],
    }


def _insufficient(exc: InsufficientData) -> ToolRejected:
    return ToolRejected("rejected", f"not enough data: {exc}")


# ------------------------------------------------------------------ tools


def factor_regression(
    args: FactorRegressionIn, ctx: ToolContext, as_of: datetime
) -> FactorRegressionOut:
    pair = _load(ctx, args, as_of)
    exclude = pair.confound.mask if args.exclude_confounded else None
    try:
        res = run_regression(
            pair.returns, pair.dp, pair.factors, exclude=exclude, hac_lags=ctx.analysis.hac_lags
        )
    except InsufficientData as exc:
        raise _insufficient(exc) from None
    s = res.summary()
    return FactorRegressionOut(
        **_common(args, pair), **{k: v for k, v in s.items() if k != "beta_units"}
    )


def event_study(args: EventStudyIn, ctx: ToolContext, as_of: datetime) -> EventStudyOut:
    returns, _ = _returns(ctx, args.ticker, args.start, as_of)
    factors = _factors(ctx, args.factor_ids, args.start, as_of)
    try:
        res = run_event_study(
            returns,
            factors,
            args.event_time,
            estimation_bars=args.estimation_bars or ctx.analysis.event_estimation_bars,
            event_bars=args.event_bars or ctx.analysis.event_window_bars,
        )
    except InsufficientData as exc:
        raise _insufficient(exc) from None
    return EventStudyOut(ticker=args.ticker, **res.summary())


def placebo_test(args: PlaceboTestIn, ctx: ToolContext, as_of: datetime) -> PlaceboTestOut:
    pair = _load(ctx, args, as_of)
    length = ctx.analysis.event_window_bars
    index = pair.dp.index
    mask = pair.confound.mask.reindex(index, fill_value=False).to_numpy(dtype=bool)
    confounded = {int(i) for i in np.flatnonzero(mask)}
    dp = pair.dp.to_numpy()
    if args.event_times:
        windows: list[tuple[int, int]] = []
        for s in sorted({int(index.searchsorted(pd.Timestamp(t))) for t in args.event_times}):
            if s + length <= len(index) and all(s >= e for _, e in windows):
                windows.append((s, s + length))
    else:
        windows = event_windows(
            dp, min_move_pts=pair.rules.min_move_pts, window_bars=length, blocked=confounded
        )
    if not windows:
        raise ToolRejected("rejected", "no event window: no driver move reached the trigger size")
    ar = abnormal_returns(pair.returns, pair.factors, ~mask)
    seed = analysis_seed(ctx, as_of, "placebo_test", args.ticker, args.contract_id)
    try:
        res = run_placebo(
            len(index),
            signed_abnormal_statistic(dp, ar),
            windows,
            n=args.n or ctx.analysis.placebo_windows,
            seed=seed,
            exclude=confounded,
        )
    except InsufficientData as exc:
        raise _insufficient(exc) from None
    return PlaceboTestOut(
        **_common(args, pair),
        event_windows=[index[a].isoformat() for a, _ in windows],
        window_bars=length,
        **res.summary(),
    )


def bootstrap_beta(args: BootstrapCiIn, ctx: ToolContext, as_of: datetime) -> BootstrapCiOut:
    pair = _load(ctx, args, as_of)
    keep = ~pair.confound.mask.reindex(pair.dp.index, fill_value=False).astype(bool).to_numpy()
    y = pair.returns.to_numpy()[keep]
    x = np.column_stack(
        [np.ones(int(keep.sum())), pair.dp.to_numpy()[keep], pair.factors.to_numpy()[keep]]
    )

    def beta(rows: np.ndarray) -> float:
        i = rows.astype(int)
        coef, *_ = np.linalg.lstsq(x[i], y[i], rcond=None)
        return float(coef[1])

    seed = analysis_seed(ctx, as_of, "bootstrap_ci", args.ticker, args.contract_id)
    try:
        res = bootstrap_ci(
            np.arange(len(y), dtype=float),
            beta,
            block_len=args.block_len,
            n_boot=args.n_boot or ctx.analysis.bootstrap_draws,
            level=args.level,
            seed=seed,
        )
    except InsufficientData as exc:
        raise _insufficient(exc) from None
    return BootstrapCiOut(
        **_common(args, pair),
        beta=res.estimate,
        low=res.low,
        high=res.high,
        level=res.level,
        block_len=res.block_len,
        n_boot=res.n_boot,
        seed=res.seed,
    )


TOOLS = [
    Tool(
        "factor_regression",
        "Regress a target's bar returns on a driver's probability change and factor returns "
        "(HAC standard errors). beta is the return per 1.00 change in probability (100 points). "
        "Confounded bars are excluded and listed.",
        FactorRegressionIn,
        FactorRegressionOut,
        factor_regression,
    ),
    Tool(
        "event_study",
        "Abnormal returns of a target around an event time, after a factor model fitted on the "
        "bars before it. Returns the cumulative abnormal return (CAR), its se and p-value.",
        EventStudyIn,
        EventStudyOut,
        event_study,
    ),
    Tool(
        "placebo_test",
        "Compare the signed abnormal return of a target over a driver's event windows with the "
        "same statistic on random windows (seeded). Returns the empirical p-value.",
        PlaceboTestIn,
        PlaceboTestOut,
        placebo_test,
    ),
    Tool(
        "bootstrap_ci",
        "Block-bootstrap interval for the driver beta of a factor regression "
        "(return per 1.00 change in probability).",
        BootstrapCiIn,
        BootstrapCiOut,
        bootstrap_beta,
    ),
]
