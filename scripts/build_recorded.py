r"""Build a recorded dataset from raw files and write its data quality report (phase-7.md §7b).

    make build-real
    uv run python scripts/build_recorded.py \
        --config scenarios/midterms_2026_real.build.yaml --overwrite

The dataset goes to ``data/recorded/<dataset_id>/`` and the report to
``runs/data-quality/<dataset_id>.md`` (both git-ignored). After writing, the dataset is loaded back
through ``FileStoreAdapter`` and spot-checked: no contract is visible before it opens and no
resolution before it is public. Raw paths in the configs are relative to ``--root`` (default: the
current directory). ``--overwrite`` replaces an existing dataset folder that has a
``manifest.json``; it never deletes anything else.
"""

from __future__ import annotations

import argparse
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

from harness.data.filestore import FileStoreAdapter
from harness.data.recorded.build import build
from harness.data.recorded.config import load_build_config
from harness.data.recorded.kalshi import RecordedDataError
from harness.data.recorded.quality import quality_report
from harness.data.schema import MANIFEST_PATH

US = timedelta(microseconds=1)


def spot_check(dataset: Path) -> list[str]:
    """Point-in-time checks through the adapter, the way the harness reads the data."""
    src = FileStoreAdapter(dataset)
    problems = []
    for c in src.markets.list_contracts(as_of=src.manifest.coverage_end):
        before_open = src.markets.list_contracts(as_of=c.opens_at - US)
        if any(x.contract_id == c.contract_id for x in before_open):
            problems.append(f"{c.contract_id}: visible before opens_at")
        if c.resolved_at is not None:
            just_before = src.markets.list_contracts(as_of=c.resolved_at - US)
            hit = [x for x in just_before if x.contract_id == c.contract_id]
            if hit and hit[0].resolution is not None:
                problems.append(f"{c.contract_id}: resolution visible before resolved_at")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--root", type=Path, default=Path("."), help="base of the raw paths")
    parser.add_argument("--out", type=Path, help="default: data/recorded/<dataset_id>")
    parser.add_argument("--report", type=Path, help="default: runs/data-quality/<dataset_id>.md")
    parser.add_argument("--overwrite", action="store_true", help="replace an existing dataset")
    args = parser.parse_args(argv)

    cfg = load_build_config(args.config)
    out: Path = args.out or Path("data/recorded") / cfg.dataset_id
    report: Path = args.report or Path("runs/data-quality") / f"{cfg.dataset_id}.md"
    if out.exists() and any(out.iterdir()):
        if not args.overwrite:
            print(f"error: {out} is not empty (use --overwrite)", file=sys.stderr)
            return 2
        if not (out / MANIFEST_PATH).is_file():
            print(f"error: {out} has no {MANIFEST_PATH}; refusing to delete it", file=sys.stderr)
            return 2

    started = time.perf_counter()
    try:
        result = build(
            args.config,
            out,
            root=args.root,
            created_at=datetime.now(UTC).replace(microsecond=0),
            overwrite=out.exists(),
        )
    except (RecordedDataError, FileNotFoundError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    problems = spot_check(out)
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text(quality_report(result), encoding="utf-8")
    elapsed = time.perf_counter() - started
    rows = ", ".join(f"{k} {v:,}" for k, v in result.tables.items())
    print(f"wrote {cfg.dataset_id} to {out} in {elapsed:.1f}s: {rows}")
    print(f"data quality report: {report}")
    if problems:
        print(
            "error: point-in-time spot check failed:\n  " + "\n  ".join(problems), file=sys.stderr
        )
        return 1
    print("point-in-time spot check: ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
