"""write_market_claim (phase-4.md §4b): a claim whose source is a passed market-evidence record.

The model writes words and flags; code writes the quote (every number), the source and the
confidence. Beta stays in return per 1.00 change in probability.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from tools_samples import AS_OF, make_context

from harness.core.models import MARKET_BETA_UNITS, Claim, MarketEvidence
from harness.runtime.directives import NEVER_GRANTABLE
from harness.store import RunStore
from harness.tools import default_registry
from harness.tools.context import ToolContext
from harness.tools.permissions import ROLE_PERMISSIONS


def evidence(**kw: Any) -> MarketEvidence:
    base: dict[str, Any] = dict(
        id="mev_tgt_a_C",
        created_at=AS_OF - timedelta(hours=1),
        target_id="tgt_a",
        contract_id="C",
        venue="VENUE_A",
        event_id="evt_market_move_C_x",
        as_of=AS_OF - timedelta(hours=1),
        lookback_start=AS_OF - timedelta(days=60),
        status="passed",
        move_past_threshold=True,
        residual_significant=True,
        placebo_clear=True,
        move_pts=8.0,
        beta=-0.0742,
        se=0.0061,
        t=-12.2,
        p_value=1e-9,
        n=447,
        se_method="hac_hc3",
        hac_lags=5,
        n_windows=4,
        placebo_p=0.005,
        placebo_n=200,
    )
    return MarketEvidence.model_validate(base | kw)


@pytest.fixture
def ctx(tmp_path: Path) -> Iterator[ToolContext]:
    store = RunStore.open(tmp_path / "s.sqlite", scenario_id="scn_test")
    try:
        yield make_context(store, agent_id="market_attributor#1")
    finally:
        store.close()


def call(ctx: ToolContext, **args: Any) -> Any:
    return default_registry().call("market_attributor", "write_market_claim", args, ctx)


def test_a_claim_quotes_the_record_and_cites_it(ctx: ToolContext) -> None:
    ctx.store.objects.put(evidence())
    res = call(
        ctx,
        evidence_id="mev_tgt_a_C",
        text="The target falls when the driver rises, net of the market factor.",
        flags=["few_windows", "few_windows"],
    )
    assert res.ok, res.error
    out = res.result
    claim = ctx.store.objects.get(out["claim_id"])
    assert isinstance(claim, Claim)
    assert claim.source_id == "mev_tgt_a_C@v1"
    assert claim.source_url == "store://market_evidence/mev_tgt_a_C?version=1"
    assert "beta -0.0742 (se 0.0061" in claim.quoted_span and MARKET_BETA_UNITS in claim.quoted_span
    assert "placebo p 0.005 over 200 windows" in claim.quoted_span
    assert claim.text.endswith("Flags: few_windows.") and out["flags"] == ["few_windows"]
    assert claim.confidence == pytest.approx(0.99)  # 1 - max(p, placebo p) = 0.995, capped
    assert claim.about == ["tgt_a", "mkt_C"] and claim.created_by == "market_attributor#1"
    assert claim.published_at == evidence().as_of and claim.retrieved_at == ctx.as_of


def test_the_latest_version_is_cited(ctx: ToolContext) -> None:
    ev = evidence()
    ctx.store.objects.put(ev)
    ctx.store.objects.put(ev.next_version(created_at=AS_OF, as_of=AS_OF, beta=-0.07))
    res = call(ctx, evidence_id="mev_tgt_a_C", text="It holds after the newer data.")
    assert res.ok and res.result["source_id"] == "mev_tgt_a_C@v2"


@pytest.mark.parametrize(
    ("text", "match"),
    [
        ("Beta is -0.074 per unit.", "no decimal"),
        ("It moves 3% on a jump.", "no decimal"),
        ("w " * 121, "at most"),
    ],
)
def test_the_model_cannot_write_numbers(ctx: ToolContext, text: str, match: str) -> None:
    ctx.store.objects.put(evidence())
    res = call(ctx, evidence_id="mev_tgt_a_C", text=text)
    assert not res.ok and match in res.error.message
    assert ctx.store.objects.query(Claim) == []


def test_only_passed_visible_evidence_can_be_cited(ctx: ToolContext) -> None:
    ctx.store.objects.put(
        evidence(
            id="mev_tgt_b_C",
            target_id="tgt_b",
            status="no_detectable_market_evidence",
            placebo_clear=False,
        )
    )
    ctx.store.objects.put(
        evidence(id="mev_tgt_c_C", target_id="tgt_c", created_at=AS_OF + timedelta(hours=2))
    )
    failed = call(ctx, evidence_id="mev_tgt_b_C", text="x")
    assert not failed.ok and "only passed evidence" in failed.error.message
    future = call(ctx, evidence_id="mev_tgt_c_C", text="x")
    assert not future.ok and "not visible" in future.error.message
    unknown = call(ctx, evidence_id="doc_0001", text="x")
    assert not unknown.ok


def test_flags_come_from_a_fixed_list(ctx: ToolContext) -> None:
    ctx.store.objects.put(evidence())
    res = call(ctx, evidence_id="mev_tgt_a_C", text="x", flags=["looks_great"])
    assert not res.ok and res.error.code == "invalid_args"


def test_only_the_attributor_holds_it_and_it_is_never_grantable() -> None:
    holders = [r for r, tools in ROLE_PERMISSIONS.items() if "write_market_claim" in tools]
    assert holders == ["market_attributor"] and "write_market_claim" in NEVER_GRANTABLE
