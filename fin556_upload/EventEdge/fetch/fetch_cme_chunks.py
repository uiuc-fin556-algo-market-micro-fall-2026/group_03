"""Download CME data from Databento in daily chunks, resumable (for large tick pulls).

    python fetch_cme_chunks.py <out_dir> <start_date> <end_date> SYMBOL [...] [--schema trades] [--max-cost 20] [--budget 150]

Each (symbol, day) is saved as <out>/parts/<schema>_<symbol>_<YYYYMMDD>.parquet; stops after --budget seconds
so it can be re-run until done. When every part of a symbol exists, they are merged into <out>/<schema>_<symbol>.parquet.
Reads DATABENTO_API_KEY from 3_fin556/midterms_cme_databento/.env (never copied).
"""
import argparse, os, pathlib, time
import pandas as pd
import databento as db

ENV = pathlib.Path(__file__).resolve().parents[2] / "midterms_cme_databento" / ".env"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out"); ap.add_argument("start"); ap.add_argument("end"); ap.add_argument("symbols", nargs="+")
    ap.add_argument("--schema", default="trades"); ap.add_argument("--max-cost", type=float, default=20)
    ap.add_argument("--budget", type=float, default=150)
    a = ap.parse_args()
    for line in ENV.read_text().splitlines():
        k, _, v = line.partition("="); os.environ.setdefault(k.strip(), v.strip())
    out = pathlib.Path(a.out); parts = out / "parts"; parts.mkdir(parents=True, exist_ok=True)
    c = db.Historical(); t0 = time.time()
    days = pd.date_range(a.start, a.end, freq="D", inclusive="left")
    todo = [(s, d) for s in a.symbols for d in days if not (parts / f"{a.schema}_{s}_{d:%Y%m%d}.parquet").exists()
            and not (out / f"{a.schema}_{s}.parquet").exists()]
    if todo and not (parts / ".cost_ok").exists():
        cost = c.metadata.get_cost(dataset="GLBX.MDP3", schema=a.schema, symbols=a.symbols, stype_in="raw_symbol",
                                   start=a.start, end=a.end)
        print(f"cost ${cost:.2f}")
        if cost > a.max_cost:
            raise SystemExit("above --max-cost; not downloading")
        (parts / ".cost_ok").write_text(f"{cost:.2f}")
    for s, d in todo:
        if time.time() - t0 > a.budget:
            print("budget used; re-run to continue"); return
        df = c.timeseries.get_range(dataset="GLBX.MDP3", schema=a.schema, symbols=[s], stype_in="raw_symbol",
                                    start=d, end=d + pd.Timedelta(days=1)).to_df()
        df.to_parquet(parts / f"{a.schema}_{s}_{d:%Y%m%d}.parquet"); print(s, f"{d:%Y-%m-%d}", len(df), flush=True)
    for s in a.symbols:
        f = out / f"{a.schema}_{s}.parquet"
        ps = [parts / f"{a.schema}_{s}_{d:%Y%m%d}.parquet" for d in days]
        if not f.exists() and all(p.exists() for p in ps):
            pd.concat([pd.read_parquet(p) for p in ps]).to_parquet(f); print("merged", s)
    print("done")


if __name__ == "__main__":
    main()
