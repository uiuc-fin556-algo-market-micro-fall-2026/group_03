"""Control tools, plus ``analog_search`` (design §8, "Control" and "Analysis").

``propose_estimate`` and ``declare_no_effect`` are the only way an estimate enters the store:

- shape rules (input validation, ``invalid_args``): ``status`` is required and is
  ``estimated`` or ``no_detectable_effect`` (``pending`` belongs to the runtime); ``mean``/``sd``
  are required for ``estimated`` and forbidden otherwise; at least one claim id or price ref;
- existence rules (``rejected``): the outcome, the target and every claim are visible at
  ``as_of``; each price window ends at or before ``as_of`` and has price data.

One estimate per (agent, outcome, target), id ``est_<agent>_<outcome>_<target>``; a later
proposal or null from the same agent is its next version. See docs/decisions.md.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Literal, Self

from pydantic import Field, model_validator

from harness.core.models import (
    ImpactEstimate,
    ImpactTarget,
    NonBlankStr,
    Outcome,
    PriceRef,
    VersionedModel,
)
from harness.core.timeutils import UtcDatetime
from harness.store import StoreError, StoreView
from harness.tools.context import ToolContext
from harness.tools.knowledge import EstimateRow, agent_slug, check_claims_visible
from harness.tools.registry import LookbackInput, Tool, ToolInput, ToolOutput, ToolRejected

# ------------------------------------------------------------------ estimates


class PriceRefIn(ToolInput):
    ticker: NonBlankStr
    start: UtcDatetime
    end: UtcDatetime

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        if self.start > self.end:
            raise ValueError("start must not be after end")
        return self


class _EstimateBase(ToolInput):
    outcome_id: NonBlankStr
    target_id: NonBlankStr
    horizon_days: float = Field(gt=0, description="Horizon of the effect, in days.")
    claim_ids: list[NonBlankStr] = Field(default_factory=list, description="Supporting claims.")
    price_refs: list[PriceRefIn] = Field(
        default_factory=list, description="Price series windows the estimate relies on."
    )


class ProposeIn(_EstimateBase):
    status: Literal["estimated", "no_detectable_effect"]
    mean: float | None = Field(default=None, description="Expected effect; only if estimated.")
    sd: float | None = Field(default=None, gt=0, description="Its spread; only if estimated.")
    method: NonBlankStr = Field(description="How the number was reached, in a few words.")
    rationale: str | None = Field(default=None, description="Why: the causal chain in brief.")

    @model_validator(mode="after")
    def _shape(self) -> Self:
        for name in ("mean", "sd"):
            value = getattr(self, name)
            if self.status == "estimated" and value is None:
                raise ValueError(f"{name} is required when status is 'estimated'")
            if self.status != "estimated" and value is not None:
                raise ValueError(f"{name} must be empty when status is {self.status!r}")
        if not self.claim_ids and not self.price_refs:
            raise ValueError("cite at least one claim_id or a price-data reference (price_refs)")
        return self


class NoEffectIn(_EstimateBase):
    reason: NonBlankStr = Field(description="Why no effect can be detected, in one sentence.")


def _visible(view: StoreView, object_id: str, kind: type[VersionedModel]) -> bool:
    try:
        return isinstance(view.get(object_id), kind)
    except StoreError:
        return False


def _store_estimate(
    ctx: ToolContext,
    as_of: datetime,
    args: _EstimateBase,
    *,
    status: Literal["estimated", "no_detectable_effect"],
    mean: float | None,
    sd: float | None,
    method: str,
    rationale: str | None,
) -> EstimateRow:
    view = ctx.store.objects.as_of(as_of)
    if not _visible(view, args.outcome_id, Outcome):
        raise ToolRejected("rejected", f"unknown outcome {args.outcome_id!r} at {as_of}")
    if not _visible(view, args.target_id, ImpactTarget):
        raise ToolRejected("rejected", f"unknown target {args.target_id!r} at {as_of}")
    check_claims_visible(view, list(args.claim_ids), as_of)
    for ref in args.price_refs:
        if ref.end > as_of:
            raise ToolRejected("rejected", f"price window of {ref.ticker} ends after {as_of}")
        if ctx.data.prices.get_bars(ref.ticker, ref.start, as_of=ref.end).empty:
            raise ToolRejected(
                "rejected", f"no price data for {ref.ticker!r} from {ref.start} to {ref.end}"
            )
    est_id = f"est_{agent_slug(ctx.agent_id)}_{args.outcome_id}_{args.target_id}"
    fields = dict(
        outcome_id=args.outcome_id,
        target_id=args.target_id,
        status=status,
        mean=mean,
        sd=sd,
        horizon=timedelta(days=args.horizon_days),
        claim_ids=list(args.claim_ids),
        price_refs=[PriceRef(**r.model_dump()) for r in args.price_refs],
        method=method,
        rationale=rationale,
        created_by=ctx.agent_id,
    )
    previous = ctx.store.objects.get(est_id)
    if isinstance(previous, ImpactEstimate):
        est = previous.next_version(created_at=ctx.clock.now(), **fields)
    else:
        est = ImpactEstimate.model_validate({"id": est_id, "created_at": ctx.clock.now(), **fields})
    ctx.store.objects.put(est)
    return EstimateRow.of(est)


def propose_estimate(args: ProposeIn, ctx: ToolContext, as_of: datetime) -> EstimateRow:
    return _store_estimate(
        ctx,
        as_of,
        args,
        status=args.status,
        mean=args.mean,
        sd=args.sd,
        method=args.method,
        rationale=args.rationale,
    )


def declare_no_effect(args: NoEffectIn, ctx: ToolContext, as_of: datetime) -> EstimateRow:
    return _store_estimate(
        ctx,
        as_of,
        args,
        status="no_detectable_effect",
        mean=None,
        sd=None,
        method="declare_no_effect",
        rationale=args.reason,
    )


# ------------------------------------------------------------------ done / report / analogs


class DoneIn(ToolInput):
    summary: str | None = Field(default=None, description="What you did, in one or two lines.")


class DoneOut(ToolOutput):
    done: Literal[True] = True
    summary: str | None


def declare_done(args: DoneIn, ctx: ToolContext, as_of: datetime) -> DoneOut:
    return DoneOut(summary=args.summary)


class ReportIn(ToolInput):
    message: NonBlankStr


class ReportOut(ToolOutput):
    delivered: bool
    note: str


def report_to_orchestrator(args: ReportIn, ctx: ToolContext, as_of: datetime) -> ReportOut:
    # Phase 2 has no orchestrator: the call is logged by the registry and goes nowhere else.
    return ReportOut(delivered=False, note="logged; there is no orchestrator in this run")


class AnalogIn(LookbackInput):
    query: str


class AnalogOut(ToolOutput):
    analogs: list[dict[str, str]]
    note: str


def analog_search(args: AnalogIn, ctx: ToolContext, as_of: datetime) -> AnalogOut:
    return AnalogOut(analogs=[], note="no archive of past scenarios yet")


TOOLS = [
    Tool(
        "analog_search",
        "Find historical analogs in the archive of past scenarios.",
        AnalogIn,
        AnalogOut,
        analog_search,
    ),
    Tool(
        "propose_estimate",
        "Propose the conditional effect of an outcome on a target. Give `status`; `mean` and "
        "`sd` only if 'estimated'; cite claim ids or price windows. Prefer declare_no_effect "
        "over a weak number.",
        ProposeIn,
        EstimateRow,
        propose_estimate,
    ),
    Tool(
        "declare_no_effect",
        "Conclude that no effect of the outcome on the target can be detected, with a reason. "
        "This is a result, not a zero.",
        NoEffectIn,
        EstimateRow,
        declare_no_effect,
    ),
    Tool(
        "declare_done",
        "Finish your task. Call this once, when your work is complete.",
        DoneIn,
        DoneOut,
        declare_done,
    ),
    Tool(
        "report_to_orchestrator",
        "Send a short note to the orchestrator (e.g. a conflict or an open question).",
        ReportIn,
        ReportOut,
        report_to_orchestrator,
    ),
]
