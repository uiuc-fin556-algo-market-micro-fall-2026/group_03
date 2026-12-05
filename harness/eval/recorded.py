"""Evaluation of replays on recorded data, without ground truth (phase-7.md §7c).

The rules were fixed before any result (docs/decisions.md "7c freeze"), and this module applies
them as written:

- **Realized outcome:** each driver contract's resolution in the dataset.
- **Clear time** ``T``: the first time every driver contract's ``last`` trade was at or past
  ``CLEAR_LEVEL`` toward its realized side (``last`` >= 0.95 for a yes, <= 0.05 for a no), with
  every contract's latest trade counted; else the latest ``resolved_at``.
- **Forecast read:** the run's evidence as stored at ``T``. It is conditioned on the realized
  outcome through :meth:`Forecaster.compute` with ``fixed`` (the "what if" path, which treats each
  driver exactly as a resolved one). That gives "the forecast's conditional mean and interval
  for that outcome", read from the realized row of the conditional matrix. The stored forecast
  version current at ``T`` is listed as well.
- **Realized abnormal return:** :func:`harness.quant.event_study.event_study`, with the frozen
  scenario's ``factor_ids``, fitted on ``event_estimation_bars`` bars before the event bar. The
  event bar is the first bar stamped after ``T``. The window is ``PRIMARY_BARS`` (1) bar,
  plus ``SECONDARY_BARS`` (5) as the labelled secondary check against the same forecast.
- **Coverage:** the share of targets with a number whose 1-day realized abnormal return lies in
  the 80% and 95% intervals, as in the synthetic tier (``forecast_hits``). The mean error is
  realized minus forecast mean. Targets with no number (null or pending) are counted beside it.
  Primary set: ``primary: true`` in the targets file. Secondary set: every target.
- **Negative controls:** ``role: negative_control`` should be "no detectable effect".
- **Stability:** forecast versions per target from the changelog, split by trigger kind.

A run that stopped before ``T`` can be read at an earlier ``state_at`` instead, when the user has
accepted that state as the run's result (7c v2.1): the evidence as stored at ``state_at``, still
conditioned on the realized outcome and scored against the same realized returns. The report
says so next to the run. The second run can be another LLM run instead of the rule baseline
(``labels``); the JSON keys stay ``llm`` and ``rule``, and ``labels`` names what they hold.

Also shown, and labelled as added after the freeze (before any result was computed): the mean
absolute error against that of a zero-effect forecast, the event-study p-value of each realized
abnormal return, and the escalation analysis the user asked for (estimates whose review was
escalated by a given reason, and the comparison with their targets set aside).

The targets file (roles, primary flag) is read only here, never by agents or tools. No LLM call.
"""

from __future__ import annotations

import json
import re
import statistics
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pandas as pd
import yaml

from harness.agents.setup import outcome_id
from harness.core.models import DriverMarket, Forecast, ImpactEstimate, ImpactTarget
from harness.core.scenario_config import ScenarioConfig, load_scenario
from harness.core.timeutils import ensure_utc
from harness.data.filestore import FileStoreAdapter
from harness.data.interfaces import DataSource
from harness.data.recorded.config import load_contracts
from harness.eval.eval_only import EvalOnlyError, read_eval_only
from harness.eval.math_tier import to_jsonable
from harness.eval.records import parse_time
from harness.quant.aggregate import Cell
from harness.quant.event_study import event_study
from harness.quant.holm import holm
from harness.quant.regression import InsufficientData
from harness.runtime.forecasting import Forecaster
from harness.store import RunStore

CLEAR_LEVEL = 0.95
PRIMARY_BARS = 1  # trading days (the frozen rule; equals horizon_days and event_window_bars)
SECONDARY_BARS = 5
LEVELS = (0.8, 0.95)
HISTORY = timedelta(days=200)  # enough daily bars for the estimation window
# The rationale_ids gate refusing a claim id in its short form ("clm_017"), not the stored id
# ("rationale mentions clm_017, which does not exist at ..."). Reviewer objections that quote
# short ids in their own words do not match.
SHORT_CLAIM_ID = re.compile(r"mentions clm_\d+, which does not exist")


class RecordedEvalError(RuntimeError):
    pass


@dataclass(frozen=True)
class TargetRole:
    ticker: str
    role: str  # "exposure" | "negative_control"
    primary: bool


def load_target_roles(path: Path) -> dict[str, TargetRole]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    out = {}
    for t in raw["targets"]:
        out[str(t["ticker"])] = TargetRole(str(t["ticker"]), str(t["role"]), bool(t["primary"]))
    return out


# ------------------------------------------------------------------ outcome and clear time


@dataclass(frozen=True)
class ClearTime:
    at: datetime
    how: str  # "trades" | "resolved_at"
    realized: dict[str, bool]  # contract id -> resolved yes
    resolved_at: dict[str, datetime]


def clear_time(
    data: DataSource, drivers: dict[str, str], *, level: float = CLEAR_LEVEL
) -> ClearTime:
    """When the realized outcome became clear (module docstring). ``drivers``: id -> venue."""
    contract_ids = sorted(drivers)
    infos = {
        c.contract_id: c
        for c in data.markets.list_contracts(as_of=data.manifest.coverage_end)
        if drivers.get(c.contract_id) == c.venue
    }
    realized: dict[str, bool] = {}
    resolved: dict[str, datetime] = {}
    for cid in contract_ids:
        info = infos.get(cid)
        if info is None or info.resolution is None or info.resolved_at is None:
            raise RecordedEvalError(f"driver {cid} is not resolved in the dataset")
        if info.resolution not in ("yes", "no"):
            raise RecordedEvalError(f"driver {cid} resolved {info.resolution!r}, not yes/no")
        realized[cid] = info.resolution == "yes"
        resolved[cid] = info.resolved_at
    last_resolved = max(resolved.values())
    cols = {}
    for cid in contract_ids:
        q = data.markets.get_history(
            cid,
            infos[cid].opens_at,
            as_of=last_resolved + timedelta(minutes=1),
            venue=drivers[cid],
        )
        s = pd.Series(q["last"].to_numpy(dtype=float), index=pd.DatetimeIndex(q["ts"]))
        s = s.dropna()
        s = s[s.index <= last_resolved]
        cols[cid] = s if realized[cid] else 1.0 - s  # probability of the realized side
    frame = pd.DataFrame(cols).sort_index().ffill()
    ok = frame.notna().all(axis=1) & (frame >= level - 1e-12).all(axis=1)
    if ok.any():
        at = pd.Timestamp(frame.index[ok.to_numpy()][0]).to_pydatetime()
        return ClearTime(at, "trades", realized, resolved)
    return ClearTime(last_resolved, "resolved_at", realized, resolved)


def sealed_outcomes(name: str, contracts_file: Path, *, root: Path = Path(".")) -> dict[str, bool]:
    """Realized yes/no of contracts the dataset leaves unresolved (7c v3), keyed by contract id.

    ``name`` is a sealed results file, read only through :func:`read_eval_only`: a JSON object
    ``{venue ticker: {"result": "yes" | "no", ...}}``. ``contracts_file`` (the scenario's contract
    mapping) gives each contract's ticker; tickers it does not map are skipped. Added after the
    run, before any result was computed (docs/decisions.md "7c v3 evaluation").
    """
    try:
        raw = read_eval_only(name, root=root)
    except EvalOnlyError as exc:
        raise RecordedEvalError(str(exc)) from exc
    if not isinstance(raw, dict):
        raise RecordedEvalError(f"{name}: expected an object keyed by ticker")
    ids = {c.ticker: c.contract_id for c in load_contracts(contracts_file).contracts}
    out: dict[str, bool] = {}
    for ticker, entry in raw.items():
        cid = ids.get(ticker)
        if cid is None:
            continue
        result = entry.get("result") if isinstance(entry, dict) else None
        if result not in ("yes", "no"):
            raise RecordedEvalError(f"{name}: {ticker} has result {result!r}, not yes/no")
        out[cid] = result == "yes"
    return out


