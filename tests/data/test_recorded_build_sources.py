"""Recorded builder with several Kalshi archives and document files (phase 7c v2). Made-up data."""

from __future__ import annotations

import json
import sys
import zipfile
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from recorded_sample import CREATED_AT, RAW_SAMPLES, make_root  # noqa: E402

from harness.data.recorded.build import build  # noqa: E402
from harness.data.recorded.kalshi import RecordedDataError  # noqa: E402

HEADER = "ts_utc,ticker,yes_price,no_price,size,taker_side,is_block_trade,trade_id\n"
EARLY = [
    "2026-11-01 10:00:05.000000+00:00,FAKEC-2026-B,0.45,0.55,3.0,no,False,e01\n",
    "2026-11-01 10:00:20.000000+00:00,FAKEC-2026-A,0.55,0.45,2.0,yes,False,e02\n",
    "2026-11-01 15:30:00.000000+00:00,FAKEC-2026-A,0.57,0.43,1.0,yes,False,e03\n",
]


def _setup(
    root: Path,
    *,
    early: list[str] = EARLY,
    markets: bytes | None = None,
    extra_doc_id: str = "doc_x",
) -> Path:
    config = make_root(root)
    with zipfile.ZipFile(root / "kalshi_early.zip", "w") as zf:
        zf.writestr("early/trades_all.csv", HEADER + "".join(early))
        zf.writestr(
            "early/markets.json", markets or (RAW_SAMPLES / "kalshi" / "markets.json").read_bytes()
        )
    first = json.loads(
        (RAW_SAMPLES / "news" / "documents_summaries.jsonl").read_text().splitlines()[0]
    )
    first.update(doc_id=extra_doc_id, source_url="https://example.org/extra", title="Extra")
    (root / "news" / "extra.jsonl").write_text(json.dumps(first) + "\n")
    text = config.read_text().replace(
        "  documents_file: documents_summaries.jsonl\n",
        "  documents_file: documents_summaries.jsonl\n  extra_documents_files: [extra.jsonl]\n",
    )
    text += "kalshi:\n  opens_at: first_trade\n  archives:\n" + "".join(
        f"    - {{archive: {a}, trades_member: trades_all.csv, markets_member: markets.json}}\n"
        for a in ("kalshi_early.zip", "kalshi.zip")
    )
    config.write_text(text)
    return config


def test_two_archives_join_in_time_order(tmp_path: Path) -> None:
    result = build(_setup(tmp_path), tmp_path / "out", root=tmp_path, created_at=CREATED_AT)
    quotes = pd.read_parquet(tmp_path / "out" / "markets" / "quotes.parquet")
    assert quotes["ts"].min() == pd.Timestamp("2026-11-01 10:01", tz="UTC")  # bucket end
    a = quotes[quotes["contract_id"] == "CHAMBER_A"]
    assert len(a[a["ts"] < pd.Timestamp("2026-11-02", tz="UTC")]) == 2
    contracts = pd.read_parquet(tmp_path / "out" / "markets" / "contracts.parquet")
    # first trade of the event (either side), across both archives
    assert set(contracts["opens_at"]) == {pd.Timestamp("2026-11-01 10:00:05", tz="UTC")}
    assert "kalshi_early.zip" in result.inputs and "kalshi.zip" in result.inputs
    docs = [
        json.loads(x)
        for x in (tmp_path / "out" / "text" / "documents.jsonl").read_text().splitlines()
    ]
    assert "doc_x" in {d["doc_id"] for d in docs}
    assert "news/extra.jsonl" in result.inputs


def test_overlapping_archives_are_refused(tmp_path: Path) -> None:
    late = EARLY + ["2026-11-02 00:00:20.000000+00:00,FAKEC-2026-A,0.6,0.4,1.0,yes,False,e04\n"]
    with pytest.raises(RecordedDataError, match="not before"):
        build(_setup(tmp_path, early=late), tmp_path / "out", root=tmp_path, created_at=CREATED_AT)


def test_a_repeated_trade_id_is_refused(tmp_path: Path) -> None:
    dup = [*EARLY[:2], EARLY[2].replace(",e03", ",t01")]
    with pytest.raises(RecordedDataError, match="trade_id repeated"):
        build(_setup(tmp_path, early=dup), tmp_path / "out", root=tmp_path, created_at=CREATED_AT)


def test_archives_with_different_markets_are_refused(tmp_path: Path) -> None:
    markets = json.loads((RAW_SAMPLES / "kalshi" / "markets.json").read_text())
    other = json.dumps(markets).replace("Team A", "Team Z").encode()
    with pytest.raises(RecordedDataError, match="markets differ"):
        build(
            _setup(tmp_path, markets=other), tmp_path / "out", root=tmp_path, created_at=CREATED_AT
        )


def test_a_doc_id_in_two_files_is_refused(tmp_path: Path) -> None:
    first = json.loads(
        (RAW_SAMPLES / "news" / "documents_summaries.jsonl").read_text().splitlines()[0]
    )
    with pytest.raises(RecordedDataError, match="duplicate doc_id"):
        build(
            _setup(tmp_path, extra_doc_id=first["doc_id"]),
            tmp_path / "out",
            root=tmp_path,
            created_at=CREATED_AT,
        )


def test_without_first_trade_the_contracts_file_opens_at_still_holds(tmp_path: Path) -> None:
    config = _setup(tmp_path)
    config.write_text(
        config.read_text().replace("opens_at: first_trade", "opens_at: contracts_file")
    )
    with pytest.raises(RecordedDataError, match="before opens_at"):
        build(config, tmp_path / "out", root=tmp_path, created_at=CREATED_AT)
