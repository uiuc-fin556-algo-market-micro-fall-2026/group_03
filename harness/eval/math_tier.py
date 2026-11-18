"""Math tier of the evaluation harness (phase-4.md §4e): no LLM, many seeds.

Per seed, the quantitative core runs exactly as the replay runs it, through the runtime's own
functions (nothing is re-implemented here):

1. the generator writes the seed's dataset (``<data_root>/<config>_s<seed>``, git-ignored);
2. ``set_up`` stores the scenario's drivers, outcomes and targets at the first step;
3. **the math tier's prior (arm A, "deliberately uninformative")**: every cell gets an analyst
   null (``no_detectable_effect``, written as a runtime placeholder, so it needs no review). The
   system then does what it does after research that found nothing: where market evidence
   passed, the cell takes the wide neutral prior ``N(0, neutral_prior_sd^2)`` (``market_led``);
   elsewhere it stays "no detectable effect". With the null estimates in place, every target
   depends on every driver, so the attributor runs **all targets per driver**;
4. hourly steps: the ``MarketMoveDetector`` produces moves, the ``Router`` debounces them, and
   each handled move runs ``attribute_driver`` at ``as_of`` = the move (the code step of the
   market attributor) and then the verifier panel's code-only review of passed evidence;
5. at the scoring time ``T`` (one hour before the result is published), the ``Forecaster``
   (``aggregation: bayesian``, verification as configured) gives the forecast and its cells.

**Arm B (simulated analysts, in memory only, never stored):** the scoring code builds research
priors from the truth, as 4c's coverage test did: *honest* (true cells + seeded
``N(0, 0.03^2)``, stated sd 0.03) and *mis-specified* (a quarter of the true cells, sd 0.005).
They are combined with the same accepted evidence at ``T`` for each ``min_prior_sd`` floor in
``floors``. Arm B gives the combined forecast interval a meaningful coverage (arm A's is
prior-dominated) and is where ``min_prior_sd`` is judged. It is not used for recovery or null
control: the honest analyst gives every cell a number.

**True values** (units of the forecast: return over the horizon, from just before the outcome
is known): cell ``(target, driver, yes)`` = ``beta (1 - p_ref)``, ``no`` = ``-beta p_ref``, with
``p_ref`` the venue of record's ``last`` at ``T`` (the generator prices targets on that venue);
a target's true value adds its drivers' cells for the published outcomes. The true gap of a
cell is its planted beta.
"""

from __future__ import annotations

import time
from collections.abc import Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from harness.agents.attributor import attribute_driver
from harness.agents.probabilities import bayes_inputs
from harness.agents.setup import outcome_id, set_up
from harness.core.budget import BudgetMeter
from harness.core.clock import ReplayClock
from harness.core.models import (
    Claim,
    Forecast,
    ImpactEstimate,
    ImpactTarget,
    MarketEvidence,
)
from harness.core.scenario_config import ScenarioConfig, load_scenario
from harness.core.timeutils import ensure_utc
from harness.data.filestore import FileStoreAdapter
from harness.data.schema import read_manifest
from harness.eval.checks import (
    CellRecord,
    EvidenceVersionRecord,
    ForecastRecord,
    ShockBar,
)
from harness.eval.truth_access import load_truth
from harness.llm.client import FakeLLM
from harness.quant.aggregate import Driver, aggregate
from harness.runtime.detector import MarketMoveDetector
from harness.runtime.forecasting import Forecaster
from harness.runtime.router import Router
from harness.runtime.sources import DriverRef
from harness.store import RunStore
from harness.synthetic.config import SyntheticConfig, with_seed
from harness.synthetic.configs import VENUE_A as PRICING_VENUE
from harness.synthetic.generator import generate
from harness.tools import default_registry
from harness.tools.analysis import load_pair
from harness.tools.context import ToolContext
from harness.tools.registry import ToolRejected
from harness.verify.accepted import accepted_evidence
from harness.verify.panel import VerifierPanel

HONEST_SD = 0.03
BIASED_SHRINK, BIASED_SD = 0.25, 0.005
FLOORS: tuple[float | None, ...] = (None, 0.01, 0.02, 0.03)
ARM_A = "a_uninformative"
ARM_B_HONEST = "b_honest"
ARM_B_BIASED = "b_misspecified"
PRIOR_METHOD = "math tier prior: research found nothing (uninformative)"


class MathTierError(RuntimeError):
    pass


