"""1-minute CME bars for a list of event days, front-month continuous contracts (Databento GLBX.MDP3).

    python fetch_cme_days.py <out_dir> <HH:MM-HH:MM UTC window> DATE [DATE ...] [--symbols ES NQ RTY ZN ZB ZT]
    e.g. python fetch_cme_days.py ../../fomc_cme_databento 15:00-21:00 2025-01-29 2025-03-19

Uses the volume-based front month ('ES.v.0' etc.), so contract rolls are handled. Checks the total cost first and
stops above --max-cost (USD). Output: ohlcv-1m_<ROOT>_<YYYYMMDD>.parquet. Skips files already on disk.
Key: DATABENTO_API_KEY in 3_fin556/midterms_cme_databento/.env (never copied).
"""
import argparse
import os
import pathlib

import databento as db

HERE = pathlib.Path(__file__).resolve().parent
ENV = HERE.parents[1] / "midterms_cme_databento" / ".env"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out"); ap.add_argument("window"); ap.add_argument("dates", nargs="+")
    ap.add_argument("--symbols", nargs="+", default=["ES", "NQ", "RTY", "ZN", "ZB", "ZT"])
    ap.add_argument("--max-cost", type=float, default=3.0)
    a = ap.parse_args()
    for line in ENV.read_text().splitlines():
        k, _, v = line.partition("="); os.environ.setdefault(k.strip(), v.strip())
    out = pathlib.Path(a.out); out.mkdir(parents=True, exist_ok=True)
    c = db.Historical()
    h0, h1 = a.window.split("-")
    jobs = [(d, s) for d in a.dates for s in a.symbols
            if not (out / f"ohlcv-1m_{s}_{d.replace('-', '')}.parquet").exists()]
    if not jobs:
        print("all cached"); return
    total = 0.0
    for d in sorted({d for d, _ in jobs}):
        syms = [f"{s}.v.0" for dd, s in jobs if dd == d]
        total += c.metadata.get_cost(dataset="GLBX.MDP3", schema="ohlcv-1m", symbols=syms, stype_in="continuous",
                                     start=f"{d}T{h0}", end=f"{d}T{h1}")
    print(f"total cost ${total:.2f} for {len(jobs)} files")
    if total > a.max_cost:
        raise SystemExit(f"above --max-cost ${a.max_cost}; not downloading")
    for d, s in jobs:
        df = c.timeseries.get_range(dataset="GLBX.MDP3", schema="ohlcv-1m", symbols=[f"{s}.v.0"],
                                    stype_in="continuous", start=f"{d}T{h0}", end=f"{d}T{h1}").to_df()
        df.to_parquet(out / f"ohlcv-1m_{s}_{d.replace('-', '')}.parquet")
        print(f"{d} {s}: {len(df)} rows", flush=True)
    (out / "README.md").write_text(
        "# CME 1-minute bars on FOMC days (Databento GLBX.MDP3)\n\n"
        f"Front-month continuous contracts (`<ROOT>.v.0`, volume-based roll). Window {a.window} UTC on each date.\n"
        "Pulled with `event_backtest/fetch/fetch_cme_days.py`. Files: `ohlcv-1m_<ROOT>_<YYYYMMDD>.parquet`, "
        "index ts_event (UTC, bar start).\n")


if __name__ == "__main__":
    main()
