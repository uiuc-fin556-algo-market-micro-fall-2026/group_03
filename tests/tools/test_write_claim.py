"""write_claim enforces the source rule in code (phase-2.md §2b, CLAUDE.md rule 4)."""

from __future__ import annotations

from typing import Any

import pytest
from tools_samples import AS_OF, make_context

from harness.core.models import Claim
from harness.tools import knowledge
from harness.tools.context import ToolContext
from harness.tools.registry import Registry, ToolResult

QUOTE = "they will open more federal land to oil and gas drilling"


@pytest.fixture
def reg() -> Registry:
    return Registry(knowledge.TOOLS, {"r": frozenset(t.name for t in knowledge.TOOLS)})


def write(reg: Registry, ctx: ToolContext, **kw: Any) -> ToolResult:
    args: dict[str, Any] = {
        "source_id": "doc_0004",
        "quoted_span": QUOTE,
        "text": "Actor R plans to open more federal land to drilling if R wins.",
        "confidence": 0.8,
        "about": ["act_ACT_SENATE_R"],
    } | kw
    return reg.call("r", "write_claim", args, ctx)


def claims(ctx: ToolContext) -> list[Claim]:
    return ctx.store.objects.query(Claim)


def test_valid_claim_is_stored_with_fields_from_the_document(
    reg: Registry, ctx: ToolContext
) -> None:
    res = write(reg, ctx)
    assert res.ok, res.error
    assert res.result is not None
    [claim] = claims(ctx)
    assert res.result["claim_id"] == claim.id
    doc = ctx.data.text.get("doc_0004", as_of=AS_OF)
    assert doc is not None
    assert claim.source_id == "doc_0004"
    assert claim.source_url == doc.source_url
    assert claim.published_at == doc.published_at
    assert claim.retrieved_at == AS_OF
    assert claim.quoted_span == QUOTE
    assert claim.created_by == ctx.agent_id
    assert claim.created_at == ctx.clock.now()
    assert claim.about == ["act_ACT_SENATE_R"] and claim.confidence == 0.8


def test_quote_match_normalises_whitespace(reg: Registry, ctx: ToolContext) -> None:
    res = write(reg, ctx, quoted_span="  they will open more\n federal   land\tto oil ")
    assert res.ok, res.error
    assert claims(ctx)[0].quoted_span == "they will open more federal land to oil"


@pytest.mark.parametrize(
    ("kw", "reason"),
    [
        ({"source_id": "doc_9999"}, "not visible"),  # unknown document
        ({"source_id": "doc_0008", "quoted_span": "annual shareholder meeting"}, "not visible"),
        ({"source_id": "doc_0005"}, "does not appear"),  # wrong document for this quote
        ({"quoted_span": "they will close all federal land"}, "does not appear"),  # not in doc
        ({"quoted_span": "THEY WILL OPEN MORE FEDERAL LAND"}, "does not appear"),  # case matters
        ({"quoted_span": "Sen. Grant Halverstrom pledges to open"}, "does not appear"),  # title
        ({"quoted_span": "federal"}, "at least"),  # too short to prove anything
    ],
)
def test_bad_claims_are_rejected_with_a_reason_and_not_stored(
    reg: Registry, ctx: ToolContext, kw: dict[str, Any], reason: str
) -> None:
    res = write(reg, ctx, **kw)
    assert not res.ok and res.error is not None
    assert res.error.code == "rejected"
    assert reason in res.error.message
    assert claims(ctx) == []
    [rec] = ctx.store.logs.tool_calls()
    assert not rec.ok and "rejected" in (rec.error or "")


def test_future_document_message_does_not_reveal_it_exists(reg: Registry, ctx: ToolContext) -> None:
    future = write(reg, ctx, source_id="doc_0008", quoted_span="annual shareholder meeting")
    unknown = write(reg, ctx, source_id="doc_9999", quoted_span="annual shareholder meeting")
    assert future.error is not None and unknown.error is not None
    assert future.error.message.replace("doc_0008", "X") == unknown.error.message.replace(
        "doc_9999", "X"
    )


@pytest.mark.parametrize(
    "kw",
    [{"confidence": 1.5}, {"confidence": "0.8"}, {"text": " "}, {"about": "act_x"}, {"x": 1}],
)
def test_malformed_arguments_are_invalid_args(
    reg: Registry, ctx: ToolContext, kw: dict[str, Any]
) -> None:
    res = write(reg, ctx, **kw)
    assert res.error is not None and res.error.code == "invalid_args"
    assert claims(ctx) == []


def test_write_claim_takes_no_as_of(reg: Registry, ctx: ToolContext) -> None:
    res = write(reg, ctx, as_of=AS_OF.isoformat())
    assert res.error is not None and res.error.code == "invalid_args"


def test_claim_ids_are_deterministic_per_agent(reg: Registry, run_store: Any) -> None:
    a = make_context(run_store, agent_id="stance_researcher#1")
    b = make_context(run_store, agent_id="stance_researcher#2")
    ids = [
        write(reg, a).result["claim_id"],  # type: ignore[index]
        write(reg, b).result["claim_id"],  # type: ignore[index]
        write(reg, a, quoted_span="oil and gas drilling").result["claim_id"],  # type: ignore[index]
    ]
    assert ids == [
        "clm_stance_researcher-1_001",
        "clm_stance_researcher-2_001",
        "clm_stance_researcher-1_002",
    ]
