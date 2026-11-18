"""Records both tiers build from a store, the data and the truth (see :mod:`harness.eval.checks`).

- :func:`true_values`: true cells and target values at the scoring time;
- :func:`cell_records`: one :class:`CellRecord` per (target, driver) from the forecast's cells;
- :func:`version_records`: every stored market-evidence version with the bars its event windows
  covered, the bars it excluded, and its bars past the trigger threshold.

The truth arrives from :mod:`harness.eval.truth_access`; these functions never read files.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

import pandas as pd

from harness.core.budget import BudgetMeter
from harness.core.clock import ReplayClock
from harness.core.models import DriverMarket, Event, ImpactTarget, MarketEvidence
from harness.core.scenario_config import ScenarioConfig
from harness.core.timeutils import ensure_utc
from harness.data.interfaces import DataSource
from harness.eval.checks import CellRecord, EvidenceVersionRecord
from harness.eval.truth_access import Truth
from harness.quant.aggregate import Cell, Driver
from harness.quant.combine import CellPrior, combine_driver
from harness.store import RunStore
from harness.store.objects import StoreView
from harness.synthetic.configs import VENUE_A as PRICING_VENUE
from harness.tools.analysis import driver_controls, load_pair
from harness.tools.context import ToolContext
from harness.tools.registry import ToolRejected


class RecordError(RuntimeError):
    pass


@dataclass(frozen=True)
class TrueValues:
    p_ref: dict[str, float]  # contract id -> venue of record's last at the scoring time
    cells: dict[tuple[str, str], float]  # (outcome id, target id) -> true cell
    targets: dict[str, float]  # target id -> true value for the published outcomes


def parse_time(value: str) -> datetime:
    return ensure_utc(datetime.fromisoformat(value.replace("Z", "+00:00")))


def true_values(
    truth: Truth,
    data: DataSource,
    markets: Sequence[DriverMarket],
    drivers: Sequence[Driver],
    targets: Sequence[ImpactTarget],
    at: datetime,
) -> TrueValues:
    """Cell ``yes`` = ``beta (1 - p_ref)``, ``no`` = ``-beta p_ref``; a target adds its drivers'
    cells for the published outcomes."""
    p_ref: dict[str, float] = {}
    for m in markets:
        # ASSUMPTION: the venue of record (first alphabetically) is the venue the generator
        # prices targets on, so its last at the scoring time is the true reference probability.
        if m.venue != PRICING_VENUE:
            raise RecordError(
                f"{m.contract_id}: venue of record {m.venue} is not the generator's pricing "
                f"venue {PRICING_VENUE}"
            )
        snap = data.markets.get_snapshot(m.contract_id, as_of=at)
        last = snap[m.venue].last if m.venue in snap else None
        if last is None:
            raise RecordError(f"no {m.venue} last for {m.contract_id} at {at.isoformat()}")
        p_ref[m.contract_id] = float(last)
    cells: dict[tuple[str, str], float] = {}
    values: dict[str, float] = {}
    for t in targets:
        tt = truth.targets[t.ticker or ""]
        total = 0.0
        for d in drivers:
            beta = tt.beta.get(d.contract_id, 0.0)
            p = p_ref[d.contract_id]
            cells[(d.yes_outcome_id, t.id)] = beta * (1 - p)
            cells[(d.no_outcome_id, t.id)] = -beta * p
            yes = truth.drivers[d.contract_id].outcome == "yes"
            total += cells[(d.yes_outcome_id if yes else d.no_outcome_id, t.id)]
        values[t.id] = total
    return TrueValues(p_ref, cells, values)


def _gap(yes: Cell, no: Cell) -> tuple[float, float] | None:
    """The cell pair's gap and its sd: the posterior's when market evidence was combined, else
    ``mean_yes - mean_no`` with independent sds (the 4c prior's ASSUMPTION)."""
    if yes.status != "estimated" or no.status != "estimated":
        return None
    if yes.gap_mean is not None and yes.gap_sd is not None:
        return yes.gap_mean, yes.gap_sd
    if yes.mean is None or no.mean is None or yes.sd is None or no.sd is None:
        return None
    return yes.mean - no.mean, math.sqrt(yes.sd**2 + no.sd**2)


def cell_records(
    seed: int,
    view: StoreView,
    cells: Mapping[tuple[str, str], Cell],
    targets: Sequence[ImpactTarget],
    drivers: Sequence[Driver],
    truth: Truth,
    *,
    neutral_prior_sd: float = 0.10,
) -> list[CellRecord]:
    """``accepted``: both outcomes of the driver have a number in the forecast. The unselected gap
    (4g) combines the raw beta/se with the neutral prior whatever the evidence's status."""
    out: list[CellRecord] = []
    for t in targets:
        tt = truth.targets[t.ticker or ""]
        for d in drivers:
            found = view.get(f"mev_{t.id}_{d.contract_id}")
            gap = _gap(cells[(d.yes_outcome_id, t.id)], cells[(d.no_outcome_id, t.id)])
            failed: tuple[str, ...] = ()
            status, nw = "none", 0
            raw_beta: float | None = None
            raw_se: float | None = None
            if isinstance(found, MarketEvidence):
                # a condition that was not evaluated (None) is not a failed one
                failed = tuple(
                    name
                    for name, ok in (
                        ("move_past_threshold", found.move_past_threshold),
                        ("residual_significant", found.residual_significant),
                        ("placebo_clear", found.placebo_clear),
                    )
                    if ok is False
                )
                if found.multiple_testing_clear is False:
                    failed = (*failed, "multiple_testing")
                if found.status == "insufficient_data":
                    failed = ("insufficient_data", *failed)
                status, nw = found.status, found.n_windows
                raw_beta, raw_se = found.beta, found.se
            unsel = None
            if raw_beta is not None and raw_se is not None and raw_se > 0:
                post = combine_driver(
                    CellPrior.neutral(neutral_prior_sd),
                    CellPrior.neutral(neutral_prior_sd),
                    beta=raw_beta,
                    se=raw_se,
                )
                unsel = (post.gap_mean, post.gap_sd)
            out.append(
                CellRecord(
                    seed=seed,
                    ticker=t.ticker or "",
                    contract_id=d.contract_id,
                    role=tt.role,
                    planted=tt.beta.get(d.contract_id, 0.0),
                    status=status,
                    accepted=gap is not None,
                    failed=failed if status != "passed" else (),
                    beta=raw_beta,
                    se=raw_se,
                    gap_mean=gap[0] if gap else None,
                    gap_sd=gap[1] if gap else None,
                    n_windows=nw,
                    unselected_gap_mean=unsel[0] if unsel else None,
                    unselected_gap_sd=unsel[1] if unsel else None,
                )
            )
    return out


def _covered_bars(dp_index: pd.DatetimeIndex, starts: Sequence[datetime], n: int) -> list[datetime]:
    pos = {ts: i for i, ts in enumerate(dp_index)}
    out: list[datetime] = []
    for s in starts:
        i = pos.get(pd.Timestamp(s))
        if i is None:
            continue
        out += [dp_index[j].to_pydatetime() for j in range(i, min(i + n, len(dp_index)))]
    return out


def version_records(
    seed: int,
    *,
    view: StoreView,
    store: RunStore,
    data: DataSource,
    cfg: ScenarioConfig,
    truth: Truth,
    run_id: str,
    at: datetime,
) -> tuple[list[EvidenceVersionRecord], dict[str, int]]:
    """Every evidence version visible at ``at``, and the zero cells' version counts."""
    tickers = {t.id: t.ticker or "" for t in view.query(ImpactTarget)}
    shocks_at = [s.at for s in truth.shock_days]
    budget = BudgetMeter(cfg.scenario.budget)
    versions: list[EvidenceVersionRecord] = []
    zero = {"n": 0, "passed": 0}
    for latest in sorted(view.query(MarketEvidence), key=lambda e: e.id):
        planted = truth.targets[tickers[latest.target_id]].beta.get(latest.contract_id, 0.0)
        for row in view.history(latest.id):
            if not isinstance(row, MarketEvidence):
                continue
            ev = row
            if planted == 0.0:
                zero["n"] += 1
                zero["passed"] += int(ev.status == "passed")
            in_shock = False
            move = view.get(ev.event_id) if ev.event_id else None
            if isinstance(move, Event) and "window_start" in move.payload:
                lo = parse_time(move.payload["window_start"])
                hi = parse_time(move.payload["window_end"])
                in_shock = any(lo <= s <= hi for s in shocks_at)
            bars: list[datetime] = []
            big: list[datetime] = []
            ctx = ToolContext(
                as_of=ev.as_of,
                run_id=run_id,
                scenario_id=cfg.scenario.id,
                agent_id="scorer",
                data=data,
                store=store,
                budget=budget,
                clock=ReplayClock(ev.as_of, ev.as_of),
                analysis=cfg.analysis,
            )
            try:
                pair = load_pair(
                    ctx,
                    ticker=tickers[ev.target_id],
                    contract_id=ev.contract_id,
                    start=ev.lookback_start,
                    as_of=ev.as_of,
                )
            except ToolRejected:
                pass  # the attributor saw no data either (insufficient_data)
            else:
                index = pd.DatetimeIndex(pair.dp.index)
                bars = _covered_bars(index, ev.window_starts, cfg.analysis.event_window_bars)
                thr = pair.rules.min_move_pts
                # every driver's move counts (4f: one regression with all drivers)
                dps = pd.concat(
                    [
                        pair.dp.rename("__dp"),
                        driver_controls(
                            ctx,
                            exclude=ev.contract_id,
                            index=index,
                            start=ev.lookback_start,
                            as_of=ev.as_of,
                        ),
                    ],
                    axis=1,
                )
                biggest = dps.abs().max(axis=1, skipna=True).to_numpy()
                big = [
                    ts.to_pydatetime()
                    for ts, x in zip(index, biggest, strict=True)
                    if float(x) * 100.0 >= thr - 1e-9
                ]
            versions.append(
                EvidenceVersionRecord(
                    seed=seed,
                    ticker=tickers[ev.target_id],
                    contract_id=ev.contract_id,
                    version=ev.version,
                    as_of=ev.as_of,
                    lookback_start=ev.lookback_start,
                    status=ev.status,
                    window_bars=tuple(bars),
                    excluded_bars=tuple(parse_time(x["ts"]) for x in ev.excluded_windows),
                    triggered_in_shock_hour=in_shock,
                    big_move_bars=tuple(big),
                )
            )
    return versions, zero
