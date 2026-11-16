"""FileStoreAdapter specifics: exact values on the mini dataset, lazy loading, load-time checks.

The point-in-time guarantee itself is in ``test_contract.py``. Expected values come from the
fixture's canonical tables (``fixture.MiniSpec``), not from the adapter.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from fixture import END, START, MiniSpec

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
H = timedelta(hours=1)


@pytest.fixture(scope="module")
def src(mini: MiniSpec) -> FileStoreAdapter:
    return FileStoreAdapter(mini.root)


def _contract(mini: MiniSpec, cid: str, venue: str) -> Any:
    c = mini.contracts
    return c[(c["contract_id"] == cid) & (c["venue"] == venue)].iloc[0]


def test_implements_the_protocols(src: FileStoreAdapter) -> None:
    assert isinstance(src, DataSource)
    assert isinstance(src.markets, MarketData)
    assert isinstance(src.prices, PriceData)
    assert isinstance(src.entities, EntityData)
    assert isinstance(src.text, TextData)


def test_manifest(src: FileStoreAdapter) -> None:
    m = src.manifest
    assert (m.dataset_id, m.source, m.seed) == ("mini", "synthetic", 7)
    assert (m.coverage_start, m.coverage_end) == (START, END)
    assert m.producer == "harness.synthetic"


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
        adapter.prices.get_bars(mini_copy.tickers[0], START, as_of=END)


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
        FileStoreAdapter(mini_copy.root).markets.get_history("HOUSE_D", START, as_of=END)


def test_quote_before_open_rejected(mini_copy: MiniSpec) -> None:
    def edit(df: pd.DataFrame) -> pd.DataFrame:
        late = (df["contract_id"] == "GOV_XX") & (df["venue"] == "VENUE_B")
        df.loc[df.index[late][0], "ts"] = pd.Timestamp(START)
        return df

    _rewrite_quotes(mini_copy, edit)
    with pytest.raises(DatasetError, match="before opens_at"):
        FileStoreAdapter(mini_copy.root).markets.get_snapshot("GOV_XX", as_of=END)


# ------------------------------------------------------------------ markets: exact values


def test_late_venue_appears_exactly_at_open(src: FileStoreAdapter, mini: MiniSpec) -> None:
    def ids(as_of: datetime) -> set[tuple[str, str]]:
        return {(c.contract_id, c.venue) for c in src.markets.list_contracts(as_of=as_of)}

    opens = _contract(mini, "GOV_XX", "VENUE_B")["opens_at"].to_pydatetime()
    assert opens > START
    assert ("GOV_XX", "VENUE_B") not in ids(opens - US)
    assert ("GOV_XX", "VENUE_B") in ids(opens)
    assert len(ids(START)) == len(mini.contracts) - 1
    assert len(ids(FAR)) == len(mini.contracts)


def test_resolution_public_per_venue(src: FileStoreAdapter, mini: MiniSpec) -> None:
    def house(as_of: datetime) -> dict[str, Any]:
        return {
            c.venue: c.resolution
            for c in src.markets.list_contracts(as_of=as_of)
            if c.contract_id == "HOUSE_D"
        }

    a = _contract(mini, "HOUSE_D", "VENUE_A")
    b = _contract(mini, "HOUSE_D", "VENUE_B")
    a_at, b_at = a["resolved_at"].to_pydatetime(), b["resolved_at"].to_pydatetime()
    assert a_at < b_at and a["resolution"] == b["resolution"] in ("yes", "no")
    result = a["resolution"]
    assert house(a_at - US) == {"VENUE_A": None, "VENUE_B": None}
    assert house(a_at) == {"VENUE_A": result, "VENUE_B": None}
    assert house(b_at) == {"VENUE_A": result, "VENUE_B": result}
    # GOV_XX's result is published after the dataset ends: never resolved inside it
    gov = [c for c in src.markets.list_contracts(as_of=FAR) if c.contract_id == "GOV_XX"]
    assert len(gov) == 2
    assert all(c.resolution is None and c.resolved_at is None for c in gov)


def test_list_contracts_sorted(src: FileStoreAdapter) -> None:
    keys = [(c.contract_id, c.venue) for c in src.markets.list_contracts(as_of=FAR)]
    assert keys == sorted(keys)


def _raw_quote(mini: MiniSpec, cid: str, venue: str, ts: datetime) -> Any:
    q = mini.quotes
    sel = (q["contract_id"] == cid) & (q["venue"] == venue) & (q["ts"] == pd.Timestamp(ts))
    return q[sel].iloc[0]


def test_snapshot_values(src: FileStoreAdapter, mini: MiniSpec) -> None:
    snap = src.markets.get_snapshot("HOUSE_D", as_of=START + 3.5 * H)
    assert sorted(snap) == ["VENUE_A", "VENUE_B"]
    raw = _raw_quote(mini, "HOUSE_D", "VENUE_A", START + 3 * H)
    assert snap["VENUE_A"].ts == START + 3 * H
    assert snap["VENUE_A"].last == raw["last"]
    assert snap["VENUE_A"].volume == raw["volume"]
    if pd.notna(raw["bid"]):
        assert snap["VENUE_A"].bid == raw["bid"]


def test_snapshot_missing_bid_is_none_not_nan(src: FileStoreAdapter, mini: MiniSpec) -> None:
    thin = mini.quotes[mini.quotes["bid"].isna()].iloc[0]
    snap = src.markets.get_snapshot(thin["contract_id"], as_of=thin["ts"].to_pydatetime())
    quote = snap[thin["venue"]]
    assert quote.bid is None and quote.ask is None
    assert quote.volume == thin["volume"]


def test_history_venue_filter_and_columns(src: FileStoreAdapter) -> None:
    hist = src.markets.get_history("HOUSE_D", START, as_of=START + 9 * H, venue="VENUE_B")
    assert list(hist.columns) == SCHEMAS["quotes"].names
    assert set(hist["venue"]) == {"VENUE_B"}
    assert len(hist) == 10
    assert hist["ts"].is_monotonic_increasing


def test_search_contracts(src: FileStoreAdapter) -> None:
    found = src.markets.search_contracts("GOVERNOR race", as_of=FAR)
    assert {(c.contract_id, c.venue) for c in found} == {
        ("GOV_XX", "VENUE_A"),
        ("GOV_XX", "VENUE_B"),
    }
    at_start = src.markets.search_contracts("governor", as_of=START)
    assert [(c.contract_id, c.venue) for c in at_start] == [("GOV_XX", "VENUE_A")]  # B not open


# ------------------------------------------------------------------ prices and factors


def test_bars(src: FileStoreAdapter, mini: MiniSpec) -> None:
    ticker = mini.tickers[0]
    bars = src.prices.get_bars(ticker, START, as_of=mini.bar_times[2])
    assert list(bars.columns) == SCHEMAS["bars"].names
    assert list(bars["close"]) == mini.closes(ticker)[:3]


def test_bar_returns(src: FileStoreAdapter, mini: MiniSpec) -> None:
    ticker = mini.tickers[1]
    c = mini.closes(ticker)
    rets = src.prices.get_returns(ticker, START, as_of=mini.bar_times[2])
    assert list(rets.columns) == ["ts", "ticker", "ret"]
    assert list(rets["ts"]) == [pd.Timestamp(t) for t in mini.bar_times[1:3]]
    assert list(rets["ret"]) == pytest.approx([c[1] / c[0] - 1, c[2] / c[1] - 1])


def test_daily_returns(src: FileStoreAdapter, mini: MiniSpec) -> None:
    ticker = mini.tickers[0]
    c = mini.closes(ticker)
    assert len(c) == 21  # 3 weekdays of 7 bars: day-end closes are bars 6, 13, 20
    rets = src.prices.get_returns(ticker, START, as_of=FAR, freq="1D")
    assert list(rets["ts"]) == [pd.Timestamp(mini.bar_times[i]) for i in (13, 20)]
    assert list(rets["ret"]) == pytest.approx([c[13] / c[6] - 1, c[20] / c[13] - 1])


def test_daily_return_of_a_partial_day_uses_last_close_so_far(
    src: FileStoreAdapter, mini: MiniSpec
) -> None:
    ticker = mini.tickers[0]
    c = mini.closes(ticker)
    rets = src.prices.get_returns(ticker, START, as_of=mini.bar_times[8], freq="1D")
    assert list(rets["ret"]) == pytest.approx([c[8] / c[6] - 1])


def test_unknown_freq(src: FileStoreAdapter, mini: MiniSpec) -> None:
    with pytest.raises(ValueError, match="freq"):
        src.prices.get_returns(mini.tickers[0], START, as_of=FAR, freq="1W")  # type: ignore[arg-type]


def test_factor_returns(src: FileStoreAdapter, mini: MiniSpec) -> None:
    f = src.prices.get_factor_returns(["RATES"], START, as_of=FAR)
    assert set(f["factor_id"]) == {"RATES"}
    assert len(f) == len(mini.bar_times)
    both = src.prices.get_factor_returns(["RATES", "MKT"], START, as_of=mini.bar_times[0])
    assert list(both["factor_id"]) == ["MKT", "RATES"]


# ------------------------------------------------------------------ entities and text


def test_entities(src: FileStoreAdapter, mini: MiniSpec) -> None:
    raw = mini.entities.set_index("entity_id")
    co = src.entities.lookup("CO_SYN_XXUT", as_of=START)
    assert co is not None and co.attributes == json.loads(raw.loc["CO_SYN_XXUT", "attributes_json"])
    assert co.attributes["hq_state"] == "XX"
    companies = src.entities.search("", as_of=START, kind="company")
    assert [e.entity_id for e in companies] == mini.company_ids
    assert [e.entity_id for e in src.entities.search("syn_xxut", as_of=START)] == ["CO_SYN_XXUT"]


def _hits(doc: Any, words: list[str]) -> int | None:
    hay = f"{doc.title} {doc.text}".lower()
    return sum(hay.count(w) for w in words) if all(w in hay for w in words) else None


def test_text_search_ranking(src: FileStoreAdapter, mini: MiniSpec) -> None:
    words = ["syn"]
    scored = [(_hits(d, words), d) for d in mini.documents.itertuples()]
    matching = [(h, d) for h, d in scored if h is not None]
    assert len({h for h, _ in matching}) > 1  # the ranking is actually exercised
    expected = sorted(matching, key=lambda hd: (-hd[0], -hd[1].published_at.value, hd[1].doc_id))
    found = src.text.search("SYN", as_of=FAR, limit=100)
    assert [d.doc_id for d in found] == [d.doc_id for _, d in expected]


def test_text_search_all_words_actor_and_limit(src: FileStoreAdapter, mini: MiniSpec) -> None:
    both = src.text.search("senate said", as_of=FAR, limit=100)
    assert both and all(_hits(d, ["senate", "said"]) for d in both)
    assert len(both) < len(src.text.search("senate", as_of=FAR, limit=100))
    actor = "ACT_SENATE_D"
    tagged = mini.documents[mini.documents["actor_ids"].map(lambda ids: actor in list(ids))]
    newest_first = tagged.sort_values("published_at", ascending=False)["doc_id"]
    by_actor = src.text.search("", as_of=FAR, actor_id=actor, limit=100)
    assert [d.doc_id for d in by_actor] == list(newest_first) and len(by_actor) >= 2
    assert len(src.text.search("", as_of=FAR, limit=3)) == 3
    with pytest.raises(ValueError, match="limit"):
        src.text.search("", as_of=FAR, limit=0)


def test_document_visible_exactly_at_published_at(src: FileStoreAdapter, mini: MiniSpec) -> None:
    last = mini.documents.sort_values("published_at").iloc[-1]
    published = last["published_at"].to_pydatetime()
    assert src.text.get(last["doc_id"], as_of=published - US) is None
    doc = src.text.get(last["doc_id"], as_of=published)
    assert doc is not None and doc.source_url == f"synthetic://news/{last['doc_id']}"


def test_non_utc_as_of_is_converted(src: FileStoreAdapter, mini: MiniSpec) -> None:
    opens = _contract(mini, "GOV_XX", "VENUE_B")["opens_at"].to_pydatetime()
    plus2 = opens.astimezone(timezone(timedelta(hours=2)))
    venues = {(c.contract_id, c.venue) for c in src.markets.list_contracts(as_of=plus2)}
    assert ("GOV_XX", "VENUE_B") in venues
    assert plus2.tzinfo is not UTC
