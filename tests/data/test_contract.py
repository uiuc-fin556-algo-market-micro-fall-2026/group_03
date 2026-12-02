"""Contract tests: the point-in-time guarantee every DataSource must keep (phase-1.md §1b).

Written once, run against every DataSource implementation. Only ``FileStoreAdapter`` exists
today; the ``live`` slot is there so a future live adapter gets the same tests for free.
Hypothesis picks ``as_of`` values at random, plus values at and 1 µs either side of every
point where visibility changes.
"""

from __future__ import annotations

import builtins
import io
import pathlib
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pandas as pd
import pyarrow.parquet as pq
import pytest
from fixture import END, MINI, START, MiniSpec, boundaries
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from recorded_sample import build_sample

from harness.data import filestore
from harness.data.filestore import FileStoreAdapter
from harness.data.interfaces import DataSource

US = timedelta(microseconds=1)
EARLY = START - timedelta(days=30)
FAR = END + timedelta(days=365)
NAIVE = datetime(2026, 11, 3, 12, 0)


@dataclass(frozen=True)
class Case:
    """A DataSource under test, plus the few ids the tests need to probe it."""

    source: DataSource
    tickers: list[str]
    factor_ids: list[str]
    sealed_dir: Path | None  # where ground truth lives, if this source sits next to one
    make_fresh: Callable[[], DataSource]
    actor_ids: list[str]  # actors that documents are tagged with
    entity_id: str  # any entity
    doc_id: str  # any document
    contract_word: str  # a word in some contract titles
    text_word: str  # a word in some documents


@pytest.fixture(
    scope="session",
    params=[
        "filestore",
        "recorded_sample",  # phase 7b: the recorded-data builder's output on the raw samples
        pytest.param(
            "live",
            marks=pytest.mark.skip(reason="no live adapter until a later phase (design §11)"),
        ),
    ],
)
def case(
    request: pytest.FixtureRequest, mini: MiniSpec, tmp_path_factory: pytest.TempPathFactory
) -> Case:
    if request.param == "recorded_sample":
        root = build_sample(tmp_path_factory.mktemp("recorded")).dataset_dir
        return Case(
            source=FileStoreAdapter(root),
            tickers=["AAA", "BBB"],
            factor_ids=["MKT", "SECTOR_TECH", "VOL"],
            sealed_dir=None,
            make_fresh=lambda: FileStoreAdapter(root),
            actor_ids=[
                "act_alex_roe",
                "act_group_x",
                "act_group_y",
                "act_pat_doe",
                "act_quinn_lead",
            ],
            entity_id="CO_AAA",
            doc_id="doc_s1",
            contract_word="win",
            text_word="widgets",
        )
    if request.param == "filestore":
        return Case(
            source=FileStoreAdapter(mini.root),
            tickers=mini.tickers,
            factor_ids=mini.factor_ids,
            sealed_dir=mini.sealed_dir,
            make_fresh=lambda: FileStoreAdapter(mini.root),
            actor_ids=mini.actor_ids,
            entity_id=mini.company_ids[0],
            doc_id=str(mini.documents["doc_id"].iloc[0]),
            contract_word="win",
            text_word="said",
        )
    raise AssertionError(f"unknown implementation {request.param}")


as_of_random = st.datetimes(
    min_value=(START - timedelta(days=1)).replace(tzinfo=None),
    max_value=(END + timedelta(days=1)).replace(tzinfo=None),
    timezones=st.just(UTC),
)
as_of_edges = st.builds(
    lambda t, d: t + d, st.sampled_from(boundaries(MINI)), st.sampled_from([-US, timedelta(0), US])
)
AS_OF = st.one_of(as_of_random, as_of_edges)

contract_test = settings(
    max_examples=60,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)


def _all_contract_ids(src: DataSource) -> list[str]:
    return sorted({c.contract_id for c in src.markets.list_contracts(as_of=FAR)})


