"""Build a recorded canonical dataset from raw files: ``build(config_path, out_dir, ...)``.

Inputs (all named by the build config and its contract / actor files; raw paths relative to
``root``): Kalshi trades + markets (zip), 1-minute stock bars + stock manifest (zip), daily
benchmark CSVs, document summaries (JSONL) and the team's TSVs. Output: a dataset folder in the
canonical format, with ``manifest.json`` ``source: "recorded"``, coverage dates, builder version,
the build notes and ``inputs_sha256``: a sha256 over every raw and config file read (path + content
hash), so the same inputs always give the same hash.

Every table goes through :func:`harness.data.schema.write_table`, which validates it.
"""

from __future__ import annotations

import hashlib
import io
import shutil
import zipfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import pandas as pd

from harness.core.timeutils import ensure_utc
from harness.data.recorded import benchmarks, equity, kalshi, news
from harness.data.recorded.config import (
    ActorsConfig,
    BuildConfig,
    ContractsConfig,
    KalshiArchive,
    load_actors,
    load_build_config,
    load_contracts,
)
from harness.data.recorded.kalshi import RecordedDataError
from harness.data.schema import DATASET_SCHEMA_VERSION, Manifest, write_manifest, write_table

PRODUCER = "harness.data.recorded"
BUILDER_VERSION = "1.0"


@dataclass
class BuildResult:
    dataset_dir: Path
    manifest: Manifest
    config: BuildConfig
    contracts_config: ContractsConfig
    actors_config: ActorsConfig
    inputs: dict[str, str]  # path (as configured) -> sha256 of the file
    quotes: kalshi.QuoteStats
    equity: equity.EquityStats
    factors: benchmarks.FactorStats
    news: news.NewsStats
    tables: dict[str, int] = field(default_factory=dict)  # table -> rows written


