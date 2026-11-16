"""The committed mini dataset that the data-layer tests run on.

``tests/fixtures/mini_dataset/`` is the output of
``scripts/generate_synthetic.py --config mini`` (``tests/synthetic/test_fixture.py`` checks that
it still matches the generator byte for byte). Tests derive their expectations from its canonical
tables, read here directly through ``harness.data.schema``; they never read its sealed folder.
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import pandas as pd

from harness.data.schema import read_manifest, read_table

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "mini_dataset"
SEALED_DIR = "truth"  # the generator's sealed ground-truth folder (phase-1.md §1c)


@dataclass(frozen=True)
class MiniSpec:
    """What the tests know about a copy of the mini dataset: its root and its public tables."""

    root: Path
    start: datetime
    end: datetime
    contracts: pd.DataFrame
    quotes: pd.DataFrame
    bars: pd.DataFrame
    factors: pd.DataFrame
    entities: pd.DataFrame
    documents: pd.DataFrame

    @property
    def sealed_dir(self) -> Path:
        return self.root / SEALED_DIR

    @property
    def tickers(self) -> list[str]:
        return sorted(self.bars["ticker"].unique())

    @property
    def factor_ids(self) -> list[str]:
        return sorted(self.factors["factor_id"].unique())

    @property
    def actor_ids(self) -> list[str]:
        return sorted(self.entities.loc[self.entities["kind"] == "actor", "entity_id"])

    @property
    def company_ids(self) -> list[str]:
        return sorted(self.entities.loc[self.entities["kind"] == "company", "entity_id"])

    @property
    def bar_times(self) -> list[datetime]:
        return [t.to_pydatetime() for t in sorted(self.bars["ts"].unique())]

    def closes(self, ticker: str) -> list[float]:
        b = self.bars[self.bars["ticker"] == ticker].sort_values("ts")
        return [float(x) for x in b["close"]]


def load(root: Path = FIXTURE) -> MiniSpec:
    m = read_manifest(root)
    tables = {n: read_table(root, n).to_pandas() for n in ("contracts", "quotes", "bars")}
    tables |= {n: read_table(root, n).to_pandas() for n in ("factors", "entities", "documents")}
    return MiniSpec(root=root, start=m.coverage_start, end=m.coverage_end, **tables)


def copy_to(dest: Path) -> MiniSpec:
    """A writable copy of the fixture (with its sealed folder) at ``dest``."""
    shutil.copytree(FIXTURE, dest)
    return load(dest)


def boundaries(spec: MiniSpec) -> list[datetime]:
    """Timestamps where visibility changes: the best places to probe for off-by-one leaks."""
    out = {spec.start, spec.end}
    for col in ("opens_at", "resolved_at"):
        out.update(t.to_pydatetime() for t in spec.contracts[col].dropna())
    out.update(t.to_pydatetime() for t in spec.documents["published_at"])
    out.update(spec.bar_times)
    return sorted(out)


MINI = load()  # the committed fixture, read once at import (hypothesis strategies need its times)
START, END = MINI.start, MINI.end
