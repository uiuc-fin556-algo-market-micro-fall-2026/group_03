"""Market, target and research tools on the mini fixture, through the registry."""

from __future__ import annotations

import contextlib
from datetime import datetime, timedelta
from typing import Any

import pytest
from tools_samples import AS_OF, EARLIER, LATER

from harness.tools import market, research, target
from harness.tools.context import ToolContext
from harness.tools.registry import Registry, ToolResult

DATA_TOOLS = [*market.TOOLS, *target.TOOLS, *research.TOOLS]
START = (AS_OF - timedelta(days=3)).isoformat()


@pytest.fixture
def reg() -> Registry:
    return Registry(DATA_TOOLS, {"tester": frozenset(t.name for t in DATA_TOOLS)})


def call(reg: Registry, ctx: ToolContext, name: str, **args: Any) -> ToolResult:
    return reg.call("tester", name, args, ctx)


def ok(res: ToolResult) -> dict[str, Any]:
    assert res.ok, res.error
    assert res.result is not None
    return res.result


def ts(value: str) -> datetime:
    return datetime.fromisoformat(value)


# ------------------------------------------------------------------ market


def test_snapshot_gives_each_venue_with_mid(reg: Registry, ctx: ToolContext) -> None:
    out = ok(call(reg, ctx, "get_market_snapshot", contract_id="HOUSE_D"))
    venues = [q["venue"] for q in out["quotes"]]
    assert venues == ["VENUE_A", "VENUE_B"]
    for q in out["quotes"]:
        assert ts(q["ts"]) <= AS_OF
        assert q["mid"] == pytest.approx((q["bid"] + q["ask"]) / 2)


def test_snapshot_look_back_sees_older_quotes(reg: Registry, ctx: ToolContext) -> None:
    out = ok(
        call(reg, ctx, "get_market_snapshot", contract_id="HOUSE_D", as_of=EARLIER.isoformat())
    )
    assert all(ts(q["ts"]) <= EARLIER for q in out["quotes"])


def test_snapshot_of_unknown_contract_is_empty(reg: Registry, ctx: ToolContext) -> None:
    assert ok(call(reg, ctx, "get_market_snapshot", contract_id="NOPE"))["quotes"] == []


def test_history_keeps_the_most_recent_rows_newest_first(reg: Registry, ctx: ToolContext) -> None:
    out = ok(call(reg, ctx, "get_market_history", contract_id="HOUSE_D", start=START, limit=5))
    assert out["rows_total"] > 5 and len(out["rows"]) == 5
    times = [ts(r["ts"]) for r in out["rows"]]
    assert times == sorted(times, reverse=True) and times[0] == AS_OF
    full = call(reg, ctx, "get_market_history", contract_id="HOUSE_D", start=START)
    # Over the size limit: truncation drops the oldest rows, never the newest.
    assert full.truncated
    assert [r["ts"] for r in ok(full)["rows"][:5]] == [r["ts"] for r in out["rows"]]


def test_history_venue_filter(reg: Registry, ctx: ToolContext) -> None:
    out = ok(
        call(reg, ctx, "get_market_history", contract_id="HOUSE_D", start=START, venue="VENUE_B")
    )
    assert out["rows"] and {r["venue"] for r in out["rows"]} == {"VENUE_B"}


def test_search_markets(reg: Registry, ctx: ToolContext) -> None:
    out = ok(call(reg, ctx, "search_markets", query="HOUSE_D"))
    assert {(c["contract_id"], c["venue"]) for c in out["contracts"]} == {
        ("HOUSE_D", "VENUE_A"),
        ("HOUSE_D", "VENUE_B"),
    }
    assert all(c["resolution"] is None for c in out["contracts"])  # not resolved at AS_OF


# ------------------------------------------------------------------ target


def test_price_history(reg: Registry, ctx: ToolContext) -> None:
    out = ok(call(reg, ctx, "get_price_history", ticker="SYN_ENRG", start=START))
    assert out["rows"] and out["rows_total"] == len(out["rows"])
    times = [ts(r["ts"]) for r in out["rows"]]
    assert times == sorted(times, reverse=True) and times[0] <= AS_OF
    assert set(out["rows"][0]) == {"ts", "open", "high", "low", "close", "volume"}


