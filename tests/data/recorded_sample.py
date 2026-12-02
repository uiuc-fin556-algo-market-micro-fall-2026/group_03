"""Build the raw-sample recorded dataset (``tests/fixtures/raw_samples/``) into a temp folder.

The raw samples are tiny and made up. They are copied to ``root``, and ``kalshi/`` and ``equity/``
are zipped with a top folder the way the real downloads come; then the builder runs on them.
"""

from __future__ import annotations

import shutil
import zipfile
from datetime import UTC, datetime
from pathlib import Path

from harness.data.recorded.build import BuildResult, build

RAW_SAMPLES = Path(__file__).resolve().parents[1] / "fixtures" / "raw_samples"
CREATED_AT = datetime(2026, 12, 2, tzinfo=UTC)


def make_root(root: Path) -> Path:
    """Copy the samples to ``root`` and zip the archive sources; return the build config path."""
    for sub in ("benchmarks", "news", "config"):
        shutil.copytree(RAW_SAMPLES / sub, root / sub)
    for name in ("kalshi", "equity"):
        with zipfile.ZipFile(root / f"{name}.zip", "w") as zf:
            for p in sorted((RAW_SAMPLES / name).iterdir()):
                zf.write(p, f"sample_{name}/{p.name}")
    return root / "config" / "build.yaml"


def build_sample(root: Path) -> BuildResult:
    config = make_root(root)
    return build(config, root / "dataset", root=root, created_at=CREATED_AT)
