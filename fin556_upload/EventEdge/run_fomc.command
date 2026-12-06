#!/bin/bash
# Double-click: FOMC 2025-03-19 order-book backtest, end to end.
#   1. fetch ES (channel 310) 16:00-20:10 UTC for Mar 17-20 from the course Box (104 ten-minute files;
#      streams ~1.5 GB per file through rclone, keeps ~10-30 MB of ES each; roughly 1-2 hours)
#   2. build per-second book features for those days + Mar 27 (control day, already on disk)
#   3. run the backtest; results in event_backtest/results/fomc_2025_03_19/
# Re-running skips files and days that are already done. Safe to run while the iCloud archive runs.
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"                 # "Low Latency - High Frequency"
cd "$ROOT"
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
command -v rclone >/dev/null || { echo "rclone missing: run 0_data_acquisition/run_archive.command once first (it installs rclone)."; read; exit 1; }
VENV=".venv.nosync"
[ -x "$VENV/bin/python" ] || python3 -m venv "$VENV"
"$VENV/bin/pip" install -q zstandard numpy pandas pyarrow polars scikit-learn statsmodels matplotlib pyyaml tabulate joblib xgboost catboost
"$VENV/bin/pip" install -q lightgbm || echo "lightgbm not installed (needs 'brew install libomp'); LightGBM rows will be skipped."
caffeinate -i -s -w $$ &

STAMPS=""
for d in 20250317 20250318 20250319 20250320; do
  for t in 160000 161000 162000 163000 164000 165000 170000 171000 172000 173000 174000 175000 \
           180000 181000 182000 183000 184000 185000 190000 191000 192000 193000 194000 195000 200000 201000; do
    STAMPS="$STAMPS ${d}T${t}"
  done
done
echo ">> 1/3 fetching ES from Box (skips files already on disk)"
"$VENV/bin/python" 2_ie421_processing/tools/fetch_es.py $STAMPS --workers 2

echo ">> 2/3 building per-second book features"
OUT="2_ie421_processing/data.nosync/book_features"
mkdir -p "$OUT"
cd "$HERE"
for d in 20250317 20250318 20250319 20250320 20250327; do
  n_raw=$(ls "$ROOT/2_ie421_processing/data.nosync/raw/$d/"*.slim.zst 2>/dev/null | wc -l | tr -d ' ')
  done_flag="$ROOT/$OUT/ES_${d}.n${n_raw}.done"
  if [ -f "$done_flag" ]; then echo "   $d done"; continue; fi
  "$ROOT/$VENV/bin/python" -m ebt.book_features "$ROOT/$OUT/ES_${d}.parquet" \
      "$ROOT/2_ie421_processing/data.nosync/raw/$d/"*.slim.zst --decoder "$ROOT/2_ie421_processing"
  touch "$done_flag"
done

echo ">> 3/3 running the backtest"
"$ROOT/$VENV/bin/python" run.py configs/fomc_2025_03_19.yaml
"$ROOT/$VENV/bin/python" tests/test_validation.py || true
open "results/fomc_2025_03_19" 2>/dev/null || true
echo ">> FOMC week done. Starting the iCloud CME archive in a new window..."
open -a Terminal "$ROOT/0_data_acquisition/run_archive.command"
echo ">> Finished. You can close this window."