class _Inputs:
    """Opens raw files and remembers each one's content hash."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.hashes: dict[str, str] = {}

    def path(self, rel: str) -> Path:
        p = self.root / rel
        if not p.is_file():
            raise RecordedDataError(f"missing input file: {p}")
        if rel not in self.hashes:
            digest = hashlib.sha256()
            with p.open("rb") as fh:
                for chunk in iter(lambda: fh.read(1 << 20), b""):
                    digest.update(chunk)
            self.hashes[rel] = digest.hexdigest()
        return p

    def read(self, rel: str) -> bytes:
        return self.path(rel).read_bytes()

    def member(self, archive: str, name: str) -> bytes:
        with zipfile.ZipFile(self.path(archive)) as zf:
            hits = [n for n in zf.namelist() if n == name or n.endswith("/" + name)]
            if len(hits) != 1:
                raise RecordedDataError(
                    f"{archive}: expected one member named {name}, found {hits}"
                )
            return zf.read(hits[0])

    def digest(self) -> str:
        lines = "".join(f"{k}\t{v}\n" for k, v in sorted(self.hashes.items()))
        return hashlib.sha256(lines.encode("utf-8")).hexdigest()


def build(
    config_path: Path,
    out_dir: Path,
    *,
    root: Path = Path("."),
    created_at: datetime,
    overwrite: bool = False,
) -> BuildResult:
    created_at = ensure_utc(created_at)
    config_path = Path(config_path)
    cfg = load_build_config(config_path)
    contracts_path = config_path.parent / cfg.contracts_file
    actors_path = config_path.parent / cfg.actors_file
    contracts_cfg = load_contracts(contracts_path)
    actors_cfg = load_actors(actors_path)

    inputs = _Inputs(Path(root))
    for p in (config_path, contracts_path, actors_path):  # config files count as inputs too
        inputs.hashes[f"config/{p.name}"] = hashlib.sha256(p.read_bytes()).hexdigest()

    # Markets.
    archives = (
        cfg.kalshi.archives
        if cfg.kalshi is not None
        else [
            KalshiArchive(
                archive=contracts_cfg.raw_archive,
                trades_member=contracts_cfg.trades_member,
                markets_member=contracts_cfg.markets_member,
            )
        ]
    )
    all_markets = [
        kalshi.parse_markets(inputs.member(a.archive, a.markets_member)) for a in archives
    ]
    for a, m in zip(archives[1:], all_markets[1:], strict=True):
        if m != all_markets[0]:
            raise RecordedDataError(f"{a.archive}: markets differ from {archives[0].archive}")
    markets = all_markets[0]
    trades = kalshi.join_trades(
        [
            (a.archive, kalshi.read_trades(inputs.member(a.archive, a.trades_member)))
            for a in archives
        ]
    )
    folders = cfg.kalshi.folders if cfg.kalshi is not None else []
    if folders:  # further contracts: other tickers, any time window
        markets = kalshi.merge_markets(
            [markets]
            + [kalshi.parse_markets(inputs.read(f"{f.folder}/{f.markets_file}")) for f in folders]
        )
        trades = kalshi.add_trades(
            trades,
            [
                (f.folder, kalshi.read_trades(inputs.read(f"{f.folder}/{f.trades_file}")))
                for f in folders
            ],
        )
    if cfg.kalshi is not None and cfg.kalshi.opens_at == "first_trade":
        contracts_cfg = kalshi.opens_at_from_trades(contracts_cfg, trades)
    contracts_df = kalshi.contracts_table(contracts_cfg, markets)
    quotes_df, quote_stats = kalshi.quotes_table(contracts_cfg, trades)

    # Prices and companies.
    eq = cfg.equity
    minutes = equity.read_minutes(inputs.member(eq.archive, eq.bars_member))
    bars_df, equity_stats = equity.daily_bars(minutes, eq)
    stock_manifest = pd.read_csv(
        io.BytesIO(inputs.member(eq.archive, eq.manifest_member)), dtype=str
    )
    companies = equity.company_entities(stock_manifest, eq, sorted(bars_df["ticker"].unique()))

    # Factors.
    bm = cfg.benchmarks
    files = {
        f: benchmarks.read_benchmarks(inputs.read(f"{bm.folder}/{f}"))
        for f in sorted({x.file for x in bm.factors})
    }
    factors_df, factor_stats = benchmarks.factor_returns(files, bm)

    # Documents and actors.
    nw = cfg.news
    docs_raw = [
        row
        for f in (nw.documents_file, *nw.extra_documents_files)
        for row in news.read_jsonl(inputs.read(f"{nw.folder}/{f}"))
    ]
    tsv_names = {x.file for x in nw.time_shifts} | {x.file for x in nw.time_checks}
    tsv_names |= {x.file for x in actors_cfg.tag_sources}
    tsvs = {f: news.read_tsv(inputs.read(f"{nw.folder}/{f}")) for f in sorted(tsv_names)}
    docs_df, news_stats = news.documents_table(docs_raw, tsvs, nw, actors_cfg)
    entities_df = pd.concat([companies, news.actor_entities(actors_cfg)], ignore_index=True)

    tables = {
        "contracts": contracts_df,
        "quotes": quotes_df,
        "bars": bars_df,
        "factors": factors_df,
        "entities": entities_df,
        "documents": docs_df,
    }
    stamps = [
        contracts_df["opens_at"].min(),
        contracts_df["resolved_at"].max(),
        quotes_df["ts"].min(),
        quotes_df["ts"].max(),
        bars_df["ts"].min(),
        bars_df["ts"].max(),
        factors_df["ts"].min(),
        factors_df["ts"].max(),
        docs_df["published_at"].min(),
        docs_df["published_at"].max(),
    ]
    stamps = [pd.Timestamp(s) for s in stamps if pd.notna(s)]
    manifest = Manifest(
        dataset_id=cfg.dataset_id,
        schema_version=DATASET_SCHEMA_VERSION,
        source="recorded",
        created_at=created_at,
        coverage_start=min(stamps).to_pydatetime(),
        coverage_end=max(stamps).to_pydatetime(),
        producer=PRODUCER,
        producer_version=BUILDER_VERSION,
        inputs_sha256=inputs.digest(),
        notes=list(cfg.notes),
    )

    out_dir = Path(out_dir)
    if out_dir.exists():
        if not overwrite:
            raise FileExistsError(f"{out_dir} exists (pass overwrite=True to replace it)")
        shutil.rmtree(out_dir)
    for name, df in tables.items():
        write_table(out_dir, name, df)
    write_manifest(out_dir, manifest)

    return BuildResult(
        dataset_dir=out_dir,
        manifest=manifest,
        config=cfg,
        contracts_config=contracts_cfg,
        actors_config=actors_cfg,
        inputs=dict(sorted(inputs.hashes.items())),
        quotes=quote_stats,
        equity=equity_stats,
        factors=factor_stats,
        news=news_stats,
        tables={k: len(v) for k, v in tables.items()},
    )
