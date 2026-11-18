"""Score files: ``score.json`` (everything) and ``score.md`` (the same, for people).

Pass/fail (approved in session 4e): recovery, null control, confounding, and two coverage lines,
the posterior gap (arm A, cells whose evidence was combined) and the combined forecast interval
(arm B honest, at the scenario's ``min_prior_sd``). Everything else is reported, not judged.
"""

from __future__ import annotations

import json
import statistics
import time
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from harness.core.scenario_config import load_scenario
from harness.eval.calibration import cluster_bootstrap
from harness.eval.checks import (
    CellRecord,
    ForecastRecord,
    confounding,
    coverage,
    forecast_hits,
    gap_hits,
    null_control,
    raw_beta_hits,
    recovery,
    unselected_gap_hits,
    zero_cells,
)
from harness.eval.math_tier import (
    ARM_A,
    ARM_B_BIASED,
    ARM_B_HONEST,
    MathTierSettings,
    SeedResult,
    run_seeds,
    to_jsonable,
)


def _floor_key(f: float | None) -> str:
    return "none" if f is None else f"{f:g}"


def _median(xs: Sequence[float]) -> float | None:
    return statistics.median(xs) if xs else None


def _cov(name: str, hits: list[bool]) -> dict[str, Any]:
    return coverage(name, hits).as_dict()


def _power(cells: list[CellRecord], results: Sequence[SeedResult]) -> list[dict[str, Any]]:
    rows = []
    keys = sorted({(c.ticker, c.contract_id, c.planted) for c in cells if c.planted != 0.0})
    versions = [v for r in results for v in r.versions]
    for ticker, cid, planted in keys:
        mine = [c for c in cells if (c.ticker, c.contract_id) == (ticker, cid)]
        vs = [v for v in versions if (v.ticker, v.contract_id) == (ticker, cid)]
        fails = Counter(
            "+".join(c.failed) if c.status != "passed" and c.failed else c.status
            for c in mine
            if c.status != "passed"
        )
        t_values = [abs(c.beta / c.se) for c in mine if c.beta is not None and c.se]
        rows.append(
            {
                "ticker": ticker,
                "contract_id": cid,
                "planted": planted,
                "seeds": len(mine),
                "final_passed": sum(c.status == "passed" for c in mine),
                "final_accepted": sum(c.accepted for c in mine),
                "final_not_passed_by_reason": dict(sorted(fails.items())),
                "insufficient_data": sum(c.status == "insufficient_data" for c in mine),
                "windows": dict(sorted(Counter(c.n_windows for c in mine).items())),
                "median_abs_t": _median(t_values),
                "all_versions": len(vs),
                "all_versions_passed": sum(v.status == "passed" for v in vs),
            }
        )
    return rows


