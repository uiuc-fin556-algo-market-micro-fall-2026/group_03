"""propose_estimate and declare_no_effect (phase-2.md §2b). Null is a result, never 0."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from tools_samples import AS_OF, LATER, make_context

from harness.core.models import Claim, ImpactEstimate, ImpactTarget, Outcome, PriceRef
from harness.store import RunStore
from harness.tools import control
from harness.tools.context import ToolContext
from harness.tools.registry import Registry, ToolResult

OUT, TGT = "out_SENATE_D", "tgt_SYN_ENRG"
EST_ID = "est_impact_analyst-1_out_SENATE_D_tgt_SYN_ENRG"
WINDOW = {"ticker": "SYN_ENRG", "start": "2026-11-02T00:00:00Z", "end": "2026-11-03T12:00:00Z"}


@pytest.fixture
def ctx(run_store: RunStore) -> ToolContext:
    run_store.objects.put(Outcome(id=OUT, created_at=AS_OF, label="C yes", components={"C": True}))
    run_store.objects.put(
        ImpactTarget(id=TGT, created_at=AS_OF, target_id="SYN_ENRG", kind="asset")
    )
    run_store.objects.put(
        Claim(
            id="clm_a",
            created_at=AS_OF,
            text="A supports it.",
            source_id="doc_0005",
            source_url="synthetic://news/doc_0005",
            quoted_span="tighten drilling permits on federal land",
            retrieved_at=AS_OF,
            published_at=AS_OF - timedelta(hours=8),
            confidence=0.8,
            created_by="stance_researcher#1",
        )
    )
    return make_context(run_store, agent_id="impact_analyst#1")


@pytest.fixture
def reg() -> Registry:
    return Registry(control.TOOLS, {"a": frozenset(t.name for t in control.TOOLS)})


def propose(reg: Registry, ctx: ToolContext, **kw: Any) -> ToolResult:
    args: dict[str, Any] = {
        "outcome_id": OUT,
        "target_id": TGT,
        "status": "estimated",
        "mean": -0.05,
        "sd": 0.02,
        "horizon_days": 1.0,
        "claim_ids": ["clm_a"],
        "method": "mechanism",
        "rationale": "tighter permits cut output",
    } | kw
    return reg.call("a", "propose_estimate", args, ctx)


def stored(ctx: ToolContext) -> list[ImpactEstimate]:
    return ctx.store.objects.query(ImpactEstimate)


def test_estimate_is_stored(reg: Registry, ctx: ToolContext) -> None:
    res = propose(reg, ctx)
    assert res.ok, res.error
    [est] = stored(ctx)
    assert est.id == EST_ID and est.version == 1
    assert (est.status, est.mean, est.sd) == ("estimated", -0.05, 0.02)
    assert est.horizon == timedelta(days=1) and est.claim_ids == ["clm_a"]
    assert est.created_by == "impact_analyst#1" and est.created_at == ctx.clock.now()
    assert est.rationale == "tighter permits cut output"
    assert res.result is not None and res.result["estimate_id"] == EST_ID


def test_price_ref_alone_is_enough_support(reg: Registry, ctx: ToolContext) -> None:
    res = propose(reg, ctx, claim_ids=[], price_refs=[WINDOW])
    assert res.ok, res.error
    [est] = stored(ctx)
    assert est.price_refs == [
        PriceRef(ticker="SYN_ENRG", start=AS_OF - timedelta(days=1, hours=12), end=AS_OF)
    ]


def test_second_proposal_is_the_next_version(reg: Registry, ctx: ToolContext) -> None:
    propose(reg, ctx)
    res = propose(reg, ctx, mean=-0.03)
    assert res.ok and res.result is not None and res.result["version"] == 2
    assert [e.mean for e in ctx.store.objects.history(EST_ID)] == [-0.05, -0.03]  # type: ignore[attr-defined]


def test_another_agent_gets_its_own_estimate(
    reg: Registry, run_store: RunStore, ctx: ToolContext
) -> None:
    propose(reg, ctx)
    other = make_context(run_store, agent_id="impact_analyst#2")
    propose(reg, other, mean=-0.08)
    assert {e.created_by for e in stored(ctx)} == {"impact_analyst#1", "impact_analyst#2"}


@pytest.mark.parametrize(
    ("kw", "message"),
    [
        ({"status": "pending"}, "status"),  # pending belongs to the runtime
        ({"mean": None}, "mean"),  # estimated needs numbers
        ({"sd": None}, "sd"),
        ({"sd": 0.0}, "sd"),
        ({"status": "no_detectable_effect"}, "mean"),  # a null may not carry numbers
        ({"claim_ids": [], "price_refs": []}, "claim_id or a price"),
        ({"horizon_days": 0}, "horizon_days"),
        ({"mean": "-0.05"}, "mean"),
    ],
)
def test_shape_rules_are_invalid_args(
    reg: Registry, ctx: ToolContext, kw: dict[str, Any], message: str
) -> None:
    res = propose(reg, ctx, **kw)
    assert res.error is not None and res.error.code == "invalid_args", res
    assert message in res.error.message
    assert stored(ctx) == []


def test_status_is_required(reg: Registry, ctx: ToolContext) -> None:
    args = {"outcome_id": OUT, "target_id": TGT, "mean": -0.05, "sd": 0.02}
    args |= {"horizon_days": 1.0, "claim_ids": ["clm_a"], "method": "m"}
    res = reg.call("a", "propose_estimate", args, ctx)
    assert res.error is not None and res.error.code == "invalid_args"
    assert "status" in res.error.message


@pytest.mark.parametrize(
    ("kw", "message"),
    [
        ({"claim_ids": ["clm_missing"]}, "clm_missing"),
        ({"outcome_id": "out_nope"}, "unknown outcome"),
        ({"target_id": "tgt_nope"}, "unknown target"),
        ({"outcome_id": "zzz"}, "unknown outcome"),
        ({"claim_ids": [], "price_refs": [WINDOW | {"end": LATER.isoformat()}]}, "after"),
        ({"claim_ids": [], "price_refs": [WINDOW | {"ticker": "NOPE"}]}, "no price data"),
        (
            {
                "claim_ids": [],
                "price_refs": [WINDOW | {"start": WINDOW["end"], "end": "2026-11-02T00:00:00Z"}],
            },
            "start",
        ),
    ],
)
def test_existence_rules_are_rejected(
    reg: Registry, ctx: ToolContext, kw: dict[str, Any], message: str
) -> None:
    res = propose(reg, ctx, **kw)
    assert res.error is not None and message in res.error.message
    assert res.error.code in ("rejected", "invalid_args")
    assert stored(ctx) == []


def test_declare_no_effect_stores_a_null_with_its_reason(reg: Registry, ctx: ToolContext) -> None:
    res = reg.call(
        "a",
        "declare_no_effect",
        {
            "outcome_id": OUT,
            "target_id": TGT,
            "reason": "no source links them",
            "horizon_days": 1.0,
        },
        ctx,
    )
    assert res.ok, res.error
    [est] = stored(ctx)
    assert est.status == "no_detectable_effect"
    assert est.mean is None and est.sd is None
    assert est.rationale == "no source links them"
    assert est.method == "declare_no_effect"
    assert res.result is not None
    assert res.result["mean"] is None and res.result["status"] == "no_detectable_effect"
    raw = ctx.store.db.read("SELECT body FROM impact_estimates")[0][0]
    assert '"mean":null' in raw and '"mean":0' not in raw


def test_declare_no_effect_after_an_estimate_revises_it(reg: Registry, ctx: ToolContext) -> None:
    propose(reg, ctx)
    reg.call(
        "a",
        "declare_no_effect",
        {
            "outcome_id": OUT,
            "target_id": TGT,
            "reason": "on reflection, too weak",
            "horizon_days": 1.0,
        },
        ctx,
    )
    history = ctx.store.objects.history(EST_ID)
    assert [e.status for e in history] == ["estimated", "no_detectable_effect"]  # type: ignore[attr-defined]


@pytest.mark.parametrize(
    "kw",
    [{"reason": " "}, {"reason": None}, {"claim_ids": ["clm_missing"]}, {"target_id": "tgt_nope"}],
)
def test_declare_no_effect_rejections(reg: Registry, ctx: ToolContext, kw: dict[str, Any]) -> None:
    args = {"outcome_id": OUT, "target_id": TGT, "reason": "r", "horizon_days": 1.0} | kw
    args = {k: v for k, v in args.items() if v is not None}
    res = reg.call("a", "declare_no_effect", args, ctx)
    assert not res.ok and stored(ctx) == []
