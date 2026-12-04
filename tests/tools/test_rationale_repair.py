"""7c v2 research.repair_rationale_ids: shortened claim ids are written out, and a rationale that
would fail the rationale_ids gate is refused at proposal (so it never reaches review rounds)."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from typing import Any

import pytest
from test_estimate_tools import EST_ID, OUT, TGT
from test_estimate_tools import ctx as ctx  # noqa: F401
from tools_samples import AS_OF

from harness.core.models import Claim, ImpactEstimate
from harness.core.scenario_config import ResearchSettings
from harness.tools import control
from harness.tools.context import ToolContext
from harness.tools.control import expand_short_claim_ids
from harness.tools.registry import Registry, ToolResult

ON = ResearchSettings(repair_rationale_ids=True)
C1, C2 = "clm_stance_researcher-5_001", "clm_stance_researcher-6_017"


@pytest.mark.parametrize(
    ("text", "cited", "expected"),
    [
        ("see clm_5_001.", [C1, C2], f"see {C1}."),
        ("see clm_017", [C1, C2], f"see {C2}"),
        ("see clm_001", [C1, "clm_stance_researcher-7_001"], "see clm_001"),  # two match
        ("see clm_9_009", [C1], "see clm_9_009"),  # none match
        (f"see {C1} and clm_a", [C1, "clm_a"], f"see {C1} and clm_a"),  # full ids unchanged
    ],
)
def test_expand_short_claim_ids(text: str, cited: list[str], expected: str) -> None:
    assert expand_short_claim_ids(text, cited) == expected


@pytest.fixture
def reg() -> Registry:
    return Registry(control.TOOLS, {"a": frozenset(t.name for t in control.TOOLS)})


def _claims(ctx: ToolContext) -> None:
    for i, cid in enumerate((C1, C2)):
        ctx.store.objects.put(
            Claim(
                id=cid,
                created_at=AS_OF,
                text="A supports it.",
                source_id=f"doc_000{i + 5}",
                source_url=f"synthetic://news/doc_000{i + 5}",
                quoted_span="tighten drilling permits on federal land",
                retrieved_at=AS_OF,
                published_at=AS_OF - timedelta(hours=8),
                confidence=0.8,
                created_by="stance_researcher#5",
            )
        )


def _null(reg: Registry, ctx: ToolContext, reason: str, on: bool = True) -> ToolResult:
    args: dict[str, Any] = {
        "outcome_id": OUT,
        "target_id": TGT,
        "horizon_days": 1.0,
        "claim_ids": [C1, C2],
        "reason": reason,
    }
    return reg.call("a", "declare_no_effect", args, replace(ctx, research=ON) if on else ctx)


def test_a_short_id_is_written_out_in_the_stored_rationale(reg: Registry, ctx: ToolContext) -> None:
    _claims(ctx)
    res = _null(reg, ctx, "Neither clm_5_001 nor clm_017 names the target.")
    assert res.ok, res.error
    est = ctx.store.objects.get(EST_ID)
    assert isinstance(est, ImpactEstimate)
    assert est.rationale == f"Neither {C1} nor {C2} names the target."


def test_a_rationale_that_would_fail_the_gate_is_refused_now(
    reg: Registry, ctx: ToolContext
) -> None:
    _claims(ctx)
    res = _null(reg, ctx, "Only clm_a points the other way.")  # visible, not cited
    assert not res.ok and res.error is not None
    assert "rationale:" in res.error.message and "does not cite it" in res.error.message
    assert ctx.store.objects.get(EST_ID) is None
    res = _null(reg, ctx, "clm_3_003 says so.")  # matches no cited claim
    assert not res.ok and res.error is not None and "does not exist" in res.error.message


def test_off_stores_the_rationale_as_written(reg: Registry, ctx: ToolContext) -> None:
    _claims(ctx)
    assert _null(reg, ctx, "Neither clm_5_001 nor clm_a.", on=False).ok
    est = ctx.store.objects.get(EST_ID)
    assert isinstance(est, ImpactEstimate) and est.rationale == "Neither clm_5_001 nor clm_a."