def build_math_score(results: Sequence[SeedResult], meta: dict[str, Any]) -> dict[str, Any]:
    results = sorted(results, key=lambda r: r.seed)
    cells = [c for r in results for c in r.cells]
    forecasts = [f for r in results for f in r.forecasts]
    low_snr = {r.low_snr_target for r in results}
    nulls = {t for r in results for t in r.null_targets}
    floor = meta["min_prior_sd"]

    def fc(arm: str, fl: float | None, role: str | None = None) -> list[ForecastRecord]:
        return [
            f
            for f in forecasts
            if f.arm == arm and f.floor == fl and (role is None or f.role == role)
        ]

    checks = {
        "recovery": recovery(cells, exclude=low_snr).as_dict(),
        "null_control": null_control(cells, null_tickers=nulls).as_dict(),
        "coverage_gap": _cov("coverage_gap", gap_hits(cells)),
        "coverage_combined": _cov("coverage_combined", forecast_hits(fc(ARM_B_HONEST, floor))),
        "confounding": confounding(
            [v for r in results for v in r.versions], [s for r in results for s in r.shocks]
        ).as_dict(),
    }
    tickers = sorted({c.ticker for c in cells})
    reported: dict[str, Any] = {
        "coverage_raw_beta_all_cells": _cov("raw_beta", raw_beta_hits(cells)),
        "coverage_raw_beta_by_cell": {
            f"{t}|{cid}": _cov(
                "raw_beta",
                raw_beta_hits([c for c in cells if (c.ticker, c.contract_id) == (t, cid)]),
            )
            for t, cid in sorted({(c.ticker, c.contract_id) for c in cells})
        },
        "coverage_raw_beta_effect_cells": _cov(
            "raw_beta", raw_beta_hits([c for c in cells if c.planted != 0.0])
        ),
        "coverage_raw_beta_zero_cells": _cov(
            "raw_beta", raw_beta_hits([c for c in cells if c.planted == 0.0])
        ),
        "coverage_gap_by_target": {
            t: _cov("gap", gap_hits([c for c in cells if c.ticker == t])) for t in tickers
        },
        # 4g: every effect cell, passed or not (no selection by the test)
        "coverage_unselected_gap_effect_cells": _cov("unselected_gap", unselected_gap_hits(cells)),
        "coverage_selected_gap_effect_cells": _cov(
            "selected_gap", gap_hits([c for c in cells if c.planted != 0.0])
        ),
        "coverage_unselected_gap_by_target": {
            t: _cov("unselected_gap", unselected_gap_hits([c for c in cells if c.ticker == t]))
            for t in tickers
        },
        "coverage_combined_arm_a_hollow": _cov("combined_arm_a", forecast_hits(fc(ARM_A, floor))),
        "arm_a_forecast_status": dict(
            sorted(Counter(f"{f.role}:{f.status}" for f in fc(ARM_A, floor)).items())
        ),
        "coverage_combined_by_target": {
            t: _cov(
                "combined", forecast_hits([f for f in fc(ARM_B_HONEST, floor) if f.ticker == t])
            )
            for t in tickers
        },
    }
    prior_sd: dict[str, Any] = {}
    for fl in meta["floors"]:
        pulls = [p for r in results for p in r.pulls if p.floor == fl]
        biased = [p.pull for p in pulls if p.arm == ARM_B_BIASED and p.pull is not None]
        honest = [p.pull for p in pulls if p.arm == ARM_B_HONEST and p.pull is not None]
        prior_sd[_floor_key(fl)] = {
            "honest_combined_coverage": _cov("c", forecast_hits(fc(ARM_B_HONEST, fl))),
            "misspecified_combined_coverage": _cov("c", forecast_hits(fc(ARM_B_BIASED, fl))),
            "misspecified_pull_median": _median(biased),
            "misspecified_pull_min": min(biased) if biased else None,
            "misspecified_pull_n": len(biased),
            "honest_pull_median": _median(honest),
        }
    low_rows = [
        {
            "seed": c.seed,
            "contract_id": c.contract_id,
            "planted": c.planted,
            "status": c.status,
            "failed": list(c.failed),
            "beta": c.beta,
            "se": c.se,
            "t": (c.beta / c.se) if c.beta is not None and c.se else None,
            "windows": c.n_windows,
            "accepted": c.accepted,
        }
        for c in cells
        if c.ticker in low_snr and c.planted != 0.0
    ]
    zc = zero_cells(cells)
    zc_versions: dict[str, float] = {
        "n": sum(r.zero_cell_versions["n"] for r in results),
        "passed": sum(r.zero_cell_versions["passed"] for r in results),
    }
    zc_versions["rate"] = zc_versions["passed"] / zc_versions["n"] if zc_versions["n"] else 0.0
    moves: Counter[str] = Counter()
    for r in results:
        moves.update(r.moves)
    seconds = [r.seconds for r in results]
    rows = [c for r in results for c in r.calibration]
    calib: dict[str, Any] | None = None
    if rows:

        def by_seed(key: str) -> dict[int, list[bool]]:
            out: dict[int, list[bool]] = {}
            for c in rows:
                if c.get(key) is not None:
                    out.setdefault(c["seed"], []).append(bool(c[key]))
            return out

        def mean(key: str, subset: list[dict[str, Any]]) -> float | None:
            xs = [float(c[key]) for c in subset if c.get(key) is not None]
            return sum(xs) / len(xs) if xs else None

        roles = sorted({c["role"] for c in rows})
        calib = {
            "n": len(rows),
            "rebuilt_matches": sum(bool(c["rebuilt_matches"]) for c in rows),
            "coverage": {
                k: cluster_bootstrap(by_seed(k)) for k in ("hit", "hit_band_off", "hit_independent")
            },
            "sbc": {
                "band": mean("sbc_band", rows),
                "face_value": mean("sbc_face_value", rows),
                "by_role": {
                    r: {
                        "band": mean("sbc_band", [c for c in rows if c["role"] == r]),
                        "face_value": mean("sbc_face_value", [c for c in rows if c["role"] == r]),
                    }
                    for r in roles
                },
            },
            "median_width": {
                k: _median([float(c[k]) for c in rows if c.get(k) is not None])
                for k in ("width", "width_band_off", "width_independent")
            },
        }
    score: dict[str, Any] = to_jsonable(
        {
            "tier": "math",
            **meta,
            "passed": all(c["passed"] for c in checks.values()),
            "checks": checks,
            "reported": reported,
            "power": _power(cells, results),
            "zero_cells_final": zc,
            "zero_cells_all_versions": zc_versions,
            "low_snr": {"tickers": sorted(low_snr), "rows": low_rows},
            "min_prior_sd_judgement": prior_sd,
            "moves": dict(moves),
            "calibration": calib,
            "seconds_per_seed": {"median": _median(seconds), "max": max(seconds, default=None)},
            "per_seed": [
                {
                    "seed": r.seed,
                    "score_time": r.score_time,
                    "moves": r.moves,
                    "cells_passed": sum(c.status == "passed" for c in r.cells),
                    "seconds": r.seconds,
                }
                for r in results
            ],
        }
    )
    return score


