"""7c v3 builder additions: a markets file keyed by ticker (no results), a folder of further
contracts whose trades overlap in time, unresolved contracts, and lenient tag sources."""

from __future__ import annotations

import json

import pandas as pd
import pytest

from harness.data.recorded.config import ActorsConfig, ContractsConfig, ContractSpec, NewsConfig
from harness.data.recorded.kalshi import (
    RecordedDataError,
    add_trades,
    contracts_table,
    merge_markets,
    parse_markets,
    quotes_table,
)
from harness.data.recorded.news import documents_table

KEYED = {
    "EVT-26-D": {
        "event": "EVT-26",
        "event_title": "Who wins?",
        "outcome": "Candidate A",
        "rules": "If  A wins, then Yes.",
        "open_time": "2025-01-01T00:00:00Z",
        "close_time": "2026-11-04T04:20:15Z",
    }
}


def spec(**over: object) -> ContractSpec:
    base: dict[str, object] = {
        "contract_id": "C_D",
        "role": "driver",
        "ticker": "EVT-26-D",
        "event_ticker": "EVT-26",
        "title": "Who wins?",
        "outcome_label": "Candidate A",
        "rules_primary": "If A wins, then Yes.",
        "opens_at": "2026-08-17T00:00:00Z",
        "close_time": "2026-11-04T04:20:15Z",
        "resolution": None,
    }
    return ContractSpec.model_validate(base | over)


def cfg(*contracts: ContractSpec) -> ContractsConfig:
    return ContractsConfig(
        venue="v",
        raw_archive="a.zip",
        trades_member="t",
        markets_member="m",
        contracts=list(contracts),
    )


def trades(ticker: str, *times: str, ids: tuple[str, ...] = ()) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "ts_utc": pd.to_datetime(list(times), utc=True, format="ISO8601"),
            "ticker": ticker,
            "yes_price": 0.4,
            "no_price": 0.6,
            "size": 1.0,
            "taker_side": "yes",
            "is_block_trade": False,
            "trade_id": list(ids) or [f"{ticker}-{i}" for i in range(len(times))],
        }
    )


def test_a_keyed_markets_file_is_renamed_and_has_no_result() -> None:
    m = parse_markets(json.dumps(KEYED).encode())
    row = m["EVT-26-D"]
    assert row["title"] == "Who wins?" and row["rules_primary"] == "If  A wins, then Yes."
    assert row["event_ticker"] == "EVT-26" and row["result"] is None
    # a list keeps working as before
    assert parse_markets(json.dumps([{"ticker": "X", "result": "yes"}]).encode())["X"]["result"]


def test_a_keyed_markets_file_with_a_result_is_refused() -> None:
    bad = {"EVT-26-D": {**KEYED["EVT-26-D"], "result": "yes"}}
    with pytest.raises(RecordedDataError, match="carries a result"):
        parse_markets(json.dumps(bad).encode())


def test_an_unresolved_contract_has_no_resolved_at() -> None:
    df = contracts_table(cfg(spec()), parse_markets(json.dumps(KEYED).encode()))
    [row] = df.to_dict("records")
    assert row["resolution"] is None and row["resolved_at"] is None
    assert row["resolves_at"] == pd.Timestamp("2026-11-04T04:20:15Z")


def test_a_mapping_that_expects_a_result_the_export_lacks_is_refused() -> None:
    with pytest.raises(RecordedDataError, match="result"):
        contracts_table(cfg(spec(resolution="yes")), parse_markets(json.dumps(KEYED).encode()))