def realized_drivers(
    markets: Sequence[DriverMarket], clear: ClearTime, outcomes: dict[str, bool] | None
) -> dict[str, bool]:
    """The drivers fixed to their realized outcome: the clear time's (resolved in the dataset),
    plus, when sealed results are given (7c v3), every other driver from them; a driver missing
    from them is then an error. Without sealed results the other drivers keep their market odds,
    as before."""
    fixed = dict(clear.realized)
    if outcomes is None:
        return fixed
    for m in sorted(markets, key=lambda m: m.contract_id):
        if m.contract_id in fixed:
            continue
        if m.contract_id not in outcomes:
            raise RecordedEvalError(
                f"driver {m.contract_id} is not resolved in the dataset and has no sealed result"
            )
        fixed[m.contract_id] = outcomes[m.contract_id]
    return fixed


# ------------------------------------------------------------------ realized abnormal returns


@dataclass(frozen=True)
class Realized:
    car: float
    se: float
    p_value: float
    event_start: datetime
    event_end: datetime
    n_estimation: int


def realized_abnormal(
    data: DataSource,
    ticker: str,
    at: datetime,
    *,
    factor_ids: list[str],
    estimation_bars: int,
    bars: int,
    as_of: datetime,
) -> Realized | None:
    """The target's abnormal return over the first ``bars`` bars stamped after ``at``."""
    start = at - HISTORY
    rets = data.prices.get_returns(ticker, start, as_of=as_of, freq="bar")
    if rets.empty:
        return None
    r = pd.Series(rets["ret"].to_numpy(dtype=float), index=pd.DatetimeIndex(rets["ts"]))
    raw = data.prices.get_factor_returns(factor_ids, start, as_of=as_of)
    wide = raw.pivot_table(index="ts", columns="factor_id", values="value_return", aggfunc="last")
    wide.index = pd.DatetimeIndex(wide.index)
    missing = sorted(set(factor_ids) - set(wide.columns))
    if missing:
        raise RecordedEvalError(f"no factor returns for {missing}")
    # strictly after the clear time: a bar stamped at T closed before anyone could react
    after = pd.Timestamp(at) + pd.Timedelta(microseconds=1)
    try:
        es = event_study(
            r, wide[factor_ids], after, estimation_bars=estimation_bars, event_bars=bars
        )
    except InsufficientData:
        return None
    return Realized(
        car=es.car,
        se=es.se,
        p_value=es.p_value,
        event_start=es.event_start.to_pydatetime(),
        event_end=es.event_end.to_pydatetime(),
        n_estimation=es.n_estimation,
    )


# ------------------------------------------------------------------ one run


@dataclass
class TargetRow:
    ticker: str
    target_id: str
    role: str
    primary: bool
    status: str  # the realized-outcome forecast's status
    method: str | None
    mean: float | None
    intervals: dict[str, tuple[float, float]]  # "0.8" -> (low, high)
    held: dict[str, str]  # estimates held back from the realized cells, id -> state
    stored_forecast: str | None  # "fct_...@vN" current at the clear time
    stored_status: str | None
    final_status: str | None  # the stored forecast's status at the run's end
    realized: dict[str, Realized | None]  # "1" / "5" trading days
    # 7c v2.1: a market-prior number that research and markets detected no effect behind
    no_detectable_label: bool = False

    def inside(self, days: str, level: float) -> bool | None:
        iv = self.intervals.get(f"{level}")
        r = self.realized.get(days)
        if iv is None or r is None:
            return None
        return iv[0] <= r.car <= iv[1]

    def error(self, days: str) -> float | None:
        r = self.realized.get(days)
        if self.mean is None or r is None:
            return None
        return r.car - self.mean


def _intervals(f: Forecast) -> dict[str, tuple[float, float]]:
    out = {}
    for level in LEVELS:
        for iv in f.intervals:
            if abs(iv.level - level) < 1e-9:
                out[f"{level}"] = (iv.low, iv.high)
        main = f.ci_level is not None and abs(f.ci_level - level) < 1e-9
        if f"{level}" not in out and main and f.ci_low is not None and f.ci_high is not None:
            out[f"{level}"] = (f.ci_low, f.ci_high)
    return out


@dataclass
class RunEval:
    run_dir: str
    store_run_id: str
    orchestrator: str | None
    git_commit: str | None
    window: tuple[str, str]
    rows: list[TargetRow]
    stability: dict[str, Any]
    escalations: dict[str, Any]
    llm: dict[str, int]
    extra: dict[str, Any] = field(default_factory=dict)
    state_at: str | None = None  # set when the run is read before the clear time (7c v2.1)


def _open(
    run_dir: Path, *, allow_unfinished: bool = False
) -> tuple[dict[str, Any], ScenarioConfig, FileStoreAdapter]:
    path = run_dir / "run_manifest.json"
    if not path.is_file():
        raise RecordedEvalError(f"{run_dir}: no run_manifest.json")
    manifest: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    if not manifest.get("finished") and not allow_unfinished:
        raise RecordedEvalError(f"{run_dir}: the run did not finish")
    cfg = load_scenario(Path(manifest["scenario_path"]), created_at=parse_time(manifest["start"]))
    data = FileStoreAdapter(Path(manifest.get("dataset_path") or cfg.dataset))
    return manifest, cfg, data


def _numbers_changed(old: dict[str, Any] | None, new: dict[str, Any]) -> bool:
    """Whether a version changed the status or a number (not only the version and bookkeeping)."""
    if old is None:
        return True
    keys = (set(old) | set(new)) - {"version"}
    return any(old.get(k) != new.get(k) for k in keys)


def stability(store: RunStore, run_id: str, clear: datetime, n_targets: int) -> dict[str, Any]:
    """Forecast versions after the first, by the kind of event that caused them."""
    by_kind: dict[str, Counter[str]] = defaultdict(Counter)
    per_target: Counter[str] = Counter()
    for rec in store.logs.changelog(run_id=run_id):
        kind = str(rec.trigger.get("kind", "unknown"))
        when = "before_clear" if rec.created_at <= clear else "after_clear"
        for ch in rec.changes:
            if ch.kind == "initial":
                continue
            by_kind[kind][ch.kind] += 1
            if _numbers_changed(ch.old, ch.new):
                by_kind[kind]["numbers"] += 1
            by_kind[kind][when] += 1
            if rec.created_at <= clear:
                per_target[ch.target_id] += 1
    counts = [per_target.get(t, 0) for t in sorted(per_target)] + [0] * (
        n_targets - len(per_target)
    )
    total_before = sum(per_target.values())
    return {
        "by_trigger": {
            k: {
                "changes": v["material"] + v["minor"],
                "material": v["material"],
                "minor": v["minor"],
                "status_or_numbers": v["numbers"],
                "before_clear": v["before_clear"],
                "after_clear": v["after_clear"],
            }
            for k, v in sorted(by_kind.items())
        },
        "changes_before_clear": total_before,
        "per_target_before_clear": {
            "mean": total_before / n_targets if n_targets else None,
            "median": statistics.median(counts) if counts else None,
            "max": max(counts, default=0),
            "targets_never_changed": sum(1 for c in counts if c == 0),
        },
    }