def test_price_history_of_unknown_ticker_is_empty(reg: Registry, ctx: ToolContext) -> None:
    out = ok(call(reg, ctx, "get_price_history", ticker="NOPE", start=START))
    assert out == {"ticker": "NOPE", "rows_total": 0, "rows": []}


def test_factor_returns(reg: Registry, ctx: ToolContext) -> None:
    out = ok(call(reg, ctx, "get_factor_returns", factor_ids=["MKT"], start=START, limit=3))
    assert len(out["rows"]) == 3 and {r["factor_id"] for r in out["rows"]} == {"MKT"}
    bad = call(reg, ctx, "get_factor_returns", factor_ids=[], start=START)
    assert bad.error is not None and bad.error.code == "invalid_args"


def test_company_lookup_by_id_and_by_query(reg: Registry, ctx: ToolContext) -> None:
    by_id = ok(call(reg, ctx, "company_lookup", entity_id="CO_SYN_ENRG"))
    assert [e["name"] for e in by_id["entities"]] == ["Synthetic Petroleum Corp"]
    assert ok(call(reg, ctx, "company_lookup", entity_id="NOPE"))["entities"] == []
    by_query = ok(call(reg, ctx, "company_lookup", query="Synthetic", kind="company"))
    assert by_query["entities"] and all(e["kind"] == "company" for e in by_query["entities"])


@pytest.mark.parametrize("args", [{}, {"entity_id": "CO_SYN_ENRG", "query": "Synthetic"}])
def test_company_lookup_needs_exactly_one_key(
    reg: Registry, ctx: ToolContext, args: dict[str, Any]
) -> None:
    res = call(reg, ctx, "company_lookup", **args)
    assert res.error is not None and res.error.code == "invalid_args"


# ------------------------------------------------------------------ research


def test_news_feed_sees_only_published_documents(reg: Registry, ctx: ToolContext) -> None:
    res = call(reg, ctx, "news_feed_query", query="", limit=20)
    ids = {d["doc_id"] for d in ok(res)["documents"]}
    assert ids == {f"doc_000{i}" for i in range(1, 8)}  # doc_0008 is published at 12:21
    assert all(ts(d["published_at"]) <= AS_OF for d in ok(res)["documents"])


def test_news_feed_actor_filter_and_limit(reg: Registry, ctx: ToolContext) -> None:
    out = ok(call(reg, ctx, "news_feed_query", query="", actor_id="ACT_SENATE_R"))
    assert [d["doc_id"] for d in out["documents"]] == ["doc_0006", "doc_0004"]  # newest first
    assert len(ok(call(reg, ctx, "news_feed_query", query="", limit=2))["documents"]) == 2


def test_web_search_maps_to_text_search(reg: Registry, ctx: ToolContext) -> None:
    out = ok(call(reg, ctx, "web_search", query="federal land"))
    assert [d["doc_id"] for d in out["documents"]] == ["doc_0005", "doc_0004"]
    assert ok(call(reg, ctx, "web_search", query="federal land zzz"))["documents"] == []
    assert "snippet" in out["documents"][0]


def test_fetch_page_returns_full_text(reg: Registry, ctx: ToolContext) -> None:
    out = ok(call(reg, ctx, "fetch_page", doc_id="doc_0005"))
    full = ctx.data.text.get("doc_0005", as_of=AS_OF)
    assert full is not None and out["text"] == full.text
    assert out["source_url"] == full.source_url


@pytest.mark.parametrize("doc_id", ["doc_0008", "doc_9999"])
def test_fetch_page_of_future_or_unknown_doc_is_not_found(
    reg: Registry, ctx: ToolContext, doc_id: str
) -> None:
    res = call(reg, ctx, "fetch_page", doc_id=doc_id)
    assert res.error is not None and res.error.code == "not_found"
    # The message is the same whether the document is future or unknown.
    assert res.error.message == f"no document {doc_id!r} visible at {AS_OF}"


def test_fetch_page_clipped_cannot_reach_the_future(reg: Registry, ctx: ToolContext) -> None:
    res = call(reg, ctx, "fetch_page", doc_id="doc_0008", as_of=LATER.isoformat())
    assert res.as_of_clipped and res.error is not None and res.error.code == "not_found"


