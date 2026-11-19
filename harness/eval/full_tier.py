"""Full-system tier of the evaluation harness (phase-4.md §4e): score a finished replay run.

``make score RUN=<run_id>`` reads ``runs/<run_id>/run_manifest.json`` and ``store.sqlite``, the
dataset the run used (``dataset_path`` in the manifest, else the scenario's ``dataset``), and
that dataset's truth (through :mod:`harness.eval.truth_access`, checked against the dataset
manifest the run recorded). It writes ``runs/<run_id>/score.json`` and ``score.md``.

**Scoring time** ``T``: one hour before the result is published, as in the math tier, or the
run's end if it ends earlier (said in the score). The forecasts and cells are what the run's
``Forecaster`` computes at ``T`` from the store (:meth:`Forecaster.compute`, nothing written),
so a run whose last event was before ``T`` is re-weighted to ``T``'s probabilities.

The four checks use the same functions as the math tier, with one difference: **null control**
is judged on the forecasts (every null target's forecast is "no detectable effect"), since in
the full system research, not only the market, can give a null target a number. With 2–3 seeds
the coverage lines rest on a handful of intervals; the score says so and they are not a verdict.

Diagnostics: the low-signal target; misleading documents cited by accepted estimates (and by
any claim); LLM calls and tokens per event (the opening pass separately) and per role; the
independent analyst's cost per double estimate (``A``); gate results; reviews awaiting review;
escalations.
"""

from __future__ import annotations

import json
import statistics
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from harness.agents.setup import outcome_id
from harness.core.models import (
    Claim,
    DriverMarket,
    Event,
    Forecast,
    ImpactEstimate,
    ImpactTarget,
    Verification,
)
from harness.core.scenario_config import load_scenario
from harness.data.filestore import FileStoreAdapter
from harness.eval.checks import (
    NULL_MAX_RATE,
    CheckResult,
    ForecastRecord,
    ShockBar,
    confounding,
    coverage,
    forecast_hits,
    gap_hits,
    null_control,
    raw_beta_hits,
    recovery,
    zero_cells,
)
from harness.eval.math_tier import to_jsonable
from harness.eval.records import cell_records, parse_time, true_values, version_records
from harness.eval.report import write_score
from harness.eval.truth_access import load_truth
from harness.quant.aggregate import Driver
from harness.runtime.forecasting import Forecaster
from harness.store import RunStore
from harness.verify.accepted import accepted_estimates, role_of

SCORE_LEAD = timedelta(hours=1)
FEW_INTERVALS = 40  # below this many intervals a coverage share is reported, not judged


class ScoreError(RuntimeError):
    pass


def _median(xs: list[float]) -> float | None:
    return statistics.median(xs) if xs else None


def null_forecasts(
    forecasts: list[ForecastRecord], null_tickers: set[str], max_rate: float = NULL_MAX_RATE
) -> CheckResult:
    """4g: judged as a rate, like the math tier (with 2–3 seeds one false pass is 11–17%)."""
    rows = [f for f in forecasts if f.ticker in null_tickers]
    bad = [f for f in rows if f.status != "no_detectable_effect"]
    rate = len(bad) / len(rows) if rows else 0.0
    return CheckResult(
        "null_control",
        bool(rows) and rate <= max_rate + 1e-12,
        {
            "n": len(rows),
            "false_passes": len(bad),
            "rate": rate,
            "max_rate": max_rate,
            "false_pass_targets": [{"ticker": f.ticker, "status": f.status} for f in bad],
        },
    )


def _by_status(nul: dict[str, Any]) -> str:
    """5f: say what the false passes are ("2 with a number, 1 pending"), not just how many."""
    counts: dict[str, int] = defaultdict(int)
    for f in nul.get("false_pass_targets", []):
        counts["with a number" if f.get("status") == "estimated" else str(f.get("status"))] += 1
    return ", ".join(f"{n} {k}" for k, n in sorted(counts.items())) or "none"