def escalation_analysis(
    store: RunStore, run_id: str, clear: datetime, pattern: re.Pattern[str] = SHORT_CLAIM_ID
) -> dict[str, Any]:
    """Escalations whose reason matches ``pattern``, and the estimates and targets they touch."""
    view = store.objects.as_of(clear)
    all_esc = store.logs.escalations(run_id=run_id)
    hits = [e for e in all_esc if pattern.search(e.reason)]
    estimates: dict[str, dict[str, Any]] = {}
    for e in hits:
        for link in e.links:
            if not link.startswith("est_"):
                continue
            eid = link.split("@", 1)[0]
            row = estimates.setdefault(
                eid, {"escalations": 0, "before_clear": False, "target_id": None, "outcome": None}
            )
            row["escalations"] += 1
            row["before_clear"] |= e.created_at <= clear
            est = view.get(eid) or store.objects.as_of(e.created_at).get(eid)
            if isinstance(est, ImpactEstimate):
                row["target_id"], row["outcome"] = est.target_id, est.outcome_id
    return {
        "escalations_total": len(all_esc),
        "matching": len(hits),
        "matching_before_clear": sum(1 for e in hits if e.created_at <= clear),
        "reasons_other": dict(
            Counter(
                re.sub(r"\d+", "N", e.reason)[:120] for e in all_esc if not pattern.search(e.reason)
            )
        ),
        "estimates": estimates,
    }


def evaluate_run(
    run_dir: Path,
    roles: dict[str, TargetRole],
    *,
    clear: ClearTime | None = None,
    state_at: datetime | None = None,
    outcomes: dict[str, bool] | None = None,
) -> tuple[RunEval, ClearTime]:
    # an unfinished run is read only at an accepted state it reached (checked below)
    manifest, cfg, data = _open(run_dir, allow_unfinished=state_at is not None)
    sc = cfg.scenario
    end = parse_time(manifest["end"])
    run_id = manifest["run_id"]
    as_of = data.manifest.coverage_end
    realized_cache: dict[tuple[str, int], Realized | None] = {}
    with RunStore.open(run_dir / "store.sqlite", scenario_id=sc.id, readonly=True) as store:
        markets = store.objects.as_of(end).query(DriverMarket)
        if clear is None:  # from the drivers the dataset resolves (sealed ones are not)
            clear = clear_time(
                data,
                {
                    m.contract_id: m.venue
                    for m in markets
                    if outcomes is None or m.contract_id not in outcomes
                },
            )
        read_at = clear.at
        if state_at is not None:
            read_at = ensure_utc(state_at)
            if not parse_time(manifest["start"]) <= read_at < clear.at:
                raise RecordedEvalError(
                    f"{run_dir}: state_at {read_at} is not between the run's start and the clear "
                    "time"
                )
        elif end < clear.at:
            raise RecordedEvalError(f"{run_dir}: the run ends {end}, before the clear time")
        if not manifest.get("finished"):
            reached = max(
                (f.created_at for f in store.objects.as_of(end).query(Forecast)), default=None
            )
            if reached is None or read_at > reached:
                raise RecordedEvalError(
                    f"{run_dir}: the run did not finish and its last forecast is at {reached}, "
                    f"before state_at {read_at}"
                )
        view = store.objects.as_of(read_at)
        end_view = store.objects.as_of(end)
        targets = sorted(view.query(ImpactTarget), key=lambda t: t.id)
        if not targets:
            raise RecordedEvalError(f"{run_dir}: no targets stored at {read_at}")
        fc = Forecaster(
            store,
            data,
            scenario_id=sc.id,
            rules=sc.trigger_rules,
            analysis=cfg.analysis,
            verify=cfg.verify,
        )
        driver_markets = view.query(DriverMarket)
        fixed = realized_drivers(driver_markets, clear, outcomes)
        scoped = sorted({t for m in driver_markets if m.target_scope for t in m.target_scope})
        agg = fc.compute([t.id for t in targets], read_at, fixed=fixed)
        by_target = {f.target_id: f for f in agg.forecasts}
        realized_outcomes = {outcome_id(c, v) for c, v in fixed.items()}
        rows = []
        for t in targets:
            ticker = t.ticker or t.target_id
            if ticker not in roles:
                raise RecordedEvalError(f"target {ticker} is not in the targets file")
            f = by_target[t.id]
            held: dict[str, str] = {}
            for (oid, tid), cell in agg.cells.items():
                if tid == t.id and oid in realized_outcomes:
                    held.update(cell.held)
            stored = view.query(Forecast, target_id=t.id)
            final = end_view.query(Forecast, target_id=t.id)
            real: dict[str, Realized | None] = {}
            for bars in (PRIMARY_BARS, SECONDARY_BARS):
                key = (ticker, bars)
                if key not in realized_cache:
                    realized_cache[key] = realized_abnormal(
                        data,
                        ticker,
                        clear.at,
                        factor_ids=list(cfg.analysis.factor_ids),
                        estimation_bars=cfg.analysis.event_estimation_bars,
                        bars=bars,
                        as_of=as_of,
                    )
                real[str(bars)] = realized_cache[key]
            rows.append(
                TargetRow(
                    ticker=ticker,
                    target_id=t.id,
                    role=roles[ticker].role,
                    primary=roles[ticker].primary,
                    status=f.status,
                    method=f.method,
                    mean=f.mean,
                    intervals=_intervals(f),
                    held=held,
                    stored_forecast=f"{stored[0].id}@v{stored[0].version}" if stored else None,
                    stored_status=stored[0].status if stored else None,
                    final_status=final[0].status if final else None,
                    realized=real,
                    no_detectable_label=f.no_detectable_label,
                )
            )
        calls = store.logs.llm_calls(run_id=run_id)
        ev = RunEval(
            run_dir=str(run_dir),
            store_run_id=run_id,
            orchestrator=manifest.get("orchestrator"),
            git_commit=manifest.get("git_commit"),
            window=(manifest["start"], manifest["end"]),
            rows=rows,
            stability=stability(store, run_id, clear.at, len(targets)),
            escalations=escalation_analysis(store, run_id, clear.at),
            llm={
                "calls": len(calls),
                "tokens": sum((c.tokens_in or 0) + (c.tokens_out or 0) for c in calls),
            },
            state_at=None if state_at is None else read_at.isoformat(),
            extra={
                "realized_drivers": fixed,
                "read_at": read_at.isoformat(),
                "scoped_targets": scoped,
            },
        )
    return ev, clear


# ------------------------------------------------------------------ summaries


def summarize(rows: list[TargetRow], days: str = "1") -> dict[str, Any]:
    numbered = [r for r in rows if r.mean is not None]
    with_real = [r for r in numbered if r.realized.get(days) is not None]
    out: dict[str, Any] = {
        "targets": len(rows),
        "with_number": len(numbered),
        "status": dict(Counter(r.status for r in rows)),
        "no_detectable_label": sum(1 for r in rows if r.no_detectable_label),
        "no_realized_return": sum(1 for r in rows if r.realized.get(days) is None),
        "scored": len(with_real),
    }
    for level in LEVELS:
        hits = [r.inside(days, level) for r in with_real]
        n = sum(1 for h in hits if h is not None)
        k = sum(1 for h in hits if h)
        out[f"coverage_{int(level * 100)}"] = {"n": n, "hits": k, "share": k / n if n else None}
    pairs = [(r.mean, x.car) for r in with_real if r.mean is not None and (x := r.realized[days])]
    errs = [car - mean for mean, car in pairs]
    out["mean_error"] = statistics.fmean(errs) if errs else None
    out["mean_abs_error"] = statistics.fmean(abs(e) for e in errs) if errs else None
    out["mean_abs_error_zero_forecast"] = (
        statistics.fmean(abs(car) for _, car in pairs) if pairs else None
    )
    signs = [(mean > 0) == (car > 0) for mean, car in pairs if mean != 0.0]
    out["same_sign"] = {"n": len(signs), "hits": sum(signs)}
    return out