def _all_docs(src: DataSource) -> dict[str, datetime]:
    docs = src.text.search("", as_of=FAR, limit=100_000)
    return {d.doc_id: d.published_at for d in docs}


def _max_ts(df: pd.DataFrame, column: str = "ts") -> datetime | None:
    return None if df.empty else df[column].max().to_pydatetime()


def _assert_upto(df: pd.DataFrame, as_of: datetime, column: str = "ts") -> None:
    latest = _max_ts(df, column)
    assert latest is None or latest <= as_of, f"leak: {column}={latest} > as_of={as_of}"


# ------------------------------------------------------------------ markets


@contract_test
@given(as_of=AS_OF)
def test_contracts_open_and_resolution_hidden_until_public(case: Case, as_of: datetime) -> None:
    src = case.source
    full = {(c.contract_id, c.venue): c for c in src.markets.list_contracts(as_of=FAR)}
    visible = src.markets.list_contracts(as_of=as_of)
    assert {(c.contract_id, c.venue) for c in visible} == {
        k for k, c in full.items() if c.opens_at <= as_of
    }
    for c in visible:
        assert c.opens_at <= as_of
        public = full[(c.contract_id, c.venue)].resolved_at
        if public is not None and public <= as_of:
            assert c.resolved_at == public
            assert c.resolution == full[(c.contract_id, c.venue)].resolution
        else:
            assert c.resolved_at is None
            assert c.resolution is None
    assert any(case.contract_word in c.title.lower() for c in full.values())
    for c in src.markets.search_contracts(case.contract_word, as_of=as_of):
        assert c.opens_at <= as_of
        assert c.resolved_at is None or c.resolved_at <= as_of
        assert (c.resolution is None) == (c.resolved_at is None)


@contract_test
@given(as_of=AS_OF)
def test_quotes_never_after_as_of(case: Case, as_of: datetime) -> None:
    src = case.source
    for cid in _all_contract_ids(src):
        hist = src.markets.get_history(cid, EARLY, as_of=as_of)
        _assert_upto(hist, as_of)
        snap = src.markets.get_snapshot(cid, as_of=as_of)
        for venue, quote in snap.items():
            assert quote.ts <= as_of
            assert quote.venue == venue and quote.contract_id == cid
            # the snapshot is the latest quote at or before as_of on that venue
            assert quote.ts == _max_ts(hist[hist["venue"] == venue])
        assert set(snap) == set(hist["venue"])


@contract_test
@given(as_of=AS_OF)
def test_prices_and_factors_never_after_as_of(case: Case, as_of: datetime) -> None:
    src = case.source
    for ticker in case.tickers:
        _assert_upto(src.prices.get_bars(ticker, EARLY, as_of=as_of), as_of)
        for freq in ("bar", "1D"):
            _assert_upto(src.prices.get_returns(ticker, EARLY, as_of=as_of, freq=freq), as_of)
    _assert_upto(src.prices.get_factor_returns(case.factor_ids, EARLY, as_of=as_of), as_of)


@contract_test
@given(as_of=AS_OF)
def test_documents_never_after_as_of(case: Case, as_of: datetime) -> None:
    src = case.source
    found = src.text.search("", as_of=as_of, limit=100_000)
    assert all(d.published_at <= as_of for d in found)
    for doc_id, published_at in _all_docs(src).items():
        doc = src.text.get(doc_id, as_of=as_of)
        assert (doc is None) == (published_at > as_of)
    for actor in case.actor_ids:
        for d in src.text.search("", as_of=as_of, actor_id=actor, limit=100_000):
            assert d.published_at <= as_of and actor in d.actor_ids


# ------------------------------------------------------------------ windows and the future