def _llm_costs(store: RunStore, run_id: str, view: Any) -> dict[str, Any]:
    calls = store.logs.llm_calls(run_id=run_id)
    per_event: dict[str | None, list[int]] = defaultdict(list)
    for c in calls:
        per_event[c.event_id].append((c.tokens_in or 0) + (c.tokens_out or 0))
    opening = per_event.pop(None, [])
    kinds: dict[str, dict[str, list[int]]] = defaultdict(lambda: {"calls": [], "tokens": []})
    for eid, toks in per_event.items():
        ev = view.get(eid) if eid else None
        kind = ev.kind if isinstance(ev, Event) else "unknown"
        kinds[kind]["calls"].append(len(toks))
        kinds[kind]["tokens"].append(sum(toks))
    handled = len(store.logs.routes(run_id=run_id, status="handled"))
    roles: dict[str, dict[str, int]] = defaultdict(lambda: {"calls": 0, "tokens": 0})
    for c in calls:
        roles[c.role]["calls"] += 1
        roles[c.role]["tokens"] += (c.tokens_in or 0) + (c.tokens_out or 0)
    independent: dict[str, dict[str, int]] = defaultdict(lambda: {"calls": 0, "tokens": 0})
    for c in calls:
        if role_of(c.agent_id) == "independent_analyst" and c.agent_id:
            independent[c.agent_id]["calls"] += 1
            independent[c.agent_id]["tokens"] += (c.tokens_in or 0) + (c.tokens_out or 0)
    a_calls = [float(v["calls"]) for v in independent.values()]
    a_tokens = [float(v["tokens"]) for v in independent.values()]
    event_calls = [len(t) for t in per_event.values()]
    event_tokens = [sum(t) for t in per_event.values()]
    return {
        "total": {"calls": len(calls), "tokens": sum(roles[r]["tokens"] for r in roles)},
        "opening_pass": {"calls": len(opening), "tokens": sum(opening)},
        "events_handled": handled,
        "events_with_llm_calls": len(per_event),
        "per_event_with_calls": {
            "calls_median": _median([float(x) for x in event_calls]),
            "calls_max": max(event_calls, default=0),
            "tokens_median": _median([float(x) for x in event_tokens]),
            "tokens_max": max(event_tokens, default=0),
        },
        "per_event_all_handled": {
            "calls_mean": sum(event_calls) / handled if handled else None,
            "tokens_mean": sum(event_tokens) / handled if handled else None,
        },
        "by_event_kind": {
            k: {
                "events": len(v["calls"]),
                "calls": sum(v["calls"]),
                "tokens": sum(v["tokens"]),
            }
            for k, v in sorted(kinds.items())
        },
        "by_role": dict(sorted(roles.items())),
        "double_estimate_cost_A": {
            "runs": len(independent),
            "calls_median": _median(a_calls),
            "calls_max": max(a_calls, default=None),
            "tokens_median": _median(a_tokens),
        },
    }


def _verification(view: Any, at: datetime) -> dict[str, Any]:
    gates: Counter[str] = Counter()
    by_role: dict[str, Counter[str]] = defaultdict(Counter)
    outcomes: Counter[str] = Counter()
    latest_outcome: dict[str, str] = {}
    sampled = 0
    for latest in view.query(Verification):
        for row in view.history(latest.id):
            if not isinstance(row, Verification):
                continue
            outcomes[row.outcome] += 1
            sampled += int(row.double_estimate_sampled)
            role = role_of(row.proposed_by) or "unknown"
            for g in row.gates:
                gates[f"{g.gate}:{g.status}"] += 1
                by_role[role][f"{g.gate}:{g.status}"] += 1
        latest_outcome[latest.subject_id] = latest.outcome
    awaiting = sorted(s for s, o in latest_outcome.items() if o == "awaiting_review")
    held: Counter[str] = Counter()
    for f in view.query(Forecast):
        for state in f.held_estimates.values():
            held[state] += 1
    return {
        "reviews_by_outcome": dict(sorted(outcomes.items())),
        "gate_results": dict(sorted(gates.items())),
        "gate_failures": {k: v for k, v in sorted(gates.items()) if k.endswith(":fail")},
        "gate_results_by_role": {r: dict(sorted(c.items())) for r, c in sorted(by_role.items())},
        "double_estimates_sampled": sampled,
        "subjects_awaiting_review": len(awaiting),
        "awaiting_review_ids": awaiting,
        "forecast_held_estimates": dict(sorted(held.items())),
    }


