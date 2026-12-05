"""What-if picks (session 5d, the "Pick the winners" screen). Math in code, never the LLM.

``GET /scenarios/{id}/what-if?picks=A:yes,B:no&as_of=``: for every target, the forecast with the
picked drivers' outcomes fixed (probability 1 or 0) and every other driver at its market odds,
next to the forecast with every driver at its market odds. Both come from
:meth:`harness.runtime.forecasting.Forecaster.compute`, the replay's own forecaster at ``as_of``
(same cells, bands, joint model and Monte Carlo seed), so the difference between the two is the
picks' effect and not Monte Carlo noise from a new seed. **Nothing is written to the store.**

ASSUMPTION (docs/decisions.md "What-if picks"): the other drivers keep their market odds; they are
not conditioned on the picks through the copula (open question §16.5).

**Null is a status.** A picked cell that is "no detectable effect" is reported with its status
and no mean, and ``rests_on`` counts how many picks have a number behind them.

Validation (422): a malformed pick, an unknown contract id, the same contract twice, and a pick
that contradicts a result the venue of record has published by ``as_of``.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Literal

from harness.api.models import (
    DroppedPick,
    PickEffect,
    RestsOn,
    WhatIfDriver,
    WhatIfForecast,
    WhatIfOut,
    WhatIfTarget,
)
from harness.api.queries import meta, require_config
from harness.api.runs import ApiError, ReadAt, old_run
from harness.core.models import DriverMarket, Forecast, Outcome
from harness.data.interfaces import DataSource
from harness.quant.aggregate import Cell, Driver
from harness.runtime.forecasting import Forecaster, _drivers

Pick = tuple[str, bool]  # contract id, outcome (True = yes)
MAX_PICKS = 64


def parse_picks(raw: str | None) -> list[Pick]:
    """``"A:yes,B:no"`` -> ``[("A", True), ("B", False)]``; empty or absent -> no picks."""
    out: list[Pick] = []
    if not raw:
        return out
    parts = [p.strip() for p in raw.split(",") if p.strip()]
    if len(parts) > MAX_PICKS:
        raise ApiError(422, f"at most {MAX_PICKS} picks")
    for part in parts:
        cid, sep, value = part.rpartition(":")
        if not sep or not cid or value not in ("yes", "no"):
            raise ApiError(422, f"a pick is CONTRACT:yes or CONTRACT:no, not {part!r}")
        out.append((cid, value == "yes"))
    seen: set[str] = set()
    for cid, _ in out:
        if cid in seen:
            raise ApiError(422, f"{cid!r} is picked more than once")
        seen.add(cid)
    return out


def _resolved(data: DataSource, markets: Sequence[DriverMarket], at: datetime) -> dict[str, bool]:
    """Contract id -> published result on its venue of record by ``at`` (as the forecaster)."""
    record = {(m.contract_id, m.venue) for m in markets}
    out: dict[str, bool] = {}
    for c in data.markets.list_contracts(as_of=at):
        if (c.contract_id, c.venue) not in record or c.resolved_at is None:
            continue
        if c.resolved_at <= at and c.resolution is not None:
            out[c.contract_id] = c.resolution == "yes"
    return out


def _forecast(f: Forecast) -> WhatIfForecast:
    return WhatIfForecast(
        status=f.status,
        mean=f.mean,
        sd=f.sd,
        ci_low=f.ci_low,
        ci_high=f.ci_high,
        ci_level=f.ci_level,
        intervals=list(f.intervals) or None,
        shape=f.shape,
        probabilities_used=dict(f.probabilities_used),
    )


def _number(c: Cell | None) -> float | None:
    """A cell's mean for the arithmetic: a null counts as no effect; pending is undefined."""
    if c is None or c.status == "pending":
        return None
    if c.status == "no_detectable_effect":
        return 0.0
    return c.mean


def _effect(
    d: Driver, outcome: bool, target: str, cells: Mapping[tuple[str, str], Cell], p: float | None
) -> PickEffect:
    oid = d.yes_outcome_id if outcome else d.no_outcome_id
    cell = cells.get((oid, target))
    yes, no = cells.get((d.yes_outcome_id, target)), cells.get((d.no_outcome_id, target))
    status = cell.status if cell is not None else "pending"
    shift = None
    my, mn = _number(yes), _number(no)
    both_null = all(c is not None and c.status == "no_detectable_effect" for c in (yes, no))
    if p is not None and my is not None and mn is not None and not both_null:
        shift = (my if outcome else mn) - (p * my + (1 - p) * mn)
    estimated = cell is not None and cell.status == "estimated"
    return PickEffect(
        contract_id=d.contract_id,
        picked="yes" if outcome else "no",
        outcome_id=oid,
        cell_status=status,
        cell_mean=cell.mean if estimated and cell is not None else None,
        cell_sd=cell.sd if estimated and cell is not None else None,
        p_market=p,
        shift=shift,
    )


