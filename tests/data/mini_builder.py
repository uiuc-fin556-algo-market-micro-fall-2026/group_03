"""A tiny hand-built canonical dataset for the data-layer tests (session 1b).

TEMPORARY: in session 1c the synthetic generator's ``--config mini`` output becomes the
committed fixture ``tests/fixtures/mini_dataset/`` and this builder is deleted. It writes
through the same ``harness.data.schema`` helpers that the generator will use. Values are
plain formulas (no randomness), so the dataset is identical on every build.

Contents (2026-11-02 00:00 → 2026-11-04 21:00 UTC):
- 4 contracts, 6 (contract, venue) rows: one resolves "yes", one resolves "no" with a different
  public time on each venue, one never resolves, one opens late.
- hourly quotes per (contract, venue), with some missing bid/ask and zero-volume rows.
- hourly bars for 2 tickers and 2 factors during 13:30–19:30 UTC on the three weekdays.
- 4 entities, 8 documents, and a sealed folder that the adapter must never read.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pandas as pd

from harness.data.schema import (
    DATASET_SCHEMA_VERSION,
    Manifest,
    write_manifest,
    write_table,
)

START = datetime(2026, 11, 2, 0, 0, tzinfo=UTC)
END = datetime(2026, 11, 4, 21, 0, tzinfo=UTC)
SEALED_DIR = "truth"  # the generator's sealed ground-truth folder (phase-1.md §1c)


def at(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 11, day, hour, minute, tzinfo=UTC)


@dataclass(frozen=True)
class ContractRow:
    contract_id: str
    venue: str
    title: str
    outcome_label: str
    opens_at: datetime
    resolves_at: datetime
    resolved_at: datetime | None
    resolution: str | None
    phase: float  # shifts the quote curve


CONTRACTS = [
    ContractRow("C_ALPHA", "V1", "Alpha outcome", "alpha", START, at(4, 0), at(4, 6), "yes", 0.0),
    ContractRow("C_ALPHA", "V2", "Alpha outcome", "alpha", START, at(4, 0), at(4, 6), "yes", 0.3),
    ContractRow("C_BETA", "V1", "Beta outcome", "beta", at(2, 12), at(4, 0), at(4, 6), "no", 1.0),
    ContractRow(
        "C_BETA", "V2", "Beta outcome", "beta", at(2, 12), at(4, 0), at(4, 7, 30), "no", 1.3
    ),
    ContractRow("C_GAMMA", "V1", "Gamma outcome", "gamma", START, at(30, 0), None, None, 2.0),
    ContractRow(
        "C_DELTA", "V2", "Delta outcome late", "delta", at(3, 18), at(30, 0), None, None, 3.0
    ),
]

TICKERS = ["TKR_A", "TKR_B"]
FACTOR_IDS = ["F_MKT", "F_RATES"]
BAR_DAYS = [2, 3, 4]  # Mon–Wed
BAR_OFFSETS = [timedelta(hours=13, minutes=30) + timedelta(hours=k) for k in range(7)]


@dataclass(frozen=True)
class DocRow:
    doc_id: str
    published_at: datetime
    source_type: str
    actor_ids: list[str]
    title: str
    text: str


DOCUMENTS = [
    DocRow("D01", at(2, 1), "news", ["ACT_1"], "Alpha early", "Alpha looks likely. Alpha again."),
    DocRow("D02", at(2, 12), "statement", ["ACT_2"], "Beta opens", "Beta market opens today."),
    DocRow("D03", at(2, 14), "news", [], "Pricing note", "Company A pricing update, alpha."),
    DocRow("D04", at(3, 9), "platform", ["ACT_1"], "Platform", "Our platform on beta and gamma."),
    DocRow("D05", at(3, 18), "news", ["ACT_2"], "Delta listed", "A delta contract is listed."),
    DocRow("D06", at(4, 6), "news", [], "Resolved", "Alpha resolved yes, beta resolved no."),
    DocRow("D07", at(4, 6, 1), "statement", ["ACT_1"], "Reaction", "Alpha alpha alpha result."),
    DocRow("D08", END, "news", [], "Closing", "End of coverage note on gamma."),
]


@dataclass(frozen=True)
class MiniSpec:
    """What the tests may know about the mini dataset without reading it."""

    root: Path
    contracts: list[ContractRow] = field(default_factory=lambda: list(CONTRACTS))
    tickers: list[str] = field(default_factory=lambda: list(TICKERS))
    factor_ids: list[str] = field(default_factory=lambda: list(FACTOR_IDS))

    @property
    def sealed_dir(self) -> Path:
        return self.root / SEALED_DIR


def boundaries() -> list[datetime]:
    """Timestamps where visibility changes: the best places to probe for off-by-one leaks."""
    out = {START, END}
    for c in CONTRACTS:
        out.add(c.opens_at)
        if c.resolved_at is not None:
            out.add(c.resolved_at)
    out.update(d.published_at for d in DOCUMENTS)
    out.update(bar_times())
    return sorted(out)


def quote_value(c: ContractRow, k: int) -> float:
    return round(0.5 + 0.3 * math.sin(k / 5.0 + c.phase), 6)


def _quotes() -> pd.DataFrame:
    rows = []
    for c in CONTRACTS:
        last_ts = min(c.resolved_at or END, END)
        k = 0
        t = c.opens_at
        while t <= last_ts:
            p = quote_value(c, k)
            thin = k % 11 == 5
            rows.append(
                {
                    "ts": t,
                    "venue": c.venue,
                    "contract_id": c.contract_id,
                    "bid": None if thin else round(max(p - 0.01, 0.0), 6),
                    "ask": None if thin else round(min(p + 0.01, 1.0), 6),
                    "last": p,
                    "volume": 0.0 if thin else float(100 + 10 * (k % 7)),
                }
            )
            k += 1
            t += timedelta(hours=1)
    return _utc_frame(rows, ["ts"])


def bar_times() -> list[datetime]:
    return [at(d, 0) + off for d in BAR_DAYS for off in BAR_OFFSETS]


def bar_close(ticker_index: int, k: int) -> float:
    return round(100.0 + 10 * ticker_index + math.sin(k / 3.0 + ticker_index), 6)


def _bars() -> pd.DataFrame:
    rows = []
    for i, ticker in enumerate(TICKERS):
        prev = bar_close(i, 0)
        for k, t in enumerate(bar_times()):
            close = bar_close(i, k)
            rows.append(
                {
                    "ts": t,
                    "ticker": ticker,
                    "open": prev,
                    "high": round(max(prev, close) + 0.2, 6),
                    "low": round(min(prev, close) - 0.2, 6),
                    "close": close,
                    "volume": float(1000 + k),
                }
            )
            prev = close
    return _utc_frame(rows, ["ts"])


def _factors() -> pd.DataFrame:
    rows = [
        {"ts": t, "factor_id": f, "value_return": round(0.001 * math.sin(k + j), 9)}
        for k, t in enumerate(bar_times())
        for j, f in enumerate(FACTOR_IDS)
    ]
    return _utc_frame(rows, ["ts"])


def _contracts() -> pd.DataFrame:
    rows = [
        {
            "contract_id": c.contract_id,
            "venue": c.venue,
            "title": c.title,
            "outcome_label": c.outcome_label,
            "opens_at": c.opens_at,
            "resolves_at": c.resolves_at,
            "resolved_at": c.resolved_at,
            "resolution": c.resolution,
        }
        for c in CONTRACTS
    ]
    return _utc_frame(rows, ["opens_at", "resolves_at", "resolved_at"])


def _entities() -> pd.DataFrame:
    rows = [
        ("CO_A", "company", "Company A", {"ticker": "TKR_A", "sector": "alpha_sector"}),
        ("CO_B", "company", "Company B", {"ticker": "TKR_B", "sector": "beta_sector"}),
        ("ACT_1", "actor", "Actor One", {"linked": ["C_ALPHA"]}),
        ("ACT_2", "actor", "Actor Two", {"linked": ["C_BETA"]}),
    ]
    return pd.DataFrame(
        [
            {"entity_id": e, "kind": k, "name": n, "attributes_json": json.dumps(a, sort_keys=True)}
            for e, k, n, a in rows
        ]
    )


def _documents() -> pd.DataFrame:
    rows = [
        {
            "doc_id": d.doc_id,
            "published_at": d.published_at,
            "source_type": d.source_type,
            "source_url": f"synthetic://news/{d.doc_id}",
            "actor_ids": list(d.actor_ids),
            "title": d.title,
            "text": d.text,
        }
        for d in DOCUMENTS
    ]
    return _utc_frame(rows, ["published_at"])


def _utc_frame(rows: list[dict[str, object]], ts_cols: list[str]) -> pd.DataFrame:
    df = pd.DataFrame(rows)
    for col in ts_cols:
        df[col] = pd.to_datetime(df[col], utc=True).astype("datetime64[us, UTC]")
    return df


def build(root: Path) -> MiniSpec:
    """Write the mini dataset to ``root`` (which must not exist yet or be empty)."""
    root.mkdir(parents=True, exist_ok=True)
    write_manifest(
        root,
        Manifest(
            dataset_id="mini_1b",
            schema_version=DATASET_SCHEMA_VERSION,
            source="synthetic",
            created_at=START,
            coverage_start=START,
            coverage_end=END,
            producer="tests.data.mini_builder",
            producer_version="1",
            seed=0,
        ),
    )
    write_table(root, "contracts", _contracts())
    write_table(root, "quotes", _quotes())
    write_table(root, "bars", _bars())
    write_table(root, "factors", _factors())
    write_table(root, "entities", _entities())
    write_table(root, "documents", _documents())
    sealed = root / SEALED_DIR
    sealed.mkdir()
    (sealed / "truth.json").write_text(json.dumps({"sealed": True, "seed": 0}) + "\n")
    _bars().head(3).to_parquet(sealed / "latent.parquet")
    return MiniSpec(root=root)