def _misleading(view: Any, truth: Any, verify_enabled: bool) -> dict[str, Any]:
    labels = truth.doc_labels
    misleading = set(truth.misleading_doc_ids)
    claims = {c.id: c for c in view.query(Claim)}
    latest = view.query(ImpactEstimate)
    used = accepted_estimates(view, latest).estimates if verify_enabled else latest
    rows = []
    for est in used:
        for cid in est.claim_ids:
            c = claims.get(cid)
            if c is not None and c.source_id in misleading:
                rows.append(
                    {
                        "estimate_id": est.id,
                        "status": est.status,
                        "claim_id": cid,
                        "doc_id": c.source_id,
                        "kind": labels[c.source_id].kind,
                    }
                )
    any_claim = sorted({c.source_id for c in claims.values() if c.source_id in misleading})
    return {
        "misleading_docs_in_dataset": len(misleading),
        "cited_by_accepted_estimates": len({r["doc_id"] for r in rows}),
        "accepted_estimates_citing": len({r["estimate_id"] for r in rows}),
        "by_kind": dict(sorted(Counter(r["kind"] for r in rows).items())),
        "rows": rows,
        "cited_by_any_claim": len(any_claim),
        "cited_by_any_claim_ids": any_claim,
    }


def score_run(run_dir: Path, *, dataset: Path | None = None) -> dict[str, Any]:
    manifest_path = run_dir / "run_manifest.json"
    if not manifest_path.is_file():
        raise ScoreError(f"{run_dir}: no run_manifest.json (only replay runs are scored)")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    start, end = parse_time(manifest["start"]), parse_time(manifest["end"])
    cfg = load_scenario(Path(manifest["scenario_path"]), created_at=start)
    ds = dataset or Path(manifest.get("dataset_path") or cfg.dataset)
    truth = load_truth(ds, run_manifest=manifest)
    data = FileStoreAdapter(ds)
    run_id = manifest["run_id"]
    target_time = truth.resolution_published_at - SCORE_LEAD
    at = min(target_time, end)
    notes = []
    if at < target_time:
        notes.append(
            f"the run ends at {end.isoformat()}, before the scoring time "
            f"{target_time.isoformat()}: scored at the run's end"
        )
    with RunStore.open(run_dir / "store.sqlite", scenario_id=cfg.scenario.id) as store:
        view = store.objects.as_of(at)
        targets = sorted(view.query(ImpactTarget), key=lambda t: t.id)
        markets = sorted(view.query(DriverMarket), key=lambda m: m.contract_id)
        drivers = [
            Driver(m.contract_id, outcome_id(m.contract_id, True), outcome_id(m.contract_id, False))
            for m in markets
        ]
        fc = Forecaster(
            store,
            data,
            scenario_id=cfg.scenario.id,
            rules=cfg.scenario.trigger_rules,
            analysis=cfg.analysis,
            verify=cfg.verify,
        )
        agg = fc.compute([t.id for t in targets], at)
        tv = true_values(truth, data, markets, drivers, targets, at)
        seed = truth.seed
        cells = cell_records(
            seed,
            view,
            agg.cells,
            targets,
            drivers,
            truth,
            neutral_prior_sd=cfg.analysis.neutral_prior_sd,
        )
        forecasts = []
        for f in sorted(agg.forecasts, key=lambda x: x.target_id):
            ticker = next(t.ticker or "" for t in targets if t.id == f.target_id)
            low = high = None
            for iv in f.intervals:
                if abs(iv.level - 0.8) < 1e-9:
                    low, high = iv.low, iv.high
            if low is None and f.ci_level is not None and abs(f.ci_level - 0.8) < 1e-9:
                low, high = f.ci_low, f.ci_high
            forecasts.append(
                ForecastRecord(
                    seed=seed,
                    ticker=ticker,
                    role=truth.targets[ticker].role,
                    arm="system",
                    floor=cfg.analysis.min_prior_sd,
                    status=f.status,
                    mean=f.mean,
                    low=low,
                    high=high,
                    true_value=tv.targets[f.target_id],
                    method=f.method,
                )
            )
        versions, zero_versions = version_records(
            seed, view=view, store=store, data=data, cfg=cfg, truth=truth, run_id=run_id, at=at
        )
        shock_bars = [ShockBar(seed=seed, bar_ts=s.bar_ts) for s in truth.shock_days]
        low_snr = {truth.low_snr_target}
        nulls = set(truth.null_targets)
        gap = coverage("coverage_gap", gap_hits(cells)).as_dict()
        combined = coverage("coverage_combined", forecast_hits(forecasts)).as_dict()
        for c in (gap, combined):
            c["judged"] = c["n"] >= FEW_INTERVALS
        checks = {
            "recovery": recovery(cells, exclude=low_snr).as_dict(),
            "null_control": null_forecasts(forecasts, nulls).as_dict(),
            "coverage_gap": gap,
            "coverage_combined": combined,
            "confounding": confounding(versions, shock_bars).as_dict(),
        }
        score = {
            "tier": "full",
            "run_id": run_id,
            "dataset": str(ds),
            "seed": seed,
            "orchestrator": manifest.get("orchestrator"),
            "window": {"start": start, "end": end},
            "score_time": at,
            "notes": notes,
            "passed": all(c["passed"] for c in checks.values()),
            "checks": checks,
            "reported": {
                "null_control_cells": null_control(cells, null_tickers=nulls).as_dict(),
                "coverage_raw_beta": coverage("raw_beta", raw_beta_hits(cells)).as_dict(),
                "zero_cells_final": zero_cells(cells),
                "zero_cells_all_versions": zero_versions,
            },
            "forecasts": [f.__dict__ for f in forecasts],
            "cells": [c.__dict__ for c in cells],
            "low_snr": {
                "ticker": truth.low_snr_target,
                "forecast": next(
                    (f.__dict__ for f in forecasts if f.ticker == truth.low_snr_target), None
                ),
                "cells": [c.__dict__ for c in cells if c.ticker == truth.low_snr_target],
            },
            "misleading": _misleading(view, truth, cfg.verify.enabled),
            "llm": _llm_costs(store, run_id, store.objects.as_of(end)),
            "verification": _verification(store.objects.as_of(end), end),
            "escalations": dict(
                sorted(
                    Counter(e.reason[:80] for e in store.logs.escalations(run_id=run_id)).items()
                )
            ),
            "degraded_days": manifest.get("degraded_days", []),
            "verification_manifest": manifest.get("verification"),
        }
    out: dict[str, Any] = to_jsonable(score)
    return out


