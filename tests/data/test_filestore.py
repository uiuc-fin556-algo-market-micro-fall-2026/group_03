"""FileStoreAdapter specifics: exact values on the mini dataset, lazy loading, load-time checks.

The point-in-time guarantee itself is in ``test_contract.py``.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from mini_builder import CONTRACTS, END, START, MiniSpec, at, bar_close, bar_times, quote_value

from harness.data.filestore import FileStoreAdapter
from harness.data.interfaces import (
    DataSource,
    EntityData,
    MarketData,
    PriceData,
    TextData,
)
from harness.data.schema import (
    MANIFEST_PATH,
    SCHEMAS,
    TABLE_PATHS,
    DatasetError,
    read_table,
)

US = timedelta(microseconds=1)
FAR = END + timedelta(days=365)


@pytest.fixture(scope="module")
def src(mini: MiniSpec) -> FileStoreAdapter:
    return FileStoreAdapter(mini.root)


def test_implements_the_protocols(src: FileStoreAdapter) -> None:
    assert isinstance(src, DataSource)
    assert isinstance(src.markets, MarketData)
    assert isinstance(src.prices, PriceData)
    assert isinstance(src.entities, EntityData)
    assert isinstance(src.text, TextData)


def test_manifest(src: FileStoreAdapter) -> None:
    m = src.manifest
    assert (m.dataset_id, m.source, m.seed) == ("mini_1b", "synthetic", 0)
    assert (m.coverage_start, m.coverage_end) == (START, END)


# ------------------------------------------------------------------ load-time checks


def test_missing_folder(tmp_path: Any) -> None:
    with pytest.raises(DatasetError, match="not found"):
        FileStoreAdapter(tmp_path / "nope")


def test_missing_manifest(mini_copy: MiniSpec) -> None:
    (mini_copy.root / MANIFEST_PATH).unlink()
    with pytest.raises(DatasetError, match="manifest"):
        FileStoreAdapter(mini_copy.root)


def test_unknown_major_version_refused(mini_copy: MiniSpec) -> None:
    path = mini_copy.root / MANIFEST_PATH
    data = json.loads(path.read_text())
    data["schema_version"] = "2.0"
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="schema_version"):
        FileStoreAdapter(mini_copy.root)


def test_newer_minor_version_accepted(mini_copy: MiniSpec) -> None:
    path = mini_copy.root / MANIFEST_PATH
    data = json.loads(path.read_text())
    data["schema_version"] = "1.3"
    path.write_text(json.dumps(data))
    assert FileStoreAdapter(mini_copy.root).manifest.schema_version == "1.3"


def test_tables_load_lazily(mini: MiniSpec, monkeypatch: pytest.MonkeyPatch) -> None:
    read: list[str] = []
    real = pq.read_table

    def spy(path: Any, *args: Any, **kwargs: Any) -> Any:
        read.append(str(path))
        return real(path, *args, **kwargs)

    monkeypatch.setattr(pq, "read_table", spy)
    fresh = FileStoreAdapter(mini.root)
    assert read == []
    fresh.markets.list_contracts(as_of=END)
    assert read == [str(mini.root / TABLE_PATHS["contracts"])]
    fresh.markets.list_contracts(as_of=START)
    assert len(read) == 1  # cached


def test_bad_table_fails_on_first_use(mini_copy: MiniSpec) -> None:
    path = mini_copy.root / TABLE_PATHS["bars"]
    table = read_table(mini_copy.root, "bars").drop_columns(["volume"])
    pq.write_table(table, path)
    adapter = FileStoreAdapter(mini_copy.root)  # bars not read yet
    assert adapter.markets.list_contracts(as_of=END)
    with pytest.raises(DatasetError, match="schema"):
        adapter.prices.get_bars("TKR_A", START, as_of=END)


def _rewrite_quotes(spec: MiniSpec, edit: Any) -> None:
    df = read_table(spec.root, "quotes").to_pandas()
    df = edit(df)
    path = spec.root / TABLE_PATHS["quotes"]
    pq.write_table(pa.Table.from_pandas(df, schema=SCHEMAS["quotes"], preserve_index=False), path)


def test_quote_for_unknown_contract_rejected(mini_copy: MiniSpec) -> None:
    def edit(df: pd.DataFrame) -> pd.DataFrame:
        df.loc[0, "contract_id"] = "C_UNKNOWN"
        return df

    _rewrite_quotes(mini_copy, edit)
    with pytest.raises(DatasetError, match="unknown contract"):
        FileStoreAdapter(mini_copy.root).markets.get_history("C_ALPHA", START, as_of=END)


def test_quote_before_open_rejected(mini_copy: MiniSpec) -> None:
    def edit(df: pd.DataFrame) -> pd.DataFrame:
        i = df.index[df["contract_id"] == "C_DELTA"][0]
        df.loc[i, "ts"] = pd.Timestamp(START)
        return df

    _rewrite_quotes(mini_copy, edit)
    with pytest.raises(DatasetError, match="before opens_at"):
        FileStoreAdapter(mini_copy.root).markets.get_snapshot("C_DELTA", as_of=END)


# ------------------------------------------------------------------ markets: exact values


def test_late_contract_appears_exactly_at_open(src: FileStoreAdapter) -> None:
    def ids(as_of: datetime) -> set[tuple[str, str]]:
        return {(c.contract_id, c.venue) for c in src.markets.list_contracts(as_of=as_of)}

    assert ("C_DELTA", "V2") not in ids(at(3, 18) - US)
    assert ("C_DELTA", "V2") in ids(at(3, 18))
    assert len(ids(START)) == 3  # C_ALPHA x2, C_GAMMA
    assert len(ids(FAR)) == len(CONTRACTS)


def test_resolution_public_per_venue(src: FileStoreAdapter) -> None:
    def beta(as_of: datetime) -> dict[str, Any]:
        return {
            c.venue: c.resolution
            for c in src.markets.list_contracts(as_of=as_of)
            if c.contract_id == "C_BETA"
        }

    assert beta(at(4, 6) - US) == {"V1": None, "V2": None}
    assert beta(at(4, 6)) == {"V1": "no", "V2": None}
    assert beta(at(4, 7, 30)) == {"V1": "no", "V2": "no"}
    gamma = [c for c in src.markets.list_contracts(as_of=FAR) if c.contract_id == "C_GAMMA"]
    assert gamma[0].resolution is None and gamma[0].resolved_at is None


def test_list_contracts_sorted(src: FileStoreAdapter) -> None:
    keys = [(c.contract_id, c.venue) for c in src.markets.list_contracts(as_of=FAR)]
    assert keys == sorted(keys)


def test_snapshot_values(src: FileStoreAdapter) -> None:
    as_of = at(2, 3, 30)
    snap = src.markets.get_snapshot("C_ALPHA", as_of=as_of)
    assert sorted(snap) == ["V1", "V2"]
    v1 = CONTRACTS[0]
    assert snap["V1"].ts == at(2, 3)
    assert snap["V1"].last == quote_value(v1, 3)
    assert snap["V1"].bid == pytest.approx(quote_value(v1, 3) - 0.01)


def test_snapshot_missing_bid_is_none_not_nan(src: FileStoreAdapter) -> None:
    snap = src.markets.get_snapshot("C_ALPHA", as_of=at(2, 5))  # k=5 is a thin quote
    assert snap["V1"].bid is None and snap["V1"].ask is None
    assert snap["V1"].volume == 0.0


def test_history_venue_filter_and_columns(src: FileStoreAdapter) -> None:
    hist = src.markets.get_history("C_ALPHA", START, as_of=at(2, 9), venue="V2")
    assert list(hist.columns) == SCHEMAS["quotes"].names
    assert set(hist["venue"]) == {"V2"}
    assert len(hist) == 10
    assert hist["ts"].is_monotonic_increasing


def test_search_contracts(src: FileStoreAdapter) -> None:
    found = src.markets.search_contracts("BETA outcome", as_of=FAR)
    assert {(c.contract_id, c.venue) for c in found} == {("C_BETA", "V1"), ("C_BETA", "V2")}
    assert src.markets.search_contracts("beta", as_of=START) == []  # not open yet


# ------------------------------------------------------------------ prices and factors


def test_bars(src: FileStoreAdapter) -> None:
    bars = src.prices.get_bars("TKR_A", START, as_of=at(2, 15, 30))
    assert list(bars.columns) == SCHEMAS["bars"].names
    assert list(bars["close"]) == [bar_close(0, 0), bar_close(0, 1), bar_close(0, 2)]


def test_bar_returns(src: FileStoreAdapter) -> None:
    rets = src.prices.get_returns("TKR_B", START, as_of=at(2, 15, 30))
    assert list(rets.columns) == ["ts", "ticker", "ret"]
    assert list(rets["ts"]) == [pd.Timestamp(t) for t in bar_times()[1:3]]
    expected = [bar_close(1, 1) / bar_close(1, 0) - 1, bar_close(1, 2) / bar_close(1, 1) - 1]
    assert list(rets["ret"]) == pytest.approx(expected)


def test_daily_returns(src: FileStoreAdapter) -> None:
    rets = src.prices.get_returns("TKR_A", START, as_of=FAR, freq="1D")
    # 3 days of 7 bars: day-end closes are bars 6, 13, 20; the first day has no return
    assert list(rets["ts"]) == [pd.Timestamp(bar_times()[i]) for i in (13, 20)]
    expected = [
        bar_close(0, 13) / bar_close(0, 6) - 1,
        bar_close(0, 20) / bar_close(0, 13) - 1,
    ]
    assert list(rets["ret"]) == pytest.approx(expected)


def test_daily_return_of_a_partial_day_uses_last_close_so_far(src: FileStoreAdapter) -> None:
    rets = src.prices.get_returns("TKR_A", START, as_of=bar_times()[8], freq="1D")
    assert list(rets["ret"]) == pytest.approx([bar_close(0, 8) / bar_close(0, 6) - 1])


def test_unknown_freq(src: FileStoreAdapter) -> None:
    with pytest.raises(ValueError, match="freq"):
        src.prices.get_returns("TKR_A", START, as_of=FAR, freq="1W")  # type: ignore[arg-type]


def test_factor_returns(src: FileStoreAdapter) -> None:
    f = src.prices.get_factor_returns(["F_RATES"], START, as_of=FAR)
    assert set(f["factor_id"]) == {"F_RATES"}
    assert len(f) == len(bar_times())
    both = src.prices.get_factor_returns(["F_MKT", "F_RATES"], START, as_of=bar_times()[0])
    assert list(both["factor_id"]) == ["F_MKT", "F_RATES"]


# ------------------------------------------------------------------ entities and text


def test_entities(src: FileStoreAdapter) -> None:
    co = src.entities.lookup("CO_A", as_of=START)
    assert co is not None and co.attributes == {"sector": "alpha_sector", "ticker": "TKR_A"}
    companies = src.entities.search("", as_of=START, kind="company")
    assert [e.entity_id for e in companies] == ["CO_A", "CO_B"]
    assert [e.entity_id for e in src.entities.search("tkr_b", as_of=START)] == ["CO_B"]


def test_text_search_ranking(src: FileStoreAdapter) -> None:
    found = src.text.search("alpha", as_of=FAR)
    # D07 and D01 have 3 hits each, D06 and D03 one each; ties go newest first
    assert [d.doc_id for d in found] == ["D07", "D01", "D06", "D03"]


def test_text_search_all_words_actor_and_limit(src: FileStoreAdapter) -> None:
    assert [d.doc_id for d in src.text.search("beta gamma", as_of=FAR)] == ["D04"]
    by_actor = src.text.search("", as_of=FAR, actor_id="ACT_2")
    assert [d.doc_id for d in by_actor] == ["D05", "D02"]
    assert len(src.text.search("", as_of=FAR, limit=3)) == 3
    with pytest.raises(ValueError, match="limit"):
        src.text.search("", as_of=FAR, limit=0)


def test_document_visible_exactly_at_published_at(src: FileStoreAdapter) -> None:
    assert src.text.get("D07", as_of=at(4, 6, 1) - US) is None
    doc = src.text.get("D07", as_of=at(4, 6, 1))
    assert doc is not None and doc.source_url == "synthetic://news/D07"


def test_non_utc_as_of_is_converted(src: FileStoreAdapter) -> None:
    plus2 = at(3, 18).astimezone(timezone(timedelta(hours=2)))
    ids = {c.contract_id for c in src.markets.list_contracts(as_of=plus2)}
    assert "C_DELTA" in ids
    assert plus2.tzinfo is not UTC