def what_if(
    r: ReadAt,
    data: DataSource | None,
    raw_picks: str | None,
    on_resolved: Literal["reject", "drop"] = "reject",
) -> WhatIfOut:
    """``on_resolved="drop"`` (phase 5e): a pick a published result contradicts is left out and
    listed in ``dropped`` instead of answering 422, so a screen scrubbed past a result can keep
    its other picks without a failed request."""
    cfg = require_config(r)
    if data is None:
        raise old_run("its dataset is no longer available or has changed")
    picks = parse_picks(raw_picks)
    at = r.as_of
    view = r.store.objects.as_of(at)
    markets, drivers = _drivers(view)
    by_id = {d.contract_id: d for d in drivers}
    unknown = sorted(cid for cid, _ in picks if cid not in by_id)
    if unknown:
        raise ApiError(422, f"unknown contract id(s) at this time: {', '.join(unknown)}")
    resolved = _resolved(data, markets, at)
    dropped: list[DroppedPick] = []
    for cid, outcome in list(picks):
        if cid in resolved and resolved[cid] != outcome:
            result: Literal["yes", "no"] = "yes" if resolved[cid] else "no"
            if on_resolved == "reject":
                raise ApiError(
                    422, f"{cid} has already resolved {result}; it can't be picked otherwise"
                )
            dropped.append(DroppedPick(contract_id=cid, resolved=result))
            picks.remove((cid, outcome))
    fixed = dict(picks)
    forecaster = Forecaster(
        r.store,
        data,
        scenario_id=cfg.scenario.id,
        rules=cfg.scenario.trigger_rules,
        analysis=cfg.analysis,
        verify=cfg.verify,
    )
    markets_p = forecaster.probabilities(markets, at)
    target_ids = sorted({f.target_id for f in view.query(Forecast)})
    market = forecaster.compute(target_ids, at)
    picked = forecaster.compute(target_ids, at, fixed=fixed) if fixed else market
    by_target = {f.target_id: f for f in market.forecasts}
    joint = next((f.joint_model for f in market.forecasts if f.joint_model), None)
    targets: list[WhatIfTarget] = []
    for f in sorted(picked.forecasts, key=lambda x: x.target_id):
        base = by_target[f.target_id]
        # 7c v3: a scoped driver has no term for a target outside its scope
        effects = [
            _effect(by_id[cid], outcome, f.target_id, picked.cells, markets_p.get(cid))
            for cid, outcome in picks
            if by_id[cid].applies_to(f.target_id)
        ]
        not_exposed = [cid for cid, _ in picks if not by_id[cid].applies_to(f.target_id)]
        change = None
        # no pick with a defined shift: the picks have no detectable effect here (absent, not 0)
        moved = any(e.shift is not None for e in effects)
        if moved and f.status == "estimated" and base.status == "estimated":
            assert f.mean is not None and base.mean is not None
            change = f.mean - base.mean
        targets.append(
            WhatIfTarget(
                target_id=f.target_id,
                not_exposed=not_exposed or None,
                picked=_forecast(f),
                market=_forecast(base),
                change=change,
                rests_on=RestsOn(
                    picks=len(effects),
                    estimated=sum(e.cell_status == "estimated" for e in effects),
                    no_detectable_effect=sum(
                        e.cell_status == "no_detectable_effect" for e in effects
                    ),
                    pending=sum(e.cell_status == "pending" for e in effects),
                ),
                picks=effects,
            )
        )
    titles = {m.contract_id: m.title for m in markets}
    outcomes = {o.id: o.label for o in view.query(Outcome)}
    labels = {m.contract_id: outcomes.get(m.outcome_id) for m in markets}
    out_drivers = [
        WhatIfDriver(
            contract_id=d.contract_id,
            title=titles.get(d.contract_id, d.contract_id),
            label=labels.get(d.contract_id),
            no_label=outcomes.get(d.no_outcome_id),
            yes_outcome_id=d.yes_outcome_id,
            no_outcome_id=d.no_outcome_id,
            p=markets_p.get(d.contract_id),
            resolved=None
            if d.contract_id not in resolved
            else ("yes" if resolved[d.contract_id] else "no"),
            picked=None
            if d.contract_id not in fixed
            else ("yes" if fixed[d.contract_id] else "no"),
            scope=None if d.target_scope is None else sorted(d.target_scope),
        )
        for d in sorted(drivers, key=lambda d: d.target_scope is not None)  # scoped last
    ]
    return WhatIfOut(
        meta=meta(r),
        horizon_days=cfg.research.horizon_days,
        joint_model=joint,
        drivers=out_drivers,
        targets=targets,
        dropped=dropped,
    )