@contract_test
@given(as_of=AS_OF, ahead=st.timedeltas(min_value=US, max_value=timedelta(days=30)))
def test_start_after_as_of_is_clipped_not_an_error(
    case: Case, as_of: datetime, ahead: timedelta
) -> None:
    src = case.source
    late = as_of + ahead
    windowed: list[Callable[[datetime], pd.DataFrame]] = [
        lambda s, cid=cid: src.markets.get_history(cid, s, as_of=as_of)
        for cid in _all_contract_ids(src)
    ]
    windowed += [lambda s, t=t: src.prices.get_bars(t, s, as_of=as_of) for t in case.tickers]
    windowed.append(lambda s: src.prices.get_factor_returns(case.factor_ids, s, as_of=as_of))
    for call in windowed:
        clipped = call(late)
        assert clipped.empty or (clipped["ts"] == as_of).all()
        # clipped means "start = as_of": rows stamped exactly as_of are still returned
        pd.testing.assert_frame_equal(clipped, call(as_of))
    for t in case.tickers:
        assert src.prices.get_returns(t, late, as_of=as_of).empty


def test_future_only_things_are_empty_or_none(case: Case) -> None:
    src = case.source
    before = START - US
    assert src.markets.list_contracts(as_of=before) == []
    assert src.markets.search_contracts(case.contract_word, as_of=before) == []
    for cid in _all_contract_ids(src):
        assert src.markets.get_snapshot(cid, as_of=before) == {}
        assert src.markets.get_history(cid, EARLY, as_of=before).empty
    for t in case.tickers:
        assert src.prices.get_bars(t, EARLY, as_of=before).empty
        assert src.prices.get_returns(t, EARLY, as_of=before).empty
    assert src.prices.get_factor_returns(case.factor_ids, EARLY, as_of=before).empty
    assert src.text.search("", as_of=before) == []
    for doc_id in _all_docs(src):
        assert src.text.get(doc_id, as_of=before) is None


def test_unknown_ids_are_empty_or_none(case: Case) -> None:
    src = case.source
    assert src.markets.get_snapshot("NO_SUCH", as_of=FAR) == {}
    assert src.markets.get_history("NO_SUCH", EARLY, as_of=FAR).empty
    assert src.prices.get_bars("NO_SUCH", EARLY, as_of=FAR).empty
    assert src.prices.get_returns("NO_SUCH", EARLY, as_of=FAR).empty
    assert src.prices.get_factor_returns(["NO_SUCH"], EARLY, as_of=FAR).empty
    assert src.entities.lookup("NO_SUCH", as_of=FAR) is None
    assert src.text.get("NO_SUCH", as_of=FAR) is None


# ------------------------------------------------------------------ naive datetimes


def _calls(src: DataSource, case: Case) -> dict[str, Callable[..., Any]]:
    """Every interface method, as ``f(start, as_of)``."""
    cid = _all_contract_ids(src)[0]
    t = case.tickers[0]
    factors = case.factor_ids
    return {
        "list_contracts": lambda s, a: src.markets.list_contracts(as_of=a),
        "get_snapshot": lambda s, a: src.markets.get_snapshot(cid, as_of=a),
        "get_history": lambda s, a: src.markets.get_history(cid, s, as_of=a),
        "search_contracts": lambda s, a: src.markets.search_contracts(case.contract_word, as_of=a),
        "get_bars": lambda s, a: src.prices.get_bars(t, s, as_of=a),
        "get_returns": lambda s, a: src.prices.get_returns(t, s, as_of=a),
        "get_returns_1d": lambda s, a: src.prices.get_returns(t, s, as_of=a, freq="1D"),
        "get_factor_returns": lambda s, a: src.prices.get_factor_returns(factors, s, as_of=a),
        "entity_lookup": lambda s, a: src.entities.lookup(case.entity_id, as_of=a),
        "entity_search": lambda s, a: src.entities.search("company", as_of=a),
        "text_search": lambda s, a: src.text.search(case.text_word, as_of=a),
        "text_get": lambda s, a: src.text.get(case.doc_id, as_of=a),
    }