def realized_moves(rows: list[TargetRow], alpha: float = 0.05) -> dict[str, Any]:
    """How the realized abnormal returns look on their own (added after the freeze, labelled).

    With every forecast null, the one question left is whether the targets were quiet: the share
    whose 1-day abnormal return is significant at ``alpha`` (event-study t-test, about
    ``alpha`` expected under no effect), Holm-adjusted within each set.
    """
    out: dict[str, Any] = {}
    sets = {
        "primary": [r for r in rows if r.primary],
        "all": rows,
        "controls": [r for r in rows if r.role == "negative_control"],
    }
    for name, rs in sets.items():
        for days in ("1", "5"):
            got = {r.ticker: x for r in rs if (x := r.realized.get(days)) is not None}
            adj = holm({k: v.p_value for k, v in got.items()}, alpha=alpha)
            out[f"{name}_{days}d"] = {
                "n": len(got),
                "significant": sorted(k for k, v in got.items() if v.p_value <= alpha),
                "holm_significant": sorted(k for k, h in adj.items() if h.rejected),
                "mean_abs": statistics.fmean(abs(v.car) for v in got.values()) if got else None,
                "mean": statistics.fmean(v.car for v in got.values()) if got else None,
            }
    return out


def controls(rows: list[TargetRow]) -> list[dict[str, Any]]:
    out = []
    for r in rows:
        if r.role != "negative_control":
            continue
        one = r.realized.get("1")
        out.append(
            {
                "ticker": r.ticker,
                "status": r.status,
                "stored_status_at_clear": r.stored_status,
                "final_status": r.final_status,
                # 7c v2.1: a labelled market-prior number still says "no detectable effect"
                "passed": r.status == "no_detectable_effect" or r.no_detectable_label,
                "no_detectable_label": r.no_detectable_label,
                # 7c v2.1: the control's actual number, shown next to its label in the report
                "mean": r.mean,
                "interval_80": r.intervals.get("0.8"),
                "realized_1d": None if one is None else one.car,
                "realized_1d_p": None if one is None else one.p_value,
            }
        )
    return out


def affected_targets(ev: RunEval, *, realized_only: bool = False) -> set[str]:
    out = set()
    for est in ev.escalations["estimates"].values():
        if not est["before_clear"] or est["target_id"] is None:
            continue
        if realized_only and not str(est["outcome"]).endswith("_yes"):
            continue
        out.add(est["target_id"])
    return out


def compare(
    llm: RunEval,
    base: RunEval,
    *,
    drop: set[str] = frozenset(),  # type: ignore[assignment]
    extra: dict[str, RunEval] | None = None,
) -> dict[str, Any]:
    def keep(rows: list[TargetRow], primary: bool) -> list[TargetRow]:
        return [r for r in rows if r.target_id not in drop and (r.primary or not primary)]

    evs = {"llm": llm, "rule": base, **(extra or {})}
    return {
        name: {k: summarize(keep(ev.rows, primary), days) for k, ev in evs.items()}
        for name, primary, days in (
            ("primary_1d", True, "1"),
            ("all_1d", False, "1"),
            ("primary_5d", True, "5"),
            ("all_5d", False, "5"),
        )
    }


def synthetic_row(run_dir: Path) -> dict[str, Any]:
    """The same metrics from a synthetic full-tier run (its score.json and store)."""
    score = json.loads((run_dir / "score.json").read_text(encoding="utf-8"))
    manifest = json.loads((run_dir / "run_manifest.json").read_text(encoding="utf-8"))
    ck = score["checks"]
    at = parse_time(score["score_time"])
    with RunStore.open(
        run_dir / "store.sqlite", scenario_id=manifest["scenario_id"], readonly=True
    ) as store:
        n = len(store.objects.as_of(at).query(ImpactTarget))
        stab = stability(store, manifest["run_id"], at, n)
    return {
        "run": run_dir.name,
        "seed": score.get("seed"),
        "window": [manifest["start"], manifest["end"]],
        "score_time": score["score_time"],
        "targets": n,
        "coverage_80": ck["coverage_combined"],
        "null_control": {
            "n": ck["null_control"]["n"],
            "false_passes": ck["null_control"]["false_passes"],
        },
        "llm": score["llm"]["total"],
        "escalations": sum(score.get("escalations", {}).values()),
        "stability": stab,
    }


def forecast_changes(
    run_dir: Path, t0: datetime, t1: datetime, *, allow_unfinished: bool = False
) -> dict[str, Any]:
    """How each target's (unconditional) forecast mean moved from ``t0`` to ``t1``, split into
    research and odds (7c v2.2 evaluation, added at the user's request; context, not a metric).

    ``F(E, P)`` is the forecast computed from the evidence stored at ``E`` (estimates, their
    review, market evidence) with the market odds, bands and copula of ``P``. The change
    ``F(t1, t1) - F(t0, t0)`` is split by the Shapley average of the two orders:
    research = ``[F(t1, t0) - F(t0, t0) + F(t1, t1) - F(t0, t1)] / 2``, odds = the rest. The two
    parts add up to the change exactly. The means are Monte Carlo; the stored forecasts' means
    are listed beside them.
    """
    manifest, cfg, data = _open(run_dir, allow_unfinished=allow_unfinished)
    sc = cfg.scenario
    t0, t1 = ensure_utc(t0), ensure_utc(t1)
    if not t0 < t1:
        raise RecordedEvalError(f"{run_dir}: change window {t0} -> {t1} is empty")
    with RunStore.open(run_dir / "store.sqlite", scenario_id=sc.id, readonly=True) as store:
        fc = Forecaster(
            store,
            data,
            scenario_id=sc.id,
            rules=sc.trigger_rules,
            analysis=cfg.analysis,
            verify=cfg.verify,
        )
        targets = sorted(store.objects.as_of(t0).query(ImpactTarget), key=lambda t: t.id)
        ids = [t.id for t in targets]

        def means(e: datetime, o: datetime) -> dict[str, Forecast]:
            return {f.target_id: f for f in fc.compute(ids, e, odds_at=o).forecasts}

        f00, f11, f10, f01 = means(t0, t0), means(t1, t1), means(t1, t0), means(t0, t1)
        markets = store.objects.as_of(t1).query(DriverMarket)
        odds = {
            "t0": fc.probabilities(markets, t0),
            "t1": fc.probabilities(markets, t1),
        }
        stored = {
            k: {f.target_id: f for f in store.objects.as_of(t).query(Forecast)}
            for k, t in (("t0", t0), ("t1", t1))
        }
    rows = []
    for t in targets:
        a, b, c, d = (x.get(t.id) for x in (f00, f11, f10, f01))
        ms = [None if x is None else x.mean for x in (a, b, c, d)]
        row: dict[str, Any] = {
            "ticker": t.ticker or t.target_id,
            "target_id": t.id,
            "status_t0": None if a is None else a.status,
            "status_t1": None if b is None else b.status,
            "mean_t0": ms[0],
            "mean_t1": ms[1],
            "stored_mean_t0": getattr(stored["t0"].get(t.id), "mean", None),
            "stored_mean_t1": getattr(stored["t1"].get(t.id), "mean", None),
            "width_80_t0": _width(a),
            "width_80_t1": _width(b),
        }
        known = [m for m in ms if m is not None]
        if len(known) == 4:
            m00, m11, m10, m01 = known
            research = ((m10 - m00) + (m11 - m01)) / 2
            row |= {"change": m11 - m00, "research": research, "odds": (m11 - m00) - research}
        else:
            row |= {"change": None, "research": None, "odds": None}
        rows.append(row)
    scored = [r for r in rows if r["change"] is not None]
    return {
        "run_dir": str(run_dir),
        "t0": t0.isoformat(),
        "t1": t1.isoformat(),
        "odds": odds,
        "rows": rows,
        "summary": {
            "targets": len(rows),
            "split": len(scored),
            "mean_abs_change": _fmean(abs(r["change"]) for r in scored),
            "mean_abs_research": _fmean(abs(r["research"]) for r in scored),
            "mean_abs_odds": _fmean(abs(r["odds"]) for r in scored),
            "research_larger": sum(1 for r in scored if abs(r["research"]) > abs(r["odds"])),
            "sign_flips": sum(
                1
                for r in scored
                if r["mean_t0"] and r["mean_t1"] and r["mean_t0"] * r["mean_t1"] < 0
            ),
        },
    }