@pytest.mark.parametrize("name", ["news_feed_query", "web_search", "fetch_page"])
def test_research_results_are_marked_untrusted(reg: Registry, ctx: ToolContext, name: str) -> None:
    args = {"doc_id": "doc_0005"} if name == "fetch_page" else {"query": ""}
    res = call(reg, ctx, name, **args)
    assert res.ok and res.untrusted_content and res.notice


@pytest.mark.parametrize("name", ["get_market_snapshot", "get_price_history", "company_lookup"])
def test_data_results_are_not_marked_untrusted(reg: Registry, ctx: ToolContext, name: str) -> None:
    args: dict[str, Any] = {
        "get_market_snapshot": {"contract_id": "HOUSE_D"},
        "get_price_history": {"ticker": "SYN_ENRG", "start": START},
        "company_lookup": {"entity_id": "CO_SYN_ENRG"},
    }[name]
    res = call(reg, ctx, name, **args)
    assert res.ok and not res.untrusted_content and res.notice is None


@pytest.mark.parametrize("name", ["filings_search", "voting_record"])
def test_placeholder_tools_are_not_available(reg: Registry, ctx: ToolContext, name: str) -> None:
    res = call(reg, ctx, name, query="anything")
    assert res.error is not None and res.error.code == "not_available"
    assert "not available for this dataset" in res.error.message


# ------------------------------------------------------------------ point in time, all tools


SWEEP: list[tuple[str, dict[str, Any]]] = [
    ("get_market_snapshot", {"contract_id": "HOUSE_D"}),
    ("get_market_history", {"contract_id": "SENATE_D", "start": START}),
    ("search_markets", {"query": ""}),
    ("get_price_history", {"ticker": "SYN_XXUT", "start": START}),
    ("get_factor_returns", {"factor_ids": ["MKT", "RATES"], "start": START}),
    ("company_lookup", {"query": "Synthetic"}),
    ("news_feed_query", {"query": "", "limit": 20}),
    ("web_search", {"query": "", "limit": 20}),
    ("fetch_page", {"doc_id": "doc_0007"}),
]


def _datetimes(node: Any) -> list[datetime]:
    found: list[datetime] = []
    if isinstance(node, dict):
        for v in node.values():
            found += _datetimes(v)
    elif isinstance(node, list):
        for v in node:
            found += _datetimes(v)
    elif isinstance(node, str) and len(node) >= 20 and node[4] == "-" and "T" in node:
        with contextlib.suppress(ValueError):
            found.append(datetime.fromisoformat(node))
    return found


@pytest.mark.parametrize(("name", "args"), SWEEP, ids=[n for n, _ in SWEEP])
def test_no_result_is_stamped_after_as_of_even_when_asking_later(
    reg: Registry, ctx: ToolContext, name: str, args: dict[str, Any]
) -> None:
    res = call(reg, ctx, name, **args, as_of=LATER.isoformat())
    assert res.ok and res.as_of_clipped and res.as_of == AS_OF
    stamps = _datetimes(res.result)
    # `resolves_at` of a contract is a schedule, not an observation; it may lie ahead.
    if name == "search_markets":
        stamps = [ts(c["opens_at"]) for c in res.result["contracts"]]  # type: ignore[index]
    assert all(t <= AS_OF for t in stamps), [t for t in stamps if t > AS_OF]


# ------------------------------------------------------------------ result size (2e)


def test_search_defaults_fit_untruncated(reg: Registry, ctx: ToolContext) -> None:
    import json

    from harness.tools.registry import DEFAULT_MAX_RESULT_CHARS

    res = call(reg, ctx, "news_feed_query", query="")
    docs = ok(res)["documents"]
    assert len(docs) == 5 and not res.truncated
    assert all(len(d["snippet"]) <= 121 for d in docs)  # 120 characters plus an ellipsis
    assert len(json.dumps(res.result)) < DEFAULT_MAX_RESULT_CHARS == 4000


def test_search_limit_is_capped_at_20(reg: Registry, ctx: ToolContext) -> None:
    res = call(reg, ctx, "web_search", query="", limit=21)
    assert res.error is not None and res.error.code == "invalid_args"