def test_sources_must_not_share_tickers_or_trade_ids() -> None:
    a, b = {"X": {"ticker": "X"}}, {"Y": {"ticker": "Y"}}
    assert set(merge_markets([a, b])) == {"X", "Y"}
    with pytest.raises(RecordedDataError, match="more than one"):
        merge_markets([a, dict(a)])
    main = trades("X", "2026-10-01T00:00:00Z")
    both = add_trades(main, [("f", trades("Y", "2026-09-01T00:00:00Z"))])  # earlier is fine
    assert len(both) == 2
    with pytest.raises(RecordedDataError, match="tickers already"):
        add_trades(main, [("f", trades("X", "2026-09-01T00:00:00Z", ids=("other",)))])
    with pytest.raises(RecordedDataError, match="trade_id"):
        add_trades(main, [("f", trades("Y", "2026-09-01T00:00:00Z", ids=("X-0",)))])


def test_a_trade_within_the_closing_second_is_not_after_the_close() -> None:
    ok = trades("EVT-26-D", "2026-08-18T00:00:00Z", "2026-11-04T04:20:15.4Z")
    quotes, stats = quotes_table(cfg(spec()), ok)
    assert stats.trades == 2
    late = trades("EVT-26-D", "2026-11-04T04:20:16.0Z")
    with pytest.raises(RecordedDataError, match="after close_time"):
        quotes_table(cfg(spec()), late)


@pytest.mark.parametrize("mode", ["error", "ignore"])
def test_a_tag_source_may_skip_names_that_are_not_actors(mode: str) -> None:
    actors = ActorsConfig.model_validate(
        {
            "tag_sources": [
                {"file": "t.tsv", "url_column": "url", "names_column": "who", "unknown_names": mode}
            ],
            "actors": [{"actor_id": "act_a", "name": "Ann Able", "attributes": {}}],
        }
    )
    tsv = [{"url": "https://e.test/1", "who": "Ann Able (X, Y); Mayor Nobody; Some Group"}]
    doc = {
        "doc_id": "doc_1",
        "published_at": "2026-10-01T00:00:00Z",
        "source_type": "news_summary",
        "source_url": "https://e.test/1",
        "actor_ids": [],
        "title": "t",
        "text": "x",
    }
    news = NewsConfig(folder="n", documents_file="d.jsonl", date_only_tz="UTC")
    if mode == "error":
        with pytest.raises(RecordedDataError, match="not an actor"):
            documents_table([doc], {"t.tsv": tsv}, news, actors)
        return
    df, _ = documents_table([doc], {"t.tsv": tsv}, news, actors)
    assert list(df.iloc[0]["actor_ids"]) == ["act_a"]


def test_v3_build_files_parse() -> None:
    from pathlib import Path

    from harness.data.recorded.config import load_actors, load_build_config, load_contracts

    root = Path(__file__).resolve().parents[2] / "scenarios"
    b = load_build_config(root / "midterms_2026_real_v3.build.yaml")
    assert b.kalshi is not None and [f.folder for f in b.kalshi.folders] == [
        "data/raw/kalshi/state_races_2026"
    ]
    assert "state_race_summaries_v3.jsonl" in b.news.extra_documents_files
    c = load_contracts(root / b.contracts_file)
    state = [x for x in c.contracts if x.contract_id[:4] in ("GOV_", "LEG_", "DCM_")]
    assert len(state) == 96 and all(x.resolution is None for x in state)
    drivers = sorted(x.contract_id for x in c.contracts if x.role == "driver")
    assert drivers == sorted(
        ["HOUSE_D", "SENATE_D"]
        + [f"GOV_{s}_D" for s in ("TX", "OH", "GA", "PA", "AZ", "NV", "IA", "WI", "MI", "FL")]
    )
    v1 = load_contracts(root / "midterms_2026_real.contracts.yaml")
    assert [
        x for x in c.contracts if x.contract_id in {y.contract_id for y in v1.contracts}
    ] == list(v1.contracts)  # v1's mapping unchanged
    a = load_actors(root / b.actors_file)
    v1a = load_actors(root / "midterms_2026_real.actors.yaml")
    assert set(x.actor_id for x in v1a.actors) < set(x.actor_id for x in a.actors)
    assert len(a.actors) - len(v1a.actors) == 14