def _cell_parts(cell: Cell | None) -> tuple[float, float] | None:
    """A cell's mean as (research, market): the research prior's mean (0 for the neutral prior)
    and the market evidence's shift from it. A null cell is (0, 0) in the math only, as in the
    aggregator; a pending or missing cell is None."""
    if cell is None:
        return None
    if cell.status == "no_detectable_effect":
        return 0.0, 0.0
    if cell.status != "estimated" or cell.mean is None:
        return None
    prior = cell.mean if cell.prior_mean is None else cell.prior_mean
    return prior, cell.mean - prior


def _add(acc: dict[str, float | None], key: str, x: float | None) -> None:
    if key in acc and acc[key] is None:
        return
    acc[key] = None if x is None else (acc.get(key) or 0.0) + x


def driver_split(
    run_dir: Path,
    t0: datetime,
    t1: datetime,
    realized: dict[str, bool],
    *,
    allow_unfinished: bool = False,
) -> dict[str, Any]:
    """Where each target's forecast comes from, by driver group (7c v3 evaluation, added at the
    user's request after the run, before any result was computed; context, not a metric).

    A target's forecast is the sum of one term per driver that applies to it (its scope). The
    groups are the unscoped drivers (every target) and the scoped ones. Each term is read from
    the cells :meth:`Forecaster.compute` builds, exactly (no Monte Carlo):

    - **realized row at ``t1``:** each term is the cell of the driver's realized side, split
      into the research prior's mean and the market evidence's shift from it;
    - **unconditional at ``t1``:** ``p * yes + (1 - p) * no`` with the market odds at ``t1``;
    - **change ``t0`` → ``t1``** of the unconditional term: research (the cells' change, at the
      average odds) and odds (the odds' change, at the average yes - no gap). Per term this is
      the Shapley split of :func:`forecast_changes`, exact for a product, so the parts add up to
      the change; the odds part is kept per group.

    The Monte Carlo means of the forecasts differ from these sums by simulation noise and the
    band clipping of the odds only.
    """
    manifest, cfg, data = _open(run_dir, allow_unfinished=allow_unfinished)
    sc = cfg.scenario
    t0, t1 = ensure_utc(t0), ensure_utc(t1)
    if not t0 < t1:
        raise RecordedEvalError(f"{run_dir}: split window {t0} -> {t1} is empty")
    with RunStore.open(run_dir / "store.sqlite", scenario_id=sc.id, readonly=True) as store:
        fc = Forecaster(
            store,
            data,
            scenario_id=sc.id,
            rules=sc.trigger_rules,
            analysis=cfg.analysis,
            verify=cfg.verify,
        )
        targets = sorted(store.objects.as_of(t1).query(ImpactTarget), key=lambda t: t.id)
        ids = [t.id for t in targets]
        markets = sorted(store.objects.as_of(t1).query(DriverMarket), key=lambda m: m.contract_id)
        c0, c1 = fc.compute(ids, t0).cells, fc.compute(ids, t1).cells
        mc1 = {f.target_id: f.mean for f in fc.compute(ids, t1).forecasts}
        p0, p1 = fc.probabilities(markets, t0), fc.probabilities(markets, t1)
    groups = {
        "unscoped": [m.contract_id for m in markets if m.target_scope is None],
        "scoped": [m.contract_id for m in markets if m.target_scope is not None],
    }
    rows: list[dict[str, Any]] = []
    for t in targets:
        acc: dict[str, float | None] = {}
        applied: dict[str, list[str]] = {"unscoped": [], "scoped": []}
        for m in markets:
            if m.target_scope is not None and t.id not in m.target_scope:
                continue
            g = "unscoped" if m.target_scope is None else "scoped"
            applied[g].append(m.contract_id)
            cid = m.contract_id
            parts = {
                k: _cell_parts(cells.get((outcome_id(cid, yes), t.id)))
                for k, cells, yes in (
                    ("y0", c0, True),
                    ("n0", c0, False),
                    ("y1", c1, True),
                    ("n1", c1, False),
                )
            }
            side = parts["y1" if realized[cid] else "n1"] if cid in realized else None
            _add(acc, f"realized_{g}_research", None if side is None else side[0])
            _add(acc, f"realized_{g}_market", None if side is None else side[1])
            mean = {k: None if v is None else v[0] + v[1] for k, v in parts.items()}
            q0, q1 = p0.get(cid), p1.get(cid)
            y1, n1 = mean["y1"], mean["n1"]
            known1 = q1 is not None and y1 is not None and n1 is not None
            _add(acc, f"term_{g}", q1 * y1 + (1 - q1) * n1 if known1 else None)  # type: ignore[operator]
            y0, n0 = mean["y0"], mean["n0"]
            if known1 and q0 is not None and y0 is not None and n0 is not None:
                assert q1 is not None and y1 is not None and n1 is not None
                pbar = (q0 + q1) / 2
                _add(acc, "change_research", pbar * (y1 - y0) + (1 - pbar) * (n1 - n0))
                _add(acc, f"change_odds_{g}", (q1 - q0) * ((y0 - n0) + (y1 - n1)) / 2)
            else:
                _add(acc, "change_research", None)
                _add(acc, f"change_odds_{g}", None)
        for g in ("unscoped", "scoped"):  # a group with no term adds nothing
            for k in (f"realized_{g}_research", f"realized_{g}_market", f"term_{g}"):
                acc.setdefault(k, 0.0)
            acc.setdefault(f"change_odds_{g}", 0.0)
        acc.setdefault("change_research", 0.0)
        real = [acc[k] for k in acc if k.startswith("realized_")]
        terms = [acc["term_unscoped"], acc["term_scoped"]]
        chg = [acc["change_research"], acc["change_odds_unscoped"], acc["change_odds_scoped"]]
        rows.append(
            {
                "ticker": t.ticker or t.target_id,
                "target_id": t.id,
                "drivers": applied,
                **acc,
                "realized_total": None if None in real else sum(real),
                "term_total": None if None in terms else sum(terms),
                "mc_mean_t1": mc1.get(t.id),
                "change": None if None in chg else sum(chg),
            }
        )

    def mean_abs(key: str, rs: list[dict[str, Any]]) -> float | None:
        return _fmean(abs(r[key]) for r in rs if r[key] is not None)

    keys = [
        "realized_unscoped_research",
        "realized_unscoped_market",
        "realized_scoped_research",
        "realized_scoped_market",
        "realized_total",
        "term_unscoped",
        "term_scoped",
        "change_research",
        "change_odds_unscoped",
        "change_odds_scoped",
        "change",
    ]
    with_scoped = [r for r in rows if r["drivers"]["scoped"]]
    return {
        "run_dir": str(run_dir),
        "t0": t0.isoformat(),
        "t1": t1.isoformat(),
        "groups": groups,
        "realized": {c: realized[c] for c in sorted(realized)},
        "odds": {"t0": p0, "t1": p1},
        "rows": rows,
        "summary": {
            "all": {"n": len(rows), **{k: mean_abs(k, rows) for k in keys}},
            "with_scoped": {"n": len(with_scoped), **{k: mean_abs(k, with_scoped) for k in keys}},
        },
    }


def _width(f: Forecast | None) -> float | None:
    if f is None:
        return None
    iv = _intervals(f).get("0.8")
    return None if iv is None else iv[1] - iv[0]


def _fmean(xs: Any) -> float | None:
    xs = list(xs)
    return statistics.fmean(xs) if xs else None


