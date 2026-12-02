"""The recorded-data builder on the raw samples (phase 7b): exact tables and point-in-time rules."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd
import pytest
from recorded_sample import CREATED_AT, build_sample, make_root

from harness.data.filestore import FileStoreAdapter
from harness.data.recorded.build import build
from harness.data.recorded.kalshi import RecordedDataError
from harness.data.schema import read_manifest, read_table


def T(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=UTC)


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory):  # type: ignore[no-untyped-def]
    return build_sample(tmp_path_factory.mktemp("raw"))


def table(result, name: str) -> pd.DataFrame:  # type: ignore[no-untyped-def]
    return read_table(result.dataset_dir, name).to_pandas()


# ------------------------------------------------------------------ manifest


def test_manifest_is_recorded_with_hash_notes_and_coverage(built) -> None:  # type: ignore[no-untyped-def]
    m = read_manifest(built.dataset_dir)
    assert m.source == "recorded" and m.seed is None
    assert m.schema_version == "1.1"
    assert m.producer == "harness.data.recorded" and m.producer_version == "1.0"
    assert m.created_at == CREATED_AT
    assert m.notes == ["Raw-sample test dataset."]
    assert m.inputs_sha256 is not None and len(m.inputs_sha256) == 64
    assert m.coverage_start == T("2026-11-02 00:00:10")  # contract opens_at
    assert m.coverage_end == T("2026-11-05 10:00:00")  # last document


def test_inputs_hash_covers_raw_and_config_files(built) -> None:  # type: ignore[no-untyped-def]
    assert set(built.inputs) == {
        "config/build.yaml",
        "config/contracts.yaml",
        "config/actors.yaml",
        "kalshi.zip",
        "equity.zip",
        "benchmarks/benchmarks_daily.csv",
        "benchmarks/rates_vol_daily.csv",
        "news/documents_summaries.jsonl",
        "news/tags.tsv",
        "news/checks.tsv",
    }


def test_same_inputs_same_dataset(built, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    again = build_sample(tmp_path)
    assert again.manifest == built.manifest
    for name in ("contracts", "quotes", "bars", "factors", "entities", "documents"):
        assert table(again, name).equals(table(built, name)), name


def test_changed_input_changes_the_hash(tmp_path: Path, built) -> None:  # type: ignore[no-untyped-def]
    config = make_root(tmp_path)
    news = tmp_path / "news" / "checks.tsv"
    news.write_text(news.read_text() + "https://example.org/zz\t2026-11-02T00:00:00Z\t\tx\n")
    other = build(config, tmp_path / "dataset", root=tmp_path, created_at=CREATED_AT)
    assert other.manifest.inputs_sha256 != built.manifest.inputs_sha256


def test_refuses_to_overwrite_unless_asked(tmp_path: Path) -> None:
    build_sample(tmp_path)
    config = tmp_path / "config" / "build.yaml"
    with pytest.raises(FileExistsError):
        build(config, tmp_path / "dataset", root=tmp_path, created_at=CREATED_AT)
    build(config, tmp_path / "dataset", root=tmp_path, created_at=CREATED_AT, overwrite=True)


def test_dataset_loads_through_the_filestore(built) -> None:  # type: ignore[no-untyped-def]
    src = FileStoreAdapter(built.dataset_dir)
    assert src.manifest.dataset_id == "raw_sample_v1"


# ------------------------------------------------------------------ markets


def test_contracts_come_from_the_mapping(built) -> None:  # type: ignore[no-untyped-def]
    c = table(built, "contracts").set_index("contract_id")
    assert list(c.index) == ["CHAMBER_A", "CHAMBER_B"]
    assert (c["venue"] == "kalshi").all()
    assert c.loc["CHAMBER_A", "opens_at"] == T("2026-11-02 00:00:10")
    assert c.loc["CHAMBER_A", "resolves_at"] == T("2026-11-04 05:00:00")
    assert c.loc["CHAMBER_A", "resolved_at"] == T("2026-11-04 05:00:00")
    assert c.loc["CHAMBER_A", "resolution"] == "yes" and c.loc["CHAMBER_B", "resolution"] == "no"


def test_quotes_are_minute_buckets_stamped_at_the_end(built) -> None:  # type: ignore[no-untyped-def]
    q = table(built, "quotes")
    a = q[q["contract_id"] == "CHAMBER_A"].reset_index(drop=True)
    assert [t.isoformat() for t in a["ts"]] == [
        "2026-11-02T00:01:00+00:00",  # two trades: last 0.62, volume 15
        "2026-11-02T00:02:00+00:00",  # a trade at exactly 00:02:00: the bucket ending then
        "2026-11-02T14:06:00+00:00",  # a block trade last: last stays the non-block 0.65
        "2026-11-03T01:11:00+00:00",  # block trade only: no last, volume counted
        "2026-11-03T20:01:00+00:00",
        "2026-11-04T05:00:00+00:00",
    ]
    assert a["last"].tolist()[:3] == [0.62, 0.63, 0.65]
    assert pd.isna(a["last"][3])
    assert a["volume"].tolist() == [15.0, 1.0, 103.0, 50.0, 4.0, 20.0]
    assert q["bid"].isna().all() and q["ask"].isna().all()


def test_quote_stats(built) -> None:  # type: ignore[no-untyped-def]
    s = built.quotes
    assert (s.trades, s.block_trades, s.unmapped_trades) == (11, 2, 1)
    assert (s.buckets, s.block_only_buckets) == (9, 1)
    assert s.per_contract_trades == {"CHAMBER_A": 8, "CHAMBER_B": 3}


def test_no_quote_is_stamped_before_its_trade() -> None:
    from recorded_sample import RAW_SAMPLES

    from harness.data.recorded.config import load_contracts
    from harness.data.recorded.kalshi import quotes_table, read_trades

    trades = read_trades((RAW_SAMPLES / "kalshi" / "trades_all.csv").read_bytes())
    cfg = load_contracts(RAW_SAMPLES / "config" / "contracts.yaml")
    q, _ = quotes_table(cfg, trades)
    for _, row in q.iterrows():
        tick = {c.contract_id: c.ticker for c in cfg.contracts}[row["contract_id"]]
        in_bucket = trades[
            (trades["ticker"] == tick)
            & (trades["ts_utc"] > row["ts"] - pd.Timedelta(minutes=1))
            & (trades["ts_utc"] <= row["ts"])
        ]
        assert len(in_bucket) and (in_bucket["ts_utc"] <= row["ts"]).all()


def test_resolution_hidden_before_close(built) -> None:  # type: ignore[no-untyped-def]
    src = FileStoreAdapter(built.dataset_dir)
    before = {c.contract_id: c for c in src.markets.list_contracts(as_of=T("2026-11-04 04:59:59"))}
    assert before["CHAMBER_A"].resolution is None and before["CHAMBER_A"].resolved_at is None
    after = {c.contract_id: c for c in src.markets.list_contracts(as_of=T("2026-11-04 05:00:00"))}
    assert after["CHAMBER_A"].resolution == "yes"
    assert src.markets.list_contracts(as_of=T("2026-11-02 00:00:09")) == []


def test_mapping_must_agree_with_markets_json(tmp_path: Path) -> None:
    config = make_root(tmp_path)
    contracts = tmp_path / "config" / "contracts.yaml"
    contracts.write_text(contracts.read_text().replace('resolution: "yes"', 'resolution: "no"', 1))
    with pytest.raises(RecordedDataError, match="result"):
        build(config, tmp_path / "dataset", root=tmp_path, created_at=CREATED_AT)


def test_trade_before_opens_at_is_refused(tmp_path: Path) -> None:
    config = make_root(tmp_path)
    contracts = tmp_path / "config" / "contracts.yaml"
    contracts.write_text(
        contracts.read_text().replace("2026-11-02T00:00:10Z", "2026-11-02T00:00:20Z")
    )
    with pytest.raises(RecordedDataError, match="before opens_at"):
        build(config, tmp_path / "dataset", root=tmp_path, created_at=CREATED_AT)


# ------------------------------------------------------------------ prices and factors


def test_daily_bars_from_regular_minutes(built) -> None:  # type: ignore[no-untyped-def]
    b = table(built, "bars")
    aaa = b[b["ticker"] == "AAA"].reset_index(drop=True)
    assert [t.isoformat() for t in aaa["ts"]] == [
        "2026-11-02T21:00:00+00:00",  # 16:00 New York, standard time
        "2026-11-03T21:00:00+00:00",
        "2026-11-04T21:00:00+00:00",
    ]
    first = aaa.iloc[0]  # the 16:00 minute (price 999) is outside the session and excluded
    assert (first["open"], first["high"], first["low"], first["close"]) == (
        102.0,
        107.0,
        99.0,
        102.0,
    )
    assert first["volume"] == 3500.0
    assert built.equity.minutes_outside_session == 6
    assert built.equity.short_days["AAA"] == {"2026-11-02": 3, "2026-11-03": 3, "2026-11-04": 3}


def test_factors_are_daily_price_returns_at_each_close(built) -> None:  # type: ignore[no-untyped-def]
    f = table(built, "factors")
    mkt = f[f["factor_id"] == "MKT"].reset_index(drop=True)
    assert [t.isoformat() for t in mkt["ts"]] == [
        "2026-11-02T21:00:00+00:00",
        "2026-11-03T21:00:00+00:00",
        "2026-11-04T21:00:00+00:00",
    ]
    assert mkt["value_return"].round(10).tolist() == [0.02, -0.02, 0.01]
    vol = f[f["factor_id"] == "VOL"].reset_index(drop=True)
    assert vol["ts"].iloc[0].isoformat() == "2026-11-02T21:15:00+00:00"  # its own close
    assert vol["value_return"].round(10).tolist() == [0.1, 0.0, -0.1]  # 11-01 row dropped first
    assert built.factors.dropped == ["^VIX 2026-11-01: a closed day that has a row"]


# ------------------------------------------------------------------ entities and documents


def test_company_entities_hold_facts_not_design_labels(built) -> None:  # type: ignore[no-untyped-def]
    e = table(built, "entities").set_index("entity_id")
    assert e.loc["CO_AAA", "kind"] == "company" and e.loc["CO_AAA", "name"] == "Alpha Widgets"
    attrs = json.loads(e.loc["CO_BBB", "attributes_json"])
    assert attrs == {"ticker": "BBB", "category": "Gadgets", "subcategory": "Big gadgets"}
    blob = " ".join(e["attributes_json"]).lower()
    assert "comparison" not in blob and "design note" not in blob and "added" not in blob


def test_actor_entities(built) -> None:  # type: ignore[no-untyped-def]
    e = table(built, "entities")
    actors = e[e["kind"] == "actor"].set_index("entity_id")
    assert sorted(actors.index) == [
        "act_alex_roe",
        "act_group_x",
        "act_group_y",
        "act_pat_doe",
        "act_quinn_lead",
    ]
    assert json.loads(actors.loc["act_pat_doe", "attributes_json"]) == {
        "group": "Y",
        "role": "contender",
    }


def test_documents_times_and_tags(built) -> None:  # type: ignore[no-untyped-def]
    d = table(built, "documents").set_index("doc_id")
    assert d.loc["doc_s1", "published_at"] == T("2026-11-02 15:00:00")
    # Date-only: the end of that day in Pacific/Honolulu (UTC-10), so 09:59:59.999999 UTC next day.
    assert d.loc["doc_s2", "published_at"] == T("2026-11-04 09:59:59.999999")
    # Flagged "EST recorded as EDT": shifted one hour later.
    assert d.loc["doc_s3", "published_at"] == T("2026-11-03 13:00:00")
    assert list(d.loc["doc_s1", "actor_ids"]) == ["act_group_y", "act_pat_doe"]
    assert list(d.loc["doc_s2", "actor_ids"]) == []
    assert list(d.loc["doc_s3", "actor_ids"]) == [
        "act_alex_roe",
        "act_group_x",
        "act_group_y",
        "act_pat_doe",
    ]
    assert list(d.loc["doc_s4", "actor_ids"]) == ["act_quinn_lead"]  # "Quinn's"; not "Quinnton"
    assert list(d.loc["doc_s5", "actor_ids"]) == []
    assert d.loc["doc_s1", "text"].startswith("[Summary written for tests]")


def test_news_stats(built) -> None:  # type: ignore[no-untyped-def]
    s = built.news
    assert s.documents == 5 and s.untagged == 2 and s.tagged_by_source == 2
    assert s.shifted == ["doc_s3"] and s.date_only == ["doc_s2"]
    assert s.per_actor["act_pat_doe"] == 2 and s.per_actor["act_group_x"] == 1


def test_documents_after_as_of_are_invisible(built) -> None:  # type: ignore[no-untyped-def]
    src = FileStoreAdapter(built.dataset_dir)
    assert src.text.get("doc_s3", as_of=T("2026-11-03 12:59:59")) is None
    assert src.text.get("doc_s3", as_of=T("2026-11-03 13:00:00")) is not None
    assert src.text.get("doc_s2", as_of=T("2026-11-04 09:59:59")) is None


def test_document_earlier_than_the_teams_record_is_refused(tmp_path: Path) -> None:
    config = make_root(tmp_path)
    checks = tmp_path / "news" / "checks.tsv"
    checks.write_text(
        checks.read_text().replace("2026-11-02T10:00:00-05:00", "2026-11-02T11:00:00-05:00")
    )
    with pytest.raises(RecordedDataError, match="earlier than the team"):
        build(config, tmp_path / "dataset", root=tmp_path, created_at=CREATED_AT)


def test_unknown_name_in_a_tag_source_is_refused(tmp_path: Path) -> None:
    config = make_root(tmp_path)
    tags = tmp_path / "news" / "tags.tsv"
    tags.write_text(tags.read_text().replace("Alex Roe (X", "Alexa Roe (X"))
    with pytest.raises(RecordedDataError, match="not an actor"):
        build(config, tmp_path / "dataset", root=tmp_path, created_at=CREATED_AT)