@dataclass(frozen=True)
class MathTierSettings:
    config: SyntheticConfig  # the generator config; each seed replaces its seed
    scenario: Path  # settings (trigger rules, analysis, verify); its dataset path is ignored
    seeds: tuple[int, ...]
    data_root: Path
    step: timedelta = timedelta(hours=1)
    score_lead: timedelta = timedelta(hours=1)  # T = resolution published - score_lead
    floors: tuple[float | None, ...] = FLOORS
    workers: int = 1


@dataclass(frozen=True)
class PullRecord:
    seed: int
    arm: str
    ticker: str
    contract_id: str
    floor: float | None
    prior_gap: float
    posterior_gap: float
    planted: float

    @property
    def pull(self) -> float | None:
        d = self.planted - self.prior_gap
        return None if abs(d) < 1e-12 else (self.posterior_gap - self.prior_gap) / d


@dataclass(frozen=True)
class SeedResult:
    seed: int
    dataset_id: str
    score_time: datetime
    low_snr_target: str
    null_targets: tuple[str, ...]
    cells: list[CellRecord]
    forecasts: list[ForecastRecord]
    versions: list[EvidenceVersionRecord]
    shocks: list[ShockBar]
    pulls: list[PullRecord]
    zero_cell_versions: dict[str, int]  # every stored version of a zero cell: n, passed
    moves: dict[str, int]  # detected, handled, merged/dropped
    seconds: float
    notes: list[str] = field(default_factory=list)


# ------------------------------------------------------------------ dataset


def seed_dataset(config: SyntheticConfig, seed: int, data_root: Path) -> Path:
    """Generate (or reuse, if its manifest matches) the dataset of ``seed``."""
    out = data_root / f"{config.name}_s{seed}"
    if (out / "manifest.json").is_file():
        m = read_manifest(out)
        if m.dataset_id == config.name and m.seed == seed:
            return out
    if out.exists():
        import shutil

        shutil.rmtree(out)
    generate(with_seed(config, seed), out)
    return out


# ------------------------------------------------------------------ one seed