METHOD_NAMES = [
    "list_contracts",
    "get_snapshot",
    "get_history",
    "search_contracts",
    "get_bars",
    "get_returns",
    "get_returns_1d",
    "get_factor_returns",
    "entity_lookup",
    "entity_search",
    "text_search",
    "text_get",
]
WINDOWED = {"get_history", "get_bars", "get_returns", "get_returns_1d", "get_factor_returns"}


@pytest.mark.parametrize("method", METHOD_NAMES)
def test_naive_as_of_raises(case: Case, method: str) -> None:
    call = _calls(case.source, case)[method]
    with pytest.raises(ValueError, match="naive"):
        call(EARLY, NAIVE)


@pytest.mark.parametrize("method", sorted(WINDOWED))
def test_naive_start_raises(case: Case, method: str) -> None:
    call = _calls(case.source, case)[method]
    with pytest.raises(ValueError, match="naive"):
        call(NAIVE, FAR)


def test_every_method_is_covered(case: Case) -> None:
    assert sorted(_calls(case.source, case)) == sorted(METHOD_NAMES)


# ------------------------------------------------------------------ determinism


def _snapshot_everything(src: DataSource, case: Case, as_of: datetime) -> list[Any]:
    out: list[Any] = []
    for name, call in _calls(src, case).items():
        result = call(EARLY, as_of)
        if isinstance(result, pd.DataFrame):  # JSON form: NaN == NaN, dtypes kept in "split"
            result = (
                list(result.dtypes.astype(str)),
                result.to_json(orient="split", date_format="iso", date_unit="us"),
            )
        out.append((name, result))
    return out


@contract_test
@given(as_of=AS_OF)
def test_same_as_of_same_result(case: Case, as_of: datetime) -> None:
    first = _snapshot_everything(case.source, case, as_of)
    assert _snapshot_everything(case.source, case, as_of) == first
    assert _snapshot_everything(case.make_fresh(), case, as_of) == first


def test_mutating_a_result_does_not_change_the_next_one(case: Case) -> None:
    src = case.source
    t = case.tickers[0]
    bars = src.prices.get_bars(t, EARLY, as_of=FAR)
    expected = bars.copy()
    bars.loc[:, "close"] = -1.0
    bars["ticker"] = "CHANGED"
    pd.testing.assert_frame_equal(src.prices.get_bars(t, EARLY, as_of=FAR), expected)


# ------------------------------------------------------------------ ground truth stays sealed


@pytest.fixture
def opened_paths(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    """Record every path opened through Python's and pyarrow's/pandas' file readers."""
    seen: list[str] = []

    def spy(fn: Callable[..., Any]) -> Callable[..., Any]:
        def wrapper(target: Any, *args: Any, **kwargs: Any) -> Any:
            seen.append(str(target))
            return fn(target, *args, **kwargs)

        return wrapper

    monkeypatch.setattr(builtins, "open", spy(builtins.open))
    monkeypatch.setattr(io, "open", spy(io.open))
    monkeypatch.setattr(pathlib.Path, "open", spy(pathlib.Path.open))
    monkeypatch.setattr(pq, "read_table", spy(pq.read_table))
    monkeypatch.setattr(pq, "ParquetFile", spy(pq.ParquetFile))
    monkeypatch.setattr(pd, "read_parquet", spy(pd.read_parquet))
    monkeypatch.setattr(pd, "read_json", spy(pd.read_json))
    yield seen


def test_sealed_folder_never_read(case: Case, opened_paths: list[str]) -> None:
    if case.sealed_dir is None:
        pytest.skip("this source has no sealed folder next to it")
    src = case.make_fresh()  # a fresh adapter, so every lazy load happens inside the spy
    for as_of in (START, END, FAR):
        _snapshot_everything(src, case, as_of)
    assert opened_paths, "spy recorded nothing: the patch is not taking effect"
    sealed = str(case.sealed_dir)
    assert not [p for p in opened_paths if p.startswith(sealed)]


def test_sealed_folder_never_named_in_adapter_source() -> None:
    source = Path(filestore.__file__).read_text().lower()
    assert "truth" not in source