def evaluate(
    llm_run: Path,
    baseline_run: Path,
    targets_file: Path,
    *,
    synthetic_runs: list[Path] = (),  # type: ignore[assignment]
    llm_state_at: datetime | None = None,
    labels: dict[str, str] | None = None,
    extra_runs: Sequence[tuple[str, Path, datetime | None]] = (),
    changes_from: datetime | None = None,
    outcomes: dict[str, bool] | None = None,
    split_from: datetime | None = None,
) -> dict[str, Any]:
    """``outcomes``: realized outcomes of drivers the dataset leaves unresolved
    (:func:`sealed_outcomes`). ``split_from``: add :func:`driver_split` for the first run, from
    that time to the time it is read at. ``llm_state_at``: read the first run at that time
    (module docstring). ``labels``: names
    for the two runs (keys of :data:`DEFAULT_LABELS`) when the second is not the rule baseline.
    ``extra_runs``: (key, run folder, state_at or None) for more columns, read under the same
    clear time and rules; ``labels`` names them as ``key``, ``key_col`` and ``key_short``.
    ``changes_from``: add :func:`forecast_changes` for the first run, from that time to the
    time it is read at."""
    roles = load_target_roles(targets_file)
    if llm_state_at is None:
        llm, clear = evaluate_run(llm_run, roles, outcomes=outcomes)
        base, _ = evaluate_run(baseline_run, roles, clear=clear, outcomes=outcomes)
    else:  # the clear time comes from the second run, which reached it
        base, clear = evaluate_run(baseline_run, roles, outcomes=outcomes)
        llm, _ = evaluate_run(llm_run, roles, clear=clear, state_at=llm_state_at, outcomes=outcomes)
    extra: dict[str, RunEval] = {}
    for key, path, at in extra_runs:
        if key in ("llm", "rule") or key in extra:
            raise RecordedEvalError(f"extra run key {key!r} is taken")
        extra[key], _ = evaluate_run(path, roles, clear=clear, state_at=at, outcomes=outcomes)
    affected = affected_targets(base)
    affected_realized = affected_targets(base, realized_only=True)
    evs = {"llm": llm, **extra, "rule": base}
    changes = None
    if changes_from is not None:
        t1 = clear.at if llm_state_at is None else ensure_utc(llm_state_at)
        changes = forecast_changes(
            llm_run, changes_from, t1, allow_unfinished=llm_state_at is not None
        )
    split = None
    if split_from is not None:
        split = driver_split(
            llm_run,
            split_from,
            clear.at if llm_state_at is None else ensure_utc(llm_state_at),
            llm.extra["realized_drivers"],
            allow_unfinished=llm_state_at is not None,
        )
    scoped = set(llm.extra["scoped_targets"])
    out = {
        "labels": {**DEFAULT_LABELS, **(labels or {})},
        "order": list(evs),
        "clear": asdict(clear),
        "runs": {k: _run_dict(ev) for k, ev in evs.items()},
        "comparison": compare(llm, base, extra=extra),
        "controls": {k: controls(ev.rows) for k, ev in evs.items()},
        "changes": changes,
        "driver_split": split,
        "comparison_scoped": (
            compare(llm, base, extra=extra, drop={r.target_id for r in llm.rows} - scoped)
            if scoped
            else None
        ),
        "realized_moves": realized_moves(llm.rows),
        "short_claim_ids": {
            "baseline_escalations": base.escalations["matching"],
            "baseline_escalations_before_clear": base.escalations["matching_before_clear"],
            "llm_escalations": llm.escalations["matching"],
            "baseline_estimates": len(base.escalations["estimates"]),
            "baseline_estimates_before_clear": sum(
                1 for e in base.escalations["estimates"].values() if e["before_clear"]
            ),
            "baseline_estimates_realized_cells": sum(
                1
                for e in base.escalations["estimates"].values()
                if e["before_clear"] and str(e["outcome"]).endswith("_yes")
            ),
            "targets_affected": sorted(affected),
            "targets_affected_realized_cells": sorted(affected_realized),
            "held_in_realized_cells_at_clear": {r.ticker: r.held for r in base.rows if r.held},
            "comparison_set_aside": compare(llm, base, drop=affected),
        },
        "synthetic": [synthetic_row(p) for p in synthetic_runs],
    }
    result: dict[str, Any] = to_jsonable(out)
    return result


def _run_dict(ev: RunEval) -> dict[str, Any]:
    d = asdict(ev)
    return d


# ------------------------------------------------------------------ markdown

DEFAULT_LABELS = {
    "title": "Recorded 2026 midterm replay: evaluation (`real-replay-v1`)",
    "llm": "LLM run (stages A+B)",  # the run line under "What was scored"
    "rule": "Rule baseline",
    "llm_col": "LLM orchestrator",  # summary table columns
    "rule_col": "Rule baseline",
    "llm_short": "LLM",  # table headers and row names
    "rule_short": "Rule",
}


def _pct(c: dict[str, Any]) -> str:
    return "–" if not c["n"] else f"{100 * c['share']:.0f}% ({c['hits']}/{c['n']})"


def _control_status(c: dict[str, Any]) -> str:
    return str(c["status"]) + (
        ' (label "no detectable effect")' if c.get("no_detectable_label") else ""
    )


def _control_iv(c: dict[str, Any]) -> str:
    iv = c.get("interval_80")
    return "none" if not iv else f"{_num(iv[0])} to {_num(iv[1])}"


def _num(x: float | None, fmt: str = "+.4f") -> str:
    return "–" if x is None else format(x, fmt)


def _summary_table(
    cmp: dict[str, Any],
    key: str,
    labels: dict[str, str] = DEFAULT_LABELS,
    order: Sequence[str] = ("llm", "rule"),
) -> list[str]:
    cols = [cmp[key][k] for k in order]

    def row(label: str, f: Any) -> str:
        return f"| {label} | " + " | ".join(str(f(c)) for c in cols) + " |"

    return [
        "| | " + " | ".join(labels[f"{k}_col"] for k in order) + " |",
        "|---" * (len(order) + 1) + "|",
        row("Targets", lambda s: s["targets"]),
        row(
            "Forecast status",
            lambda s: ", ".join(f"{k} {v}" for k, v in sorted(s["status"].items())),
        ),
        row('Labelled "no detectable effect"', lambda s: s.get("no_detectable_label", 0)),
        row("Scored (number and realized return)", lambda s: s["scored"]),
        row("Coverage, 80% interval", lambda s: _pct(s["coverage_80"])),
        row("Coverage, 95% interval", lambda s: _pct(s["coverage_95"])),
        row("Mean error (realized − mean)", lambda s: _num(s["mean_error"])),
        row("Mean absolute error *", lambda s: _num(s["mean_abs_error"], ".4f")),
        row(
            "Same: zero-effect forecast *", lambda s: _num(s["mean_abs_error_zero_forecast"], ".4f")
        ),
        row("Sign right *", lambda s: f"{s['same_sign']['hits']}/{s['same_sign']['n']}"),
    ]


SAMPLE_SIZE = """\
- **One election is one draw.** Every target's realized return comes from the same day, the same
  outcome and the same market, so the targets are not independent trials: one market-wide or
  sector-wide surprise moves many of them together. A coverage share over 23 targets is closer to
  one observation than to 23.
- **What this can show:** whether the pipeline produced sane, sourced conditional forecasts on real
  data without look-ahead; whether the realized row of the matrix was grossly off (wrong sign
  across the board, intervals that miss almost everything); whether the negative controls stayed
  null; how the two orchestrators differ in cost, stability and verifier load.
- **What it cannot show:** that the method is calibrated, that the LLM orchestrator is better or
  worse than the rules in general, or that any single target's estimated effect is right. A good
  or bad result here is consistent with luck.
- The 5-day comparison holds the 1-day forecast against a 5-day return: a check on persistence,
  not on calibration.
"""