# ------------------------------------------------------------------ markdown


def _pct(x: float | None) -> str:
    return "–" if x is None else f"{100 * x:.1f}%"


def render_full_markdown(s: dict[str, Any]) -> str:
    ck = s["checks"]

    def ok(c: dict[str, Any]) -> str:
        if "judged" in c and not c["judged"]:
            return "not judged (too few intervals)"
        return "**PASS**" if c["passed"] else "**FAIL**"

    rec, nul, cg, cc, con = (
        ck["recovery"],
        ck["null_control"],
        ck["coverage_gap"],
        ck["coverage_combined"],
        ck["confounding"],
    )
    llm, ver, mis = s["llm"], s["verification"], s["misleading"]
    lines = [
        f"# Full-tier score: {s['run_id']}",
        "",
        f"Dataset `{s['dataset']}` (seed {s['seed']}); orchestrator {s['orchestrator']}; window "
        f"{s['window']['start']} → {s['window']['end']}; scored at {s['score_time']}.",
        "",
        *[f"- Note: {n}" for n in s["notes"]],
        "",
        "## The four checks",
        "",
        "| Check | Result | Detail |",
        "|---|---|---|",
        f"| Recovery | {ok(rec)} | {rec['n']} effect cells: {rec['within_1se']} within 1 se, "
        f"{rec['outside_1se']} outside, {rec['wrong_sign']} wrong sign, {rec['missed']} missed |",
        f"| Null control (forecasts) | {ok(nul)} | {nul['false_passes']} of {nul['n']} null "
        f"targets not 'no detectable effect' ({_by_status(nul)}) |",
        f"| Coverage: gap | {ok(cg)} | {_pct(cg['coverage'])} ({cg['hits']}/{cg['n']}) |",
        f"| Coverage: combined forecast | {ok(cc)} | {_pct(cc['coverage'])} "
        f"({cc['hits']}/{cc['n']}) |",
        f"| Confounding | {ok(con)} | {con['passed_versions_with_shock_window']} passed versions "
        "with a shock bar in an event window |",
        "",
        "## Forecasts at the scoring time",
        "",
        "| Target | Role | Status | Method | Mean | 80% interval | True value |",
        "|---|---|---|---|---|---|---|",
    ]
    for f in s["forecasts"]:
        iv = "–" if f["low"] is None else f"[{f['low']:+.4f}, {f['high']:+.4f}]"
        mean = "–" if f["mean"] is None else f"{f['mean']:+.4f}"
        lines.append(
            f"| {f['ticker']} | {f['role']} | {f['status']} | {f['method']} | {mean} | {iv} | "
            f"{f['true_value']:+.4f} |"
        )
    lines += [
        "",
        f"## Low-signal target ({s['low_snr']['ticker']})",
        "",
        "| Driver | Planted β | Evidence | Gap | Gap sd |",
        "|---|---|---|---|---|",
    ]
    for c in s["low_snr"]["cells"]:
        gm = "–" if c["gap_mean"] is None else f"{c['gap_mean']:+.3f}"
        gs = "–" if c["gap_sd"] is None else f"{c['gap_sd']:.3f}"
        lines.append(f"| {c['contract_id']} | {c['planted']:+.2f} | {c['status']} | {gm} | {gs} |")
    lines += [
        "",
        "## Misleading documents",
        "",
        f"- In the dataset: {mis['misleading_docs_in_dataset']}; cited by an accepted estimate: "
        f"**{mis['cited_by_accepted_estimates']}** (in {mis['accepted_estimates_citing']} "
        f"estimates; by kind {mis['by_kind']}); cited by any claim: {mis['cited_by_any_claim']}.",
        "",
        "## LLM cost",
        "",
        f"- Total {llm['total']['calls']} calls, {llm['total']['tokens']:,} tokens; opening pass "
        f"{llm['opening_pass']['calls']} calls, {llm['opening_pass']['tokens']:,} tokens.",
        f"- Events handled {llm['events_handled']}, with LLM calls {llm['events_with_llm_calls']}; "
        f"per event with calls: median {llm['per_event_with_calls']['calls_median']} calls "
        f"(max {llm['per_event_with_calls']['calls_max']}), median "
        f"{llm['per_event_with_calls']['tokens_median']} tokens; over all handled events: mean "
        f"{llm['per_event_all_handled']['calls_mean']} calls.",
        f"- By event kind: {llm['by_event_kind']}.",
        f"- By role: {llm['by_role']}.",
        f"- Double-estimate cost A: {llm['double_estimate_cost_A']}.",
        "",
        "## Verification",
        "",
        f"- Reviews by outcome: {ver['reviews_by_outcome']}; double estimates sampled "
        f"{ver['double_estimates_sampled']}.",
        f"- Gate failures: {ver['gate_failures']}.",
        f"- Subjects whose latest review is awaiting review: {ver['subjects_awaiting_review']}; "
        f"estimates held back in forecasts: {ver['forecast_held_estimates']}.",
        f"- Escalations: {s['escalations'] or 'none'}.",
        f"- Degraded days: {s['degraded_days'] or 'none'}.",
        "",
    ]
    return "\n".join(lines)


def score_and_write(run_dir: Path, *, dataset: Path | None = None) -> dict[str, Any]:
    score = score_run(run_dir, dataset=dataset)
    write_score(run_dir, score, render_full_markdown(score))
    return score
