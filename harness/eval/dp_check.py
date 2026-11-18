"""Mid vs last: does the attributor's probability source distort beta? (Session 4g item 2.)

Data only, no ``truth/``. For each seed's dataset and each driver on its venue of record:

- bar-level ``dp`` from the mid (else ``last``: what the attributor uses) and from ``last``
  alone; their difference (sd, max, share of bars where it is non-zero) and the implied
  attenuation ``1 - var(diff) / var(dp_last)`` (errors-in-variables: beta shrinks by about that
  share if the returns respond to ``last``);
- per (target, driver) cell, the all-driver regression's beta with each source and
  ``|beta_mid - beta_last| / se``.

Decision rule (docs/decisions.md "Session 4g methods", fixed before running): a real mismatch only
if some driver's attenuation exceeds 1% or the median ``|dbeta| / se`` over the effect cells
exceeds 0.1. The effect cells are named by the caller (from the generator config's planted betas).

    uv run python -m harness.eval.dp_check --seeds 20 [--first-seed 0] [--out runs/dp_check.json]
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from collections.abc import Sequence
from datetime import timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from harness.data.filestore import FileStoreAdapter
from harness.quant.align import align_driver_to_bars
from harness.quant.regression import factor_regression

ATTENUATION_LINE = 0.01
DBETA_LINE = 0.1
VENUE = "VENUE_A"  # the venue of record in the midterms scenarios (first alphabetically)


def _series(quotes: pd.DataFrame, *, last_only: bool) -> pd.Series:
    q = quotes[quotes["venue"] == VENUE].sort_values("ts", kind="mergesort")
    bid = pd.to_numeric(q["bid"], errors="coerce")
    ask = pd.to_numeric(q["ask"], errors="coerce")
    last = pd.to_numeric(q["last"], errors="coerce")
    p = last if last_only else ((bid + ask) / 2).where(bid.notna() & ask.notna(), last)
    out = pd.Series(p.to_numpy(dtype=float), index=pd.DatetimeIndex(q["ts"]))
    return out[out.notna() & ~out.index.duplicated(keep="last")]


def check_dataset(
    dataset: Path,
    *,
    drivers: Sequence[str],
    tickers: Sequence[str],
    factor_ids: Sequence[str],
    effect_cells: set[tuple[str, str]],
) -> dict[str, Any]:
    data = FileStoreAdapter(dataset)
    m = data.manifest
    start, end = m.coverage_start, m.coverage_end
    bars = data.prices.get_bars(tickers[0], start, as_of=end)
    index = pd.DatetimeIndex(bars["ts"])
    dps: dict[str, dict[str, pd.Series]] = {"mid": {}, "last": {}}
    per_driver: dict[str, Any] = {}
    for cid in drivers:
        quotes = data.markets.get_history(cid, start - timedelta(days=7), as_of=end, venue=VENUE)
        for name, last_only in (("mid", False), ("last", True)):
            al = align_driver_to_bars(_series(quotes, last_only=last_only), index)
            dps[name][cid] = pd.Series(al["dp"].to_numpy(), index=pd.DatetimeIndex(al["ts"]))
        diff = (dps["mid"][cid] - dps["last"][cid]).dropna()
        var_dp = float(dps["last"][cid].dropna().var())
        per_driver[cid] = {
            "diff_sd": float(diff.std()),
            "diff_max": float(diff.abs().max()),
            "share_bars_differ": float((diff.abs() > 1e-12).mean()),
            "attenuation": float(diff.var() / var_dp) if var_dp > 0 else 0.0,
        }
    f = data.prices.get_factor_returns(list(factor_ids), start, as_of=end)
    wide = f.pivot_table(index="ts", columns="factor_id", values="value_return")
    wide.index = pd.DatetimeIndex(wide.index)
    cells = []
    for ticker in tickers:
        rets = data.prices.get_returns(ticker, start, as_of=end)
        r = pd.Series(rets["ret"].to_numpy(), index=pd.DatetimeIndex(rets["ts"]))
        for cid in drivers:
            res = {}
            for name in ("mid", "last"):
                others = pd.DataFrame({c: dps[name][c] for c in drivers if c != cid})
                reg = factor_regression(r, dps[name][cid], pd.concat([wide, others], axis=1))
                res[name] = reg
            cells.append(
                {
                    "ticker": ticker,
                    "contract_id": cid,
                    "effect": (ticker, cid) in effect_cells,
                    "beta_mid": res["mid"].beta,
                    "beta_last": res["last"].beta,
                    "dbeta_over_se": abs(res["mid"].beta - res["last"].beta) / res["last"].se,
                }
            )
    return {"dataset": str(dataset), "drivers": per_driver, "cells": cells}


def summarise(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    atten = {cid: max(r["drivers"][cid]["attenuation"] for r in rows) for cid in rows[0]["drivers"]}
    eff = [c["dbeta_over_se"] for r in rows for c in r["cells"] if c["effect"]]
    every = [c["dbeta_over_se"] for r in rows for c in r["cells"]]
    med = statistics.median(eff) if eff else 0.0
    confirmed = max(atten.values()) > ATTENUATION_LINE or med > DBETA_LINE
    return {
        "datasets": len(rows),
        "max_attenuation_by_driver": atten,
        "max_diff_by_driver": {
            cid: max(r["drivers"][cid]["diff_max"] for r in rows) for cid in rows[0]["drivers"]
        },
        "share_bars_differ_by_driver": {
            cid: float(np.mean([r["drivers"][cid]["share_bars_differ"] for r in rows]))
            for cid in rows[0]["drivers"]
        },
        "median_dbeta_over_se_effect": med,
        "max_dbeta_over_se_effect": max(eff) if eff else 0.0,
        "median_dbeta_over_se_all": statistics.median(every) if every else 0.0,
        "lines": {"attenuation": ATTENUATION_LINE, "dbeta_over_se": DBETA_LINE},
        "confirmed": confirmed,
    }


def main(argv: list[str] | None = None) -> int:
    from harness.synthetic.configs import CONFIGS

    p = argparse.ArgumentParser(description="Mid vs last: the attributor's probability source.")
    p.add_argument("--seeds", type=int, required=True)
    p.add_argument("--first-seed", type=int, default=0)
    p.add_argument("--config", default="midterms_v1")
    p.add_argument("--data-root", type=Path, default=Path("data/synthetic/eval"))
    p.add_argument("--out", type=Path, default=Path("runs/dp_check.json"))
    args = p.parse_args(argv)
    cfg = CONFIGS[args.config]
    drivers = [d.contract_id for d in cfg.drivers]
    tickers = [t.ticker for t in cfg.targets]
    effect = {(t.ticker, c) for t in cfg.targets for c, b in t.beta.items() if b != 0.0}
    factor_ids = [f.factor_id for f in cfg.factors]
    rows = []
    for seed in range(args.first_seed, args.first_seed + args.seeds):
        ds = args.data_root / f"{cfg.name}_s{seed}"
        if not (ds / "manifest.json").is_file():
            print(f"error: no dataset {ds} (run make score-math first)", file=sys.stderr)
            return 2
        rows.append(
            check_dataset(
                ds, drivers=drivers, tickers=tickers, factor_ids=factor_ids, effect_cells=effect
            )
        )
    out = {"summary": summarise(rows), "rows": rows}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(out, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(out["summary"], indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