# ------------------------------------------------------------------ markdown


def _pct(x: float | None) -> str:
    return "–" if x is None else f"{100 * x:.1f}%"


def _num(x: float | None, nd: int = 3) -> str:
    return "–" if x is None else f"{x:+.{nd}f}"


def _fmt_se(x: float | None) -> str:
    return "–" if x is None else f"{x:.3f}"


def _cov_cell(c: dict[str, Any]) -> str:
    return f"{_pct(c['coverage'])} ({c['hits']}/{c['n']})" if c["n"] else "– (0)"


def render_math_markdown(s: dict[str, Any]) -> str:
    ck = s["checks"]
    rec, nul, cg, cc, con = (
        ck["recovery"],
        ck["null_control"],
        ck["coverage_gap"],
        ck["coverage_combined"],
        ck["confounding"],
    )

    def ok(c: dict[str, Any]) -> str:
        return "**PASS**" if c["passed"] else "**FAIL**"

    lines = [
        f"# Math-tier score: {s['config']}, {len(s['seeds'])} seeds",
        "",
        f"Seeds {s['seeds'][0]}–{s['seeds'][-1]}; scenario `{s['scenario']}`; "
        f"git `{s['git_commit']}`; scored at {s['score_time_rule']}. No LLM. Overall: "
        + ("**PASS**" if s["passed"] else "**FAIL**"),
        "",
        "Prior (arm A): every cell an analyst null; where evidence passed, the neutral prior "
        f"N(0, {s['neutral_prior_sd']:g}²). Arm B: simulated analysts built from the truth "
        "(honest: true cells + N(0, 0.03²), sd 0.03; mis-specified: 1/4 of the true cells, sd "
        "0.005).",
        "",
        "## The four checks",
        "",
        "| Check | Result | Detail |",
        "|---|---|---|",
        f"| Recovery | {ok(rec)} | {rec['n']} effect cells (low-signal target excluded): "
        f"{rec['within_1se']} within 1 se, {rec['outside_1se']} outside, {rec['wrong_sign']} wrong"
        f" sign, **{rec['missed']} missed**; within-1-se share {rec['within_share']:.2f} "
        f"(line {rec['min_within_share']:.2f}) |",
        f"| Null control (rate, line {100 * nul['max_rate']:.0f}%) | {ok(nul)} | "
        f"{nul['false_passes']} false passes in {nul['n']} null-target cells "
        f"({_pct(nul['rate'])}) |",
        f"| Coverage: posterior gap (arm A) | {ok(cg)} | {_cov_cell(cg)} |",
        f"| Coverage: combined forecast (arm B honest, min_prior_sd {s['min_prior_sd']}) | {ok(cc)}"
        f" | {_cov_cell(cc)} |",
        f"| Confounding | {ok(con)} | {con['passed_versions_with_shock_window']} passed versions "
        "with a shock bar in an event window |",
        "",
    ]
    if rec["reasons"]:
        lines += ["Recovery: " + "; ".join(rec["reasons"]) + ".", ""]
    lines += [
        "## Power: effect cells (final evidence at the scoring time)",
        "",
        "| Target | Driver | Planted β | Passed | Accepted | Not passed, by failed condition | "
        "Windows (count: seeds) | Median abs t | All versions passed |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for p in s["power"]:
        reasons = ", ".join(f"{k} {v}" for k, v in p["final_not_passed_by_reason"].items()) or "–"
        windows = ", ".join(f"{k}: {v}" for k, v in p["windows"].items())
        lines.append(
            f"| {p['ticker']} | {p['contract_id']} | {p['planted']:+.2f} | "
            f"{p['final_passed']}/{p['seeds']} | {p['final_accepted']}/{p['seeds']} | {reasons} | "
            f"{windows} | {_num(p['median_abs_t'], 1)} | "
            f"{p['all_versions_passed']}/{p['all_versions']} |"
        )
    zc, zv = s["zero_cells_final"], s["zero_cells_all_versions"]
    lines += [
        "",
        "## False passes on zero cells (all targets per driver)",
        "",
        f"- Final state: {zc['passed']} of {zc['n']} zero cells passed ({_pct(zc['rate'])}); "
        + ", ".join(f"{k} {v['passed']}/{v['n']}" for k, v in zc["by_kind"].items())
        + ".",
        f"- Every stored version (each attribution event): {zv['passed']} of {zv['n']} "
        f"({_pct(zv['rate'])}).",
        "",
        "## Coverage, reported separately",
        "",
        "| Interval | 80% coverage |",
        "|---|---|",
        f"| Raw attributor β ± 1.28 se, all cells (4b re-check) | "
        f"{_cov_cell(s['reported']['coverage_raw_beta_all_cells'])} |",
        f"| … effect cells | {_cov_cell(s['reported']['coverage_raw_beta_effect_cells'])} |",
        f"| … zero cells | {_cov_cell(s['reported']['coverage_raw_beta_zero_cells'])} |",
        f"| Posterior gap, combined cells only (arm A; selected by passing) | {_cov_cell(cg)} |",
        f"| … effect cells only, selected | "
        f"{_cov_cell(s['reported']['coverage_selected_gap_effect_cells'])} |",
        f"| Gap of every effect cell, passed or not (unselected) | "
        f"{_cov_cell(s['reported']['coverage_unselected_gap_effect_cells'])} |",
        f"| Combined forecast, arm B honest | {_cov_cell(cc)} |",
        f"| Combined forecast, arm A (prior-dominated: hollow, not judged) | "
        f"{_cov_cell(s['reported']['coverage_combined_arm_a_hollow'])} |",
        "",
        "Raw β by cell:",
        "",
        "| Cell | Coverage |",
        "|---|---|",
    ]
    for k, v in s["reported"]["coverage_raw_beta_by_cell"].items():
        lines.append(f"| {k.replace('|', ' × ')} | {_cov_cell(v)} |")
    lines += ["", "Posterior gap and combined forecast by target:", ""]
    lines += [
        "| Target | Gap, selected (arm A) | Gap, unselected | Combined (arm B honest) |",
        "|---|---|---|---|",
    ]
    for t, v in s["reported"]["coverage_gap_by_target"].items():
        combined = s["reported"]["coverage_combined_by_target"][t]
        unsel = s["reported"]["coverage_unselected_gap_by_target"][t]
        lines.append(f"| {t} | {_cov_cell(v)} | {_cov_cell(unsel)} | {_cov_cell(combined)} |")
    lines += [
        "",
        "Arm A forecast statuses (role: status → count): "
        + ", ".join(f"{k} {v}" for k, v in s["reported"]["arm_a_forecast_status"].items()),
        "",
        "## `min_prior_sd` (arm B)",
        "",
        "| Floor | Honest combined 80% | Mis-specified combined 80% | Mis-specified pull: median"
        " / lowest (n) | Honest pull median |",
        "|---|---|---|---|---|",
    ]
    for k, v in s["min_prior_sd_judgement"].items():
        lines.append(
            f"| {k} | {_cov_cell(v['honest_combined_coverage'])} | "
            f"{_cov_cell(v['misspecified_combined_coverage'])} | "
            f"{_num(v['misspecified_pull_median'], 2)} / {_num(v['misspecified_pull_min'], 2)} "
            f"({v['misspecified_pull_n']}) | {_num(v['honest_pull_median'], 2)} |"
        )
    lines += [
        "",
        "Pull = share of the way from the prior gap to the planted β, on cells whose evidence "
        "was combined.",
        "",
        f"## Low-signal target ({', '.join(s['low_snr']['tickers'])})",
        "",
        "| Seed | Driver | Status | Failed | β | se | t | Windows |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for r in s["low_snr"]["rows"]:
        lines.append(
            f"| {r['seed']} | {r['contract_id']} | {r['status']} | "
            f"{', '.join(r['failed']) or '–'} | {_num(r['beta'])} | {_fmt_se(r['se'])} | "
            f"{_num(r['t'], 1)} | "
            f"{r['windows']} |"
        )
    lines += [
        "",
        "## Confounding detail",
        "",
        f"- Unique shock bars (seed, bar) inside some version's lookback: "
        f"{con['unique_shock_bars_seen']}; of those, with a driver move past the trigger "
        f"threshold in that bar (only these can be flagged or become event windows): "
        f"{con['unique_shock_bars_past_threshold']}; left unflagged in some version although "
        f"past the threshold: {con['unique_shock_bars_unflagged_past_threshold']}.",
        f"- Per (version, shock bar) pair: {con['shock_bars_in_lookback']} pairs, "
        f"{con['shock_bars_excluded']} excluded, {con['shock_bars_not_flagged']} not flagged "
        "(a bar whose move stays below the threshold is never flagged; that is by design).",
        f"- Versions not passed whose event windows contained a shock bar: "
        f"{con['other_versions_with_shock_window']}.",
        f"- Evidence versions written after a move detected in a shock hour: "
        f"{con['versions_triggered_in_shock_hour']} (one version per target per move).",
        "",
        *_calibration_md(s.get("calibration")),
        "## Run",
        "",
        f"- Moves: {s['moves']}.",
        f"- Seconds per seed: median {s['seconds_per_seed']['median']:.1f}, max "
        f"{s['seconds_per_seed']['max']:.1f}; wall {s['wall_seconds']:.0f} s with "
        f"{s['workers']} workers.",
        "",
    ]
    return "\n".join(lines)


def _calibration_md(c: dict[str, Any] | None) -> list[str]:
    if not c:
        return []
    cov = c["coverage"]

    def ci(k: str) -> str:
        x = cov[k]
        if x["coverage"] is None:
            return "–"
        lo, hi = x["ci90"]
        return f"{_pct(x['coverage'])} (90% seed-cluster CI {_pct(lo)}–{_pct(hi)})"

    lines = [
        "## Calibration diagnostics (session 4f item 3: honest analyst, scenario floor)",
        "",
        f"- Monte Carlo inputs rebuilt from the cells reproduce the forecast's interval in "
        f"{c['rebuilt_matches']} of {c['n']} forecasts.",
        f"- (a) Coverage against the truth: {ci('hit')}; binomial sd alone "
        f"{_pct(cov['hit']['binomial_sd'])}.",
        f"- (b) SBC, synthetic truths from the system's inputs: with the band "
        f"{_pct(c['sbc']['band'])} (machinery check, ~80% by construction); probabilities at face "
        f"value {_pct(c['sbc']['face_value'])}.",
        "  By role: "
        + ", ".join(
            f"{r} {_pct(v['band'])} / {_pct(v['face_value'])}"
            for r, v in c["sbc"]["by_role"].items()
        )
        + ".",
        f"- (c) Ablations against the truth: band off {ci('hit_band_off')}; independent outcomes "
        f"{ci('hit_independent')}.",
        f"- Median 80% width: as forecast {c['median_width']['width']:.4f}, band off "
        f"{c['median_width']['width_band_off']:.4f}, independent "
        f"{c['median_width']['width_independent']:.4f}.",
        "",
    ]
    return lines


def write_score(out_dir: Path, score: dict[str, Any], markdown: str) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "score.json").write_text(
        json.dumps(score, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    (out_dir / "score.md").write_text(markdown, encoding="utf-8")


def score_math_tier(
    settings: MathTierSettings, run_dir: Path, *, git_commit: str | None = None
) -> dict[str, Any]:
    """Run every seed, write ``score.json`` and ``score.md`` to ``run_dir``, return the score."""
    started = time.perf_counter()
    results = run_seeds(settings, run_dir)
    cfg = load_scenario(settings.scenario, created_at=settings.config.start)
    meta = {
        "config": settings.config.name,
        "scenario": str(settings.scenario),
        "seeds": list(settings.seeds),
        "git_commit": git_commit,
        "score_time_rule": f"resolution published - {settings.score_lead}",
        "neutral_prior_sd": cfg.analysis.neutral_prior_sd,
        "min_prior_sd": cfg.analysis.min_prior_sd,
        "floors": list(settings.floors),
        "analysis": cfg.analysis.model_dump(mode="json"),
        "trigger_rules": cfg.scenario.trigger_rules.model_dump(mode="json"),
        "verify_enabled": cfg.verify.enabled,
        "workers": settings.workers,
    }
    score = build_math_score(results, meta)
    score["wall_seconds"] = time.perf_counter() - started
    write_score(run_dir, score, render_math_markdown(score))
    return score