def render_markdown(r: dict[str, Any], notes: str | None = None) -> str:
    clear = r["clear"]
    runs, cmp = r["runs"], r["comparison"]
    realized = ", ".join(f"{k} {'yes' if v else 'no'}" for k, v in clear["realized"].items())
    resolved = ", ".join(f"{k} {v}" for k, v in clear["resolved_at"].items())
    how = (
        "the first time both contracts traded at 0.95 or more"
        if clear["how"] == "trades"
        else "no such trade: the latest resolved_at"
    )
    sci = r["short_claim_ids"]
    lb = {**DEFAULT_LABELS, **r.get("labels", {})}
    order = list(r.get("order", ["llm", "rule"]))
    short = {k: lb[f"{k}_short"] for k in order}
    runs = {k: runs[k] for k in order}
    lines = [
        f"# {lb['title']}",
        "",
        'Rules fixed before any result: `docs/decisions.md` "7c freeze" (and "7c evaluation '
        'reading" for how they are applied). Lines marked * were added after the freeze, before '
        "any result was computed, and are context, not pre-registered metrics.",
        "",
        "## What was scored",
        "",
        f"- **Realized outcome:** {realized} (resolved at {resolved}).",
        f"- **Clear time:** {clear['at']} ({how}).",
        "- **Forecast read:** each run's evidence as stored at the clear time, conditioned on the "
        "realized outcome (the realized row of the conditional matrix).",
        "- **Realized abnormal return:** daily return net of the frozen factor model, fitted on "
        "the 40 bars before the first close after the clear time; over 1 trading day (primary) "
        "and 5 (secondary).",
    ]
    sealed = {
        k: v
        for run in runs.values()
        for k, v in run.get("extra", {}).get("realized_drivers", {}).items()
        if k not in clear["realized"]
    }
    if sealed:
        lines.append(
            "- **Realized outcome of the drivers the dataset leaves unresolved** * (sealed "
            "results, read only by the evaluation): "
            + ", ".join(f"{k} {'yes' if v else 'no'}" for k, v in sorted(sealed.items()))
            + ". The clear time is still computed from the drivers resolved in the dataset, as "
            "frozen, so every run is scored against the same realized returns."
        )
    for name, run in runs.items():
        lines.append(
            f"- **{lb[name]}:** "
            f"`{run['run_dir']}` (orchestrator {run['orchestrator']}, commit "
            f"`{(run['git_commit'] or '')[:7]}`, {run['window'][0]} → {run['window'][1]}); "
            f"{run['llm']['calls']:,} LLM calls, {run['llm']['tokens']:,} tokens."
        )
    for name, run in runs.items():
        if run.get("state_at"):
            lines.append(
                f"- **{lb[name]} is read at {run['state_at']}, not at the clear time:** it stopped "
                "before the clear time, and that state was accepted as its result "
                "(docs/decisions.md). Its forecasts are still conditioned on the realized outcome "
                "and scored against the same realized returns."
            )
    lines += [
        "",
        "## Primary result: 23 original thematic stocks, 1 trading day",
        "",
        *_summary_table(cmp, "primary_1d", lb, order),
        "",
        "## Secondary result: all 47 targets, 1 trading day (labelled secondary)",
        "",
        *_summary_table(cmp, "all_1d", lb, order),
        "",
    ]
    if r.get("comparison_scoped"):
        n = r["comparison_scoped"]["all_1d"][order[0]]["targets"]
        lines += [
            f"## Targets with scoped-driver terms ({n}), 1 trading day *",
            "",
            "The same metrics on the targets that some scoped driver applies to in "
            f"{lb['llm']}, for every run.",
            "",
            *_summary_table(r["comparison_scoped"], "all_1d", lb, order),
            "",
        ]
    lines += [
        "## Secondary check: 5 trading days against the same 1-day forecast",
        "",
        "Primary set:",
        "",
        *_summary_table(cmp, "primary_5d", lb, order),
        "",
        "All 47:",
        "",
        *_summary_table(cmp, "all_5d", lb, order),
        "",
        '## Negative controls (should be "no detectable effect")',
        "",
        "A control passes with status `no_detectable_effect` or, from 7c v2.1, a market-prior "
        'number labelled "no detectable effect"; its actual number is listed either way.',
        "",
        "| Control | "
        + " | ".join(
            f"{short[k]}: realized-outcome forecast | {short[k]}: mean | {short[k]}: 80% | "
            f"{short[k]}: passed"
            for k in order
        )
        + " | Realized 1-day AR | p * |",
        "|---" * (4 * len(order) + 3) + "|",
    ]
    for group in zip(*(r["controls"][k] for k in order), strict=True):
        a = group[0]
        cells = " | ".join(
            f"{_control_status(c)} (end of run: {c['final_status']}) | {_num(c.get('mean'))} | "
            f"{_control_iv(c)} | {'yes' if c['passed'] else 'no'}"
            for c in group
        )
        lines.append(
            f"| {a['ticker']} | {cells} | {_num(a['realized_1d'])} | "
            f"{_num(a['realized_1d_p'], '.3f')} |"
        )
    lines += [
        "",
        "## The realized moves on their own *",
        "",
        "Whether the targets were quiet, apart from any forecast. "
        "Under no effect about 5% of targets would show a significant 1-day abnormal return by "
        "chance (event-study t-test; Holm within each set).",
        "",
        "| Set | Window | Targets | Significant at 5% | Holm-significant | Mean AR | Mean abs AR |",
        "|---|---|---|---|---|---|---|",
    ]
    for key, m in r["realized_moves"].items():
        name, days = key.rsplit("_", 1)
        lines.append(
            f"| {name} | {days} | {m['n']} | {len(m['significant'])} "
            f"({', '.join(m['significant']) or 'none'}) | {len(m['holm_significant'])} "
            f"({', '.join(m['holm_significant']) or 'none'}) | {_num(m['mean'])} | "
            f"{_num(m['mean_abs'], '.4f')} |"
        )
    lines += [
        "",
        "## Stability: forecast changes after the first version, by trigger",
        "",
        'A change is a new forecast version. "Status or numbers" counts those whose status, '
        "method or interval changed; the rest only re-recorded the same forecast.",
        "",
        "| Run | Trigger | Changes | Material | Minor | Status or numbers | Before clear "
        "| After clear |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for name, run in runs.items():
        for kind, v in run["stability"]["by_trigger"].items():
            lines.append(
                f"| {short[name]} | {kind} | {v['changes']} | {v['material']} | {v['minor']} | "
                f"{v['status_or_numbers']} | {v['before_clear']} | {v['after_clear']} |"
            )
    lines += ["", "Per target, before the clear time:", ""]
    for name, run in runs.items():
        p = run["stability"]["per_target_before_clear"]
        lines.append(
            f"- {short[name]}: mean {_num(p['mean'], '.2f')}, median {p['median']}, "
            f"max {p['max']}, "
            f"never changed {p['targets_never_changed']}."
        )
    set_aside = sci["comparison_set_aside"]
    lines += [
        "",
        f"## Escalations with shortened claim ids ({lb['rule']}) *",
        "",
        f"- {lb['rule']} escalations citing a short claim id: {sci['baseline_escalations']} "
        f"({sci['baseline_escalations_before_clear']} before the clear time); {lb['llm']}: "
        f"{sci['llm_escalations']}.",
        f"- {lb['rule']} estimates they touch: {sci['baseline_estimates']} "
        f"({sci['baseline_estimates_before_clear']} escalated before the clear time, "
        f"{sci['baseline_estimates_realized_cells']} of those in a realized-outcome cell).",
        f"- Targets touched (any cell, before the clear time): {len(sci['targets_affected'])} "
        f"({', '.join(t.removeprefix('tgt_') for t in sci['targets_affected']) or 'none'}); in a "
        f"realized cell: {len(sci['targets_affected_realized_cells'])}.",
        f"- Estimates held back from the realized cells at the clear time ({lb['rule']}): "
        f"{sci['held_in_realized_cells_at_clear'] or 'none'}.",
        "",
        "With every touched target set aside, in both runs:",
        "",
        "Primary set, 1 day:",
        "",
        *_summary_table(set_aside, "primary_1d", lb),  # the short-id runs only
        "",
        "All 47, 1 day:",
        "",
        *_summary_table(set_aside, "all_1d", lb),
        "",
        "## Synthetic vs real",
        "",
        "The synthetic full-tier runs score against a planted truth one hour before the result; "
        "the real runs against one realized day. Same metric names, different questions.",
        "",
        "| Run | Window | Targets | Coverage 80% | Null/control false passes | LLM calls | "
        "Escalations | Changes per target |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for s in r["synthetic"]:
        c = s["coverage_80"]
        lines.append(
            f"| synthetic `{s['run']}` (seed {s['seed']}) | {s['window'][0]} → {s['window'][1]} | "
            f"{s['targets']} | {c['hits']}/{c['n']} | {s['null_control']['false_passes']}/"
            f"{s['null_control']['n']} | {s['llm']['calls']:,} | {s['escalations']} | "
            f"{_num(s['stability']['per_target_before_clear']['mean'], '.2f')} |"
        )
    for name, run in runs.items():
        c = cmp["all_1d"][name]["coverage_80"]
        ctl = r["controls"][name]
        lines.append(
            f"| real {short[name]} | {run['window'][0]} → {run['window'][1]} | "
            f"{len(run['rows'])} | "
            f"{c['hits']}/{c['n']} | {sum(1 for x in ctl if not x['passed'])}/{len(ctl)} | "
            f"{run['llm']['calls']:,} | {run['escalations']['escalations_total']} | "
            f"{_num(run['stability']['per_target_before_clear']['mean'], '.2f')} |"
        )
    lines += ["", "## Sample size", "", SAMPLE_SIZE]
    if notes:
        lines += ["## Findings", "", notes.strip(), ""]
    if r.get("changes"):
        lines += _changes_section(r["changes"], lb["llm"])
    if r.get("driver_split"):
        lines += _split_section(r["driver_split"], lb["llm"])

    def iv(x: dict[str, Any]) -> str:
        v = x["intervals"].get("0.8")
        return "–" if v is None else f"[{v[0]:+.4f}, {v[1]:+.4f}]"

    lines += [
        "## Per target (1 trading day)",
        "",
        "| Target | Set | Role | "
        + " | ".join(f"{short[k]}: status | {short[k]}: mean | {short[k]}: 80%" for k in order)
        + " | Realized AR | p * |",
        "|---" * (3 * len(order) + 5) + "|",
    ]
    for group in zip(*(runs[k]["rows"] for k in order), strict=True):
        a = group[0]
        real = a["realized"]["1"]
        cells = " | ".join(f"{x['status']} | {_num(x['mean'])} | {iv(x)}" for x in group)
        lines.append(
            f"| {a['ticker']} | {'primary' if a['primary'] else 'secondary'} | {a['role']} | "
            f"{cells} | {_num(real and real['car'])} | {_num(real and real['p_value'], '.3f')} |"
        )
    lines.append("")
    return "\n".join(lines)


def _changes_section(ch: dict[str, Any], label: str) -> list[str]:
    sm = ch["summary"]
    odds = ", ".join(
        f"{c} {_num(ch['odds']['t0'].get(c), '.3f')} → {_num(ch['odds']['t1'].get(c), '.3f')}"
        for c in sorted(ch["odds"]["t1"])
    )
    lines = [
        f"## How {label}'s forecasts changed, {ch['t0']} → {ch['t1']} *",
        "",
        "Added at the user's request (context, not a pre-registered metric). The forecast here is "
        "the unconditional one (weighted by the outcome odds), not the realized row. Research is "
        "the part from the evidence stored in between (estimates, their review, market "
        "evidence), with the odds held; odds is the part from the market odds, bands and "
        "copula, with the evidence held. Each is the average over the two orders, so they add "
        "up to the change. Means are Monte Carlo; the stored forecasts' means are beside them.",
        "",
        f"- Driver odds (yes): {odds}.",
        f"- Targets split: {sm['split']} of {sm['targets']}. Mean absolute change "
        f"{_num(sm['mean_abs_change'], '.4f')}: research {_num(sm['mean_abs_research'], '.4f')}, "
        f"odds {_num(sm['mean_abs_odds'], '.4f')} (mean absolute parts). Research is the "
        f"larger part for {sm['research_larger']} targets; {sm['sign_flips']} changed sign.",
        "",
        "| Target | Mean t0 | Mean t1 | Change | Research | Odds | Stored t0 | Stored t1 "
        "| 80% width t0 | 80% width t1 |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for x in ch["rows"]:
        lines.append(
            f"| {x['ticker']} | {_num(x['mean_t0'])} | {_num(x['mean_t1'])} | "
            f"{_num(x['change'])} | {_num(x['research'])} | {_num(x['odds'])} | "
            f"{_num(x['stored_mean_t0'])} | {_num(x['stored_mean_t1'])} | "
            f"{_num(x['width_80_t0'], '.3f')} | {_num(x['width_80_t1'], '.3f')} |"
        )
    return [*lines, ""]


def _split_section(sp: dict[str, Any], label: str) -> list[str]:
    g = sp["groups"]
    un = ", ".join(g["unscoped"]) or "none"
    sc = ", ".join(g["scoped"]) or "none"

    def summary(key: str) -> str:
        x = sp["summary"][key]
        return (
            f"| {'All targets' if key == 'all' else 'With scoped terms'} ({x['n']}) | "
            + " | ".join(
                _num(x[k], ".4f")
                for k in (
                    "realized_unscoped_research",
                    "realized_unscoped_market",
                    "realized_scoped_research",
                    "realized_scoped_market",
                    "realized_total",
                    "term_unscoped",
                    "term_scoped",
                    "change_research",
                    "change_odds_unscoped",
                    "change_odds_scoped",
                )
            )
            + " |"
        )

    head = (
        "| {first} | Realized: unscoped research | Realized: unscoped market | Realized: scoped "
        "research | Realized: scoped market | Realized row | Unconditional: unscoped | "
        "Unconditional: scoped | Change: research | Change: unscoped odds | Change: scoped odds |"
    )
    lines = [
        f"## Where {label}'s forecasts come from, by driver group *",
        "",
        "Added at the user's request after the run, before any result was computed (context, not "
        f"a metric). Unscoped drivers (every target): {un}. Scoped drivers (their scope's targets "
        f"only): {sc}. A forecast is the sum of one term per driver that applies to the target; "
        "the terms are read from the cells exactly, not by Monte Carlo.",
        "",
        "- **Realized row** (at "
        f"{sp['t1']}): each driver's realized-side cell, split into the research prior (the "
        "analysts' estimates; 0 where research gave no number) and the market evidence's shift "
        "from it. The four parts add up to the realized-row mean.",
        "- **Unconditional** (at the same time): each term weighted by its market odds.",
        f"- **Change** {sp['t0']} → {sp['t1']} of the unconditional sum: research (the cells' "
        "change at the average odds) and each group's odds (the odds' change at the average "
        "yes − no gap). They add up to the change.",
        "",
        "Mean absolute parts:",
        "",
        head.format(first="Set"),
        "|---" * 11 + "|",
        summary("all"),
        summary("with_scoped"),
        "",
        head.format(first="Target") + " Scoped drivers | Monte Carlo mean |",
        "|---" * 13 + "|",
    ]
    for x in sp["rows"]:
        lines.append(
            f"| {x['ticker']} | "
            + " | ".join(
                _num(x[k])
                for k in (
                    "realized_unscoped_research",
                    "realized_unscoped_market",
                    "realized_scoped_research",
                    "realized_scoped_market",
                    "realized_total",
                    "term_unscoped",
                    "term_scoped",
                    "change_research",
                    "change_odds_unscoped",
                    "change_odds_scoped",
                )
            )
            + f" | {', '.join(x['drivers']['scoped']) or '–'} | {_num(x['mc_mean_t1'])} |"
        )
    return [*lines, ""]


def write_eval(out_dirs: list[Path], result: dict[str, Any], notes: str | None = None) -> None:
    md = render_markdown(result, notes)
    for d in out_dirs:
        (d / "real-eval.json").write_text(json.dumps(result, indent=2, sort_keys=True), "utf-8")
        (d / "real-eval.md").write_text(md, "utf-8")
