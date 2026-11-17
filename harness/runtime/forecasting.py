"""Forecast versioning and the changelog (phase-3.md §3d). Plain code; the reporter only writes
the "why" of a material change caused by research.

**Material change** (:func:`material_change`), comparing a target's previous forecast version
with the new one:

- the mean moved by more than ``material_mean_change`` times the **old** forecast's sd, the sd
  recovered from its interval: ``sd = (ci_high - ci_low) / (2 z)``, ``z`` from ``ci_level``
  (with a zero-width old interval, any move counts);
- the status changed (estimated / no detectable effect / pending);
- both estimated, and the interval started or stopped containing zero.

The first version of a target is ``initial``, not material.

**Re-weighting** (:class:`Forecaster`) is code, not LLM: the aggregator recomputes the affected
targets with the driver probabilities and the store as they were at the event's time. A driver
whose venue of record has published its result counts as certain (p = 1 or 0). A new
``Forecast`` version is written only when its status, numbers, probabilities or input estimates
differ from the latest one. Affected targets: the router's ``aggregator:`` tags, the targets of
estimates written during the event, and every target on a heartbeat.
See docs/decisions.md "Forecast versioning and changelog".
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from statistics import NormalDist
from typing import Literal

from harness.agents.probabilities import driver_probabilities
from harness.core.models import (
    Claim,
    DriverMarket,
    Forecast,
    ImpactEstimate,
    ImpactTarget,
    Outcome,
    TriggerRules,
)
from harness.core.timeutils import ensure_utc
from harness.data.interfaces import DataSource
from harness.quant.aggregate import DEFAULT_CI_LEVEL, Cell, Driver, aggregate
from harness.runtime.router import RoutedEvent
from harness.store import RunStore, StoreView

_CONTENT = (
    "status",
    "mean",
    "ci_low",
    "ci_high",
    "ci_level",
    "input_estimate_ids",
    "probabilities_used",
)

_EPS = 1e-12


@dataclass(frozen=True)
class Materiality:
    kind: Literal["initial", "material", "minor"]
    reasons: list[str] = field(default_factory=list)

    @property
    def material(self) -> bool:
        return self.kind == "material"


def forecast_sd(f: Forecast) -> float | None:
    """The sd implied by an estimated forecast's normal interval, or None."""
    if f.status != "estimated" or f.ci_low is None or f.ci_high is None or f.ci_level is None:
        return None
    z = NormalDist().inv_cdf(0.5 + f.ci_level / 2)
    return (f.ci_high - f.ci_low) / (2 * z)


def _contains_zero(f: Forecast) -> bool:
    assert f.ci_low is not None and f.ci_high is not None
    return f.ci_low <= 0.0 <= f.ci_high


def material_change(old: Forecast | None, new: Forecast, threshold: float) -> Materiality:
    if old is None:
        return Materiality("initial", ["first forecast version"])
    reasons: list[str] = []
    if old.status != new.status:
        reasons.append(f"status {old.status} -> {new.status}")
    elif new.status == "estimated":
        assert old.mean is not None and new.mean is not None
        sd = forecast_sd(old)
        delta = new.mean - old.mean
        if sd is not None and sd > _EPS:
            moved = delta / sd
            if abs(moved) > threshold:
                reasons.append(f"mean moved {moved:.2f} sd (threshold {threshold:g})")
        elif abs(delta) > _EPS:
            reasons.append("mean moved with a zero-width interval before")
        was, now = _contains_zero(old), _contains_zero(new)
        if was and not now:
            reasons.append("interval now excludes zero")
        elif now and not was:
            reasons.append("interval now contains zero")
    return Materiality("material" if reasons else "minor", reasons)


# ================================================================== re-weighting


@dataclass(frozen=True)
class ForecastUpdate:
    target_id: str
    old: Forecast | None
    new: Forecast
    materiality: Materiality


