"""Time the what-if endpoint's computation on a full scenario (session 5d timing check).

The what-if screen calls ``GET /scenarios/{id}/what-if`` on every click, so it should answer in
about a second. This times :func:`harness.api.whatif.what_if` (everything the route does except
HTTP) on a store written by the math tier (``make score-math``): the full scenario's targets,
Bayesian aggregation, the copula and the scenario's ``mc_draws``, with no LLM. Prints the timings
and, with ``--profile``, the slowest functions. Writes nothing.

    uv run python scripts/time_what_if.py \\
        --store runs/eval_math_<stamp>_midterms_v1/seeds/s40.sqlite \\
        --dataset data/synthetic/eval/midterms_v1_s40
"""

from __future__ import annotations

import argparse
import cProfile
import io
import pstats
import statistics
import sys
import time
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from harness.api.runs import ReadAt, RunInfo  # noqa: E402
from harness.api.whatif import what_if  # noqa: E402
from harness.core.models import Forecast  # noqa: E402
from harness.core.scenario_config import load_scenario  # noqa: E402
from harness.data.filestore import FileStoreAdapter  # noqa: E402
from harness.store import RunStore  # noqa: E402

PICKS = ["", "HOUSE_D:yes", "HOUSE_D:yes,SENATE_D:no", "HOUSE_D:no,SENATE_D:yes,GOV_XX:yes"]


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--store", type=Path, required=True, help="a math-tier seed store (.sqlite)")
    ap.add_argument("--dataset", type=Path, required=True, help="that seed's dataset folder")
    ap.add_argument(
        "--scenario", type=Path, default=ROOT / "scenarios" / "midterms_2026_synthetic.yaml"
    )
    ap.add_argument("--repeat", type=int, default=5)
    ap.add_argument("--profile", action="store_true")
    args = ap.parse_args(argv)

    store = RunStore.open(args.store, scenario_id="", readonly=True)
    forecasts = store.objects.query(Forecast)
    at: datetime = max(f.created_at for f in forecasts)
    cfg = load_scenario(args.scenario.resolve(), created_at=at)
    data = FileStoreAdapter(args.dataset)
    info = RunInfo(
        run_id="timing",
        scenario_id=cfg.scenario.id,
        created_at=at,
        kind="replay",
        config_hash=cfg.config_hash,
        dataset_manifest=data.manifest.model_dump(mode="json"),
        store_path=args.store,
        manifest={"scenario_path": str(args.scenario.resolve())},
    )
    r = ReadAt(info, store, at, at)
    n_targets = len({f.target_id for f in forecasts})
    print(
        f"{n_targets} targets, mc_draws {cfg.analysis.mc_draws}, "
        f"aggregation {cfg.analysis.aggregation}, as_of {at.isoformat()}"
    )
    worst = 0.0
    for picks in PICKS:
        times = []
        for _ in range(args.repeat):
            t = time.perf_counter()
            out = what_if(r, data, picks)
            times.append(time.perf_counter() - t)
        med = statistics.median(times)
        worst = max(worst, med)
        estimated = sum(t.picked.status == "estimated" for t in out.targets)
        print(
            f"picks {picks or '(none)':<38} median {med:.3f}s  max {max(times):.3f}s  "
            f"({estimated}/{len(out.targets)} estimated)"
        )
    if args.profile:
        prof = cProfile.Profile()
        prof.enable()
        what_if(r, data, PICKS[-1])
        prof.disable()
        buf = io.StringIO()
        pstats.Stats(prof, stream=buf).sort_stats("cumulative").print_stats(25)
        print(buf.getvalue())
    store.close()
    print(f"slowest median: {worst:.3f}s ({'OK' if worst <= 1.0 else 'over 1 s'})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
