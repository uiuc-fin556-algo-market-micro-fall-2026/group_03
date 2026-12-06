"""Download CME 1-minute bars from Databento (GLBX.MDP3) for any window and contracts.

    python fetch_cme.py <out_dir> <start> <end> SYMBOL [SYMBOL ...] [--schema ohlcv-1m] [--max-cost 2]
    e.g. python fetch_cme.py ../../elections_2024_cme_databento 2024-11-01 2024-11-09 ESZ4 NQZ4 RTYZ4 ZNZ4 ZBZ4 ZTZ4

Reads DATABENTO_API_KEY from 3_fin556/midterms_cme_databento/.env (never copied). Checks the cost first and
stops if it is above --max-cost (USD). Skips files already on disk. Output: <schema>_<symbol>.parquet (UTC index).
"""
import argparse
import os
import pathlib

import databento as db

HERE = pathlib.Path(__file__).resolve().parent
ENV = HERE.parents[1] / "midterms_cme_databento" / ".env"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out"); ap.add_argument("start"); ap.add_argument("end"); ap.add_argument("symbols", nargs="+")
    ap.add_argument("--schema", default="ohlcv-1m"); ap.add_argument("--max-cost", type=float, default=2.0)
    a = ap.parse_args()
    for line in ENV.read_text().splitlines():
        k, _, v = line.partition("="); os.environ.setdefault(k.strip(), v.strip())
    out = pathlib.Path(a.out); out.mkdir(parents=True, exist_ok=True)
    c = db.Historical()
    todo = [s for s in a.symbols if not (out / f"{a.schema}_{s}.parquet").exists()]
    if not todo:
        print("all cached"); return
    cost = c.metadata.get_cost(dataset="GLBX.MDP3", schema=a.schema, symbols=todo, stype_in="raw_symbol",
                               start=a.start, end=a.end)
    print(f"cost for {todo}: ${cost:.2f}")
    if cost > a.max_cost:
        raise SystemExit(f"cost ${cost:.2f} above --max-cost ${a.max_cost}; not downloading")
    for s in todo:
        store = c.timeseries.get_range(dataset="GLBX.MDP3", schema=a.schema, symbols=[s], stype_in="raw_symbol",
                                       start=a.start, end=a.end)
        df = store.to_df()
        df.to_parquet(out / f"{a.schema}_{s}.parquet")
        print(f"{s}: {len(df)} rows {df.index.min()} -> {df.index.max()}", flush=True)
    (out / "README.md").write_text(
        f"# CME 1-minute bars (Databento GLBX.MDP3)\n\nPulled with `event_backtest/fetch/fetch_cme.py`. "
        f"Window (UTC) {a.start} to {a.end}. Contracts: {', '.join(a.symbols)}. Cost ${cost:.2f} (Databento credit).\n\n"
        f"Files: `{a.schema}_<symbol>.parquet`, index ts_event (UTC, bar start), columns open/high/low/close/volume.\n"
        "CME halts daily 17:00-18:00 ET.\n")


if __name__ == "__main__":
    main()