@dataclass(frozen=True)
class ReweightResult:
    at: datetime
    updates: list[ForecastUpdate]
    unchanged: list[str]  # affected targets whose forecast did not change
    probabilities: dict[str, float | None]  # contract id -> p used
    cells: dict[tuple[str, str], Cell]


def _drivers(view: StoreView) -> tuple[list[DriverMarket], list[Driver]]:
    markets = sorted(view.query(DriverMarket), key=lambda m: m.contract_id)
    outcomes = view.query(Outcome)
    drivers = []
    for m in markets:
        single = {
            o.components[m.contract_id]: o.id
            for o in outcomes
            if list(o.components) == [m.contract_id]
        }
        yes = single.get(True, f"out_{m.contract_id}_yes")
        no = single.get(False, f"out_{m.contract_id}_no")
        drivers.append(Driver(m.contract_id, yes, no))
    return markets, drivers


class Forecaster:
    def __init__(
        self,
        store: RunStore,
        data: DataSource,
        *,
        scenario_id: str,
        rules: TriggerRules,
        ci_level: float = DEFAULT_CI_LEVEL,
    ) -> None:
        self._store = store
        self._data = data
        self._scenario_id = scenario_id
        self._rules = rules
        self._ci_level = ci_level

    def affected(self, routed: RoutedEvent, written: Iterable[str]) -> list[str]:
        """Target ids to re-aggregate after ``routed``, given the ids written while handling it."""
        view = self._store.objects.as_of(routed.event.created_at)
        out = {t.split(":", 1)[1] for t in routed.tags if t.startswith("aggregator:")}
        if routed.event.kind == "heartbeat":
            out |= {t.id for t in view.query(ImpactTarget)}
        for oid in written:
            if oid.startswith("est_"):
                est = view.get(oid)
                if isinstance(est, ImpactEstimate):
                    out.add(est.target_id)
        return sorted(out)

    def probabilities(
        self, markets: Sequence[DriverMarket], at: datetime
    ) -> dict[str, float | None]:
        probs = {k: v.p for k, v in driver_probabilities(self._data, markets, at).items()}
        record = {(m.contract_id, m.venue) for m in markets}
        for c in self._data.markets.list_contracts(as_of=at):
            if (c.contract_id, c.venue) not in record or c.resolved_at is None:
                continue
            if c.resolved_at <= at and c.resolution is not None:
                probs[c.contract_id] = 1.0 if c.resolution == "yes" else 0.0
        return probs

    def update(self, target_ids: Sequence[str], at: datetime) -> ReweightResult:
        """Re-aggregate ``target_ids`` at ``at`` and store the forecasts that changed."""
        at = ensure_utc(at)
        view = self._store.objects.as_of(at)
        wanted = set(target_ids)
        targets = [t for t in view.query(ImpactTarget) if t.id in wanted]
        markets, drivers = _drivers(view)
        probs = self.probabilities(markets, at)
        agg = aggregate(
            scenario_id=self._scenario_id,
            as_of=at,
            targets=targets,
            drivers=drivers,
            probabilities=probs,
            estimates=view.query(ImpactEstimate),
            claims={c.id: c for c in view.query(Claim)},
            ci_level=self._ci_level,
        )
        updates: list[ForecastUpdate] = []
        unchanged: list[str] = []
        for fresh in sorted(agg.forecasts, key=lambda f: f.target_id):
            old = view.get(fresh.id)
            if old is not None and not isinstance(old, Forecast):
                raise TypeError(f"{fresh.id} is not a Forecast")
            if old is None:
                new = fresh
            elif all(getattr(old, k) == getattr(fresh, k) for k in _CONTENT):
                unchanged.append(fresh.target_id)
                continue
            else:
                new = old.next_version(
                    created_at=at, as_of=at, **{k: getattr(fresh, k) for k in _CONTENT}
                )
            self._store.objects.put(new)
            m = material_change(old, new, self._rules.material_mean_change)
            updates.append(ForecastUpdate(fresh.target_id, old, new, m))
        return ReweightResult(at, updates, unchanged, probs, agg.cells)