def _prior_estimates(
    cfg: ScenarioConfig, targets: Sequence[ImpactTarget], at: datetime
) -> list[ImpactEstimate]:
    horizon = timedelta(days=cfg.research.horizon_days)
    out = []
    for t in targets:
        for cid in cfg.driver_contract_ids:
            for yes in (True, False):
                oid = outcome_id(cid, yes)
                # ASSUMPTION: the uninformative prior is an analyst null per cell, stored as a
                # runtime placeholder (no created_by: nothing to verify). docs/decisions.md
                # "Evaluation harness: math tier".
                out.append(
                    ImpactEstimate(
                        id=f"est_math_prior_{oid}_{t.id}",
                        created_at=at,
                        outcome_id=oid,
                        target_id=t.id,
                        status="no_detectable_effect",
                        horizon=horizon,
                        method=PRIOR_METHOD,
                        rationale="math tier: no research; the uninformative prior",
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


def _parse(value: str) -> datetime:
    return ensure_utc(datetime.fromisoformat(value.replace("Z", "+00:00")))


def _sim_estimates(
    *,
    seed: int,
    arm: str,
    targets: Sequence[ImpactTarget],
    drivers: Sequence[Driver],
    true_cells: dict[tuple[str, str], float],
    at: datetime,
    horizon: timedelta,
    claim_id: str,
) -> list[ImpactEstimate]:
    rng = np.random.default_rng([seed, 4, 1 if arm == ARM_B_HONEST else 2])
    out = []
    for t in targets:
        for d in drivers:
            for oid in (d.yes_outcome_id, d.no_outcome_id):
                truth = true_cells[(oid, t.id)]
                if arm == ARM_B_HONEST:
                    mean, sd = truth + float(rng.normal(0.0, HONEST_SD)), HONEST_SD
                else:
                    mean, sd = BIASED_SHRINK * truth, BIASED_SD
                out.append(
                    ImpactEstimate(
                        id=f"est_sim_{arm}_{oid}_{t.id}",
                        created_at=at,
                        outcome_id=oid,
                        target_id=t.id,
                        status="estimated",
                        mean=mean,
                        sd=sd,
                        horizon=horizon,
                        claim_ids=[claim_id],
                        method=f"simulated analyst ({arm})",
                        created_by="impact_analyst#sim",
                    )
                )
    return out


def _forecast_record(
    seed: int, ticker: str, role: str, arm: str, floor: float | None, f: Forecast, truth: float
) -> ForecastRecord:
    low = high = None
    for iv in f.intervals:
        if abs(iv.level - 0.8) < 1e-9:
            low, high = iv.low, iv.high
    if low is None and f.ci_level is not None and abs(f.ci_level - 0.8) < 1e-9:
        low, high = f.ci_low, f.ci_high
    return ForecastRecord(
        seed=seed,
        ticker=ticker,
        role=role,
        arm=arm,
        floor=floor,
        status=f.status,
        mean=f.mean,
        low=low,
        high=high,
        true_value=truth,
        method=f.method,
    )


def run_seed(settings: MathTierSettings, seed: int, run_dir: Path) -> SeedResult:
    started = time.perf_counter()
    ds = seed_dataset(settings.config, seed, settings.data_root)
    truth = load_truth(ds)
    manifest = read_manifest(ds)
    start = manifest.coverage_start + settings.step
    # ASSUMPTION: scored one hour before the result is published (as in 4c's coverage test).
    score_time = truth.resolution_published_at - settings.score_lead
    cfg = load_scenario(settings.scenario, created_at=start)
    if cfg.analysis.aggregation != "bayesian":
        raise MathTierError(f"{settings.scenario}: the math tier needs aggregation: bayesian")
    missing = sorted(set(cfg.target_tickers) - set(truth.targets))
    if missing or set(cfg.driver_contract_ids) - set(truth.drivers):
        raise MathTierError(f"scenario targets/drivers not in the dataset: {missing}")
    data = FileStoreAdapter(ds)
    run_id = f"eval_math_s{seed}"
    path = run_dir / "seeds" / f"s{seed}.sqlite"
    if path.exists():
        path.unlink()
    store = RunStore.open(path, scenario_id=cfg.scenario.id)
    notes: list[str] = []
    try:
        setup = set_up(cfg, data=data, store=store.objects, as_of=start)
        for est in _prior_estimates(cfg, setup.targets, start):
            store.objects.put(est)
        rules = cfg.scenario.trigger_rules
        router = Router(store, data, run_id=run_id, rules=rules)
        detector = MarketMoveDetector(
            data, [DriverRef(m.contract_id, m.venue) for m in setup.driver_markets], rules
        )
        budget = BudgetMeter(cfg.scenario.budget)
        clock = ReplayClock(start, score_time)
        panel = VerifierPanel(
            cfg,
            setup=lambda: setup,
            data=data,
            store=store,
            llm=FakeLLM([]),  # the math tier makes no LLM call; one would fail loudly
            budget=budget,
            registry=default_registry(),
            run_id=run_id,
        )
        agent = {
            m.contract_id: f"market_attributor#{i + 1}" for i, m in enumerate(setup.driver_markets)
        }
        shocks_at = [s.at for s in truth.shock_days]
        moves = {"detected": 0, "handled": 0, "not_handled": 0}
        shock_hour_versions: set[tuple[str, int]] = set()
        prev = start
        while prev < score_time:
            now = min(prev + settings.step, score_time)
            clock.advance_to(now)
            for event in detector.poll(prev, now):
                moves["detected"] += 1
                store.objects.put(event)
                routed = router.route(event)
                if routed.status != "handled":
                    moves["not_handled"] += 1
                    continue
                moves["handled"] += 1
                cid = event.payload["contract_id"]
                ctx = ToolContext(
                    as_of=event.created_at,
                    run_id=run_id,
                    scenario_id=cfg.scenario.id,
                    agent_id=agent[cid],
                    data=data,
                    store=store,
                    budget=budget,
                    clock=clock,
                    analysis=cfg.analysis,
                )
                lo, hi = _parse(event.payload["window_start"]), _parse(event.payload["window_end"])
                in_shock = any(lo <= s <= hi for s in shocks_at)
                for ev in attribute_driver(ctx, cid):
                    if in_shock:
                        shock_hour_versions.add((ev.id, ev.version))
                if cfg.verify.enabled:
                    panel.review(event.created_at, event)
            prev = now
        if budget.usage().llm_calls:
            raise MathTierError("the math tier made an LLM call")

        forecaster = Forecaster(
            store,
            data,
            scenario_id=cfg.scenario.id,
            rules=rules,
            analysis=cfg.analysis,
            verify=cfg.verify,
        )
        view = store.objects.as_of(score_time)
        targets = sorted(view.query(ImpactTarget), key=lambda t: t.id)
        result = forecaster.update([t.id for t in targets], score_time)
        view = store.objects.as_of(score_time)
        markets = sorted(setup.driver_markets, key=lambda m: m.contract_id)
        drivers = [
            Driver(m.contract_id, outcome_id(m.contract_id, True), outcome_id(m.contract_id, False))
            for m in markets
        ]
        probs = forecaster.probabilities(markets, score_time)

        # true values (from the truth) at T
        # ASSUMPTION: the venue of record (first alphabetically) is the venue the generator
        # prices targets on, so its last at T is the true reference probability.
        p_ref: dict[str, float] = {}
        for m in markets:
            if m.venue != PRICING_VENUE:
                raise MathTierError(
                    f"{m.contract_id}: venue of record {m.venue} is not the "
                    f"generator's pricing venue {PRICING_VENUE}"
                )
            snap = data.markets.get_snapshot(m.contract_id, as_of=score_time)
            last = snap[m.venue].last if m.venue in snap else None
            if last is None:
                raise MathTierError(f"seed {seed}: no {m.venue} last for {m.contract_id} at T")
            p_ref[m.contract_id] = float(last)
        by_ticker = {t.id: t.ticker or "" for t in targets}
        true_cells: dict[tuple[str, str], float] = {}
        true_value: dict[str, float] = {}
        for t in targets:
            tt = truth.targets[by_ticker[t.id]]
            total = 0.0
            for d in drivers:
                beta = tt.beta.get(d.contract_id, 0.0)
                p = p_ref[d.contract_id]
                true_cells[(d.yes_outcome_id, t.id)] = beta * (1 - p)
                true_cells[(d.no_outcome_id, t.id)] = -beta * p
                yes = truth.drivers[d.contract_id].outcome == "yes"
                total += true_cells[(d.yes_outcome_id if yes else d.no_outcome_id, t.id)]
            true_value[t.id] = total

        # cell records (arm A)
        cells: list[CellRecord] = []
        for t in targets:
            tt = truth.targets[by_ticker[t.id]]
            for d in drivers:
                found = view.get(f"mev_{t.id}_{d.contract_id}")
                c = result.cells[(d.yes_outcome_id, t.id)]
                accepted = c.market_evidence_ref is not None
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
                    if found.status == "insufficient_data":
                        failed = ("insufficient_data", *failed)
                    status, nw = found.status, found.n_windows
                    raw_beta, raw_se = found.beta, found.se
                cells.append(
                    CellRecord(
                        seed=seed,
                        ticker=by_ticker[t.id],
                        contract_id=d.contract_id,
                        role=tt.role,
                        planted=tt.beta.get(d.contract_id, 0.0),
                        status=status,
                        accepted=accepted,
                        failed=failed if status != "passed" else (),
                        beta=raw_beta,
                        se=raw_se,
                        gap_mean=c.gap_mean if accepted else None,
                        gap_sd=c.gap_sd if accepted else None,
                        n_windows=nw,
                    )
                )

        # forecasts: arm A from the store, arm B in memory
        forecasts: list[ForecastRecord] = []
        for t in targets:
            f = view.get(f"fct_{t.id}")
            if not isinstance(f, Forecast):
                raise MathTierError(f"seed {seed}: no forecast for {t.id}")
            role = truth.targets[by_ticker[t.id]].role
            forecasts.append(
                _forecast_record(
                    seed,
                    by_ticker[t.id],
                    role,
                    ARM_A,
                    cfg.analysis.min_prior_sd,
                    f,
                    true_value[t.id],
                )
            )
        bayes, _ = bayes_inputs(data, view, markets, score_time, probs, cfg.analysis)
        evidence = list(bayes.market_evidence)
        if cfg.verify.enabled:
            evidence = accepted_evidence(view, evidence)
        claim = Claim(
            id="clm_math_sim",
            created_at=start,
            text="simulated analyst",
            source_id="sim",
            source_url="synthetic://sim",
            quoted_span="simulated analyst prior",
            retrieved_at=start,
            published_at=start,
            confidence=0.8,
        )
        horizon = timedelta(days=cfg.research.horizon_days)
        pulls: list[PullRecord] = []
        for arm in (ARM_B_HONEST, ARM_B_BIASED):
            sims = _sim_estimates(
                seed=seed,
                arm=arm,
                targets=targets,
                drivers=drivers,
                true_cells=true_cells,
                at=start,
                horizon=horizon,
                claim_id=claim.id,
            )
            for floor in settings.floors:
                agg = aggregate(
                    scenario_id=cfg.scenario.id,
                    as_of=score_time,
                    targets=targets,
                    drivers=drivers,
                    probabilities=probs,
                    estimates=sims,
                    claims={claim.id: claim},
                    aggregation="bayesian",
                    bayes=replace(bayes, market_evidence=evidence, min_prior_sd=floor),
                )
                for f in agg.forecasts:
                    role = truth.targets[by_ticker[f.target_id]].role
                    forecasts.append(
                        _forecast_record(
                            seed,
                            by_ticker[f.target_id],
                            role,
                            arm,
                            floor,
                            f,
                            true_value[f.target_id],
                        )
                    )
                for t in targets:
                    tt = truth.targets[by_ticker[t.id]]
                    for d in drivers:
                        c = agg.cells[(d.yes_outcome_id, t.id)]
                        n = agg.cells[(d.no_outcome_id, t.id)]
                        if c.market_evidence_ref is None or c.gap_mean is None:
                            continue
                        assert c.prior_mean is not None and n.prior_mean is not None
                        pulls.append(
                            PullRecord(
                                seed=seed,
                                arm=arm,
                                ticker=by_ticker[t.id],
                                contract_id=d.contract_id,
                                floor=floor,
                                prior_gap=c.prior_mean - n.prior_mean,
                                posterior_gap=c.gap_mean,
                                planted=tt.beta.get(d.contract_id, 0.0),
                            )
                        )

        # every stored evidence version: window bars, excluded bars (confounding check)
        versions: list[EvidenceVersionRecord] = []
        zero = {"n": 0, "passed": 0}
        for latest in view.query(MarketEvidence):
            tt = truth.targets[by_ticker[latest.target_id]]
            planted = tt.beta.get(latest.contract_id, 0.0)
            for row in view.history(latest.id):
                if not isinstance(row, MarketEvidence):
                    continue
                ev = row
                if planted == 0.0:
                    zero["n"] += 1
                    zero["passed"] += int(ev.status == "passed")
                bars: list[datetime] = []
                big: list[datetime] = []
                ctx = ToolContext(
                    as_of=ev.as_of,
                    run_id=run_id,
                    scenario_id=cfg.scenario.id,
                    agent_id=agent[ev.contract_id],
                    data=data,
                    store=store,
                    budget=budget,
                    clock=clock,
                    analysis=cfg.analysis,
                )
                try:
                    pair = load_pair(
                        ctx,
                        ticker=by_ticker[ev.target_id],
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
                    big = [
                        ts.to_pydatetime()
                        for ts, x in zip(index, pair.dp.to_numpy(), strict=True)
                        if abs(float(x)) * 100.0 >= thr - 1e-9
                    ]
                versions.append(
                    EvidenceVersionRecord(
                        seed=seed,
                        ticker=by_ticker[ev.target_id],
                        contract_id=ev.contract_id,
                        version=ev.version,
                        as_of=ev.as_of,
                        lookback_start=ev.lookback_start,
                        status=ev.status,
                        window_bars=tuple(bars),
                        excluded_bars=tuple(_parse(x["ts"]) for x in ev.excluded_windows),
                        triggered_in_shock_hour=(ev.id, ev.version) in shock_hour_versions,
                        big_move_bars=tuple(big),
                    )
                )
        shocks = [ShockBar(seed=seed, bar_ts=s.bar_ts) for s in truth.shock_days]
    finally:
        store.close()
    return SeedResult(
        seed=seed,
        dataset_id=manifest.dataset_id,
        score_time=score_time,
        low_snr_target=truth.low_snr_target,
        null_targets=tuple(truth.null_targets),
        cells=cells,
        forecasts=forecasts,
        versions=versions,
        shocks=shocks,
        pulls=pulls,
        zero_cell_versions=zero,
        moves=moves,
        seconds=time.perf_counter() - started,
        notes=notes,
    )


def _run_one(args: tuple[MathTierSettings, int, Path]) -> SeedResult:
    return run_seed(*args)


def run_seeds(settings: MathTierSettings, run_dir: Path) -> list[SeedResult]:
    jobs = [(settings, s, run_dir) for s in settings.seeds]
    if settings.workers <= 1 or len(jobs) == 1:
        return [_run_one(j) for j in jobs]
    with ProcessPoolExecutor(max_workers=min(settings.workers, len(jobs))) as pool:
        return list(pool.map(_run_one, jobs))


def to_jsonable(x: Any) -> Any:
    if isinstance(x, datetime):
        return x.isoformat()
    if isinstance(x, dict):
        return {str(k): to_jsonable(v) for k, v in x.items()}
    if isinstance(x, list | tuple):
        return [to_jsonable(v) for v in x]
    return x
