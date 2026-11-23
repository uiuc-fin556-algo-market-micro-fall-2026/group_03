"""What may reach the forecast once verification is on (phase-4.md §4d). Plain code.

- An estimate reaches the forecast at its latest version with an ``accepted`` review; if a newer
  version is under review, awaiting review or escalated, the cell keeps that accepted version.
  An estimate with no accepted version does not reach the forecast at all. Runtime placeholders
  (``pending`` estimates written by code, ``created_by`` None) pass through: they carry no number.
  Estimates of the independent double-estimate instances never reach it (they are not proposals).
- Market evidence reaches it only at its latest version: when that version passed the
  attributor's tests it needs an ``accepted`` review, else the id is left out; evidence that did
  not pass is never combined anyway and needs no review.

Estimates without an accepted version are reported by their latest review's outcome, so a cell
held back for budget reasons reads "awaiting review" and never plain "pending".

**Operator flags** (phase 5e, :func:`hold_flagged`): an estimate that cites a claim with an active
:class:`~harness.core.models.ClaimFlag` never reaches the forecast, whatever version and whether or
not verification is on; it is held as ``in_review`` until it is re-reviewed without the claim or
the flag is withdrawn. A cell left with no usable estimate reads "in review" (or "no detectable
effect" when its other estimates are nulls), never a number.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass, field

from harness.core.models import ClaimFlag, ImpactEstimate, MarketEvidence, Verification
from harness.quant.aggregate import Held, HeldState
from harness.store import StoreView
from harness.store.objects import StoreError

VERIFIER_ROLES = ("independent_analyst", "reasoning_reviewer")


def verification_id(subject_id: str) -> str:
    """``ver_<subject id>``, e.g. ``ver_est_impact_analyst-1_out_x_tgt_y``."""
    return f"ver_{subject_id}"


def role_of(agent_id: str | None) -> str | None:
    return agent_id.split("#", 1)[0] if agent_id else None


def is_verifier_estimate(est: ImpactEstimate) -> bool:
    return role_of(est.created_by) in VERIFIER_ROLES


def reviews(view: StoreView, subject_id: str) -> list[Verification]:
    try:
        rows = view.history(verification_id(subject_id))
    except StoreError:
        return []
    return [r for r in rows if isinstance(r, Verification) and r.subject_id == subject_id]


def latest_review(
    view: StoreView, subject_id: str, version: int | None = None
) -> Verification | None:
    rows = [r for r in reviews(view, subject_id) if version is None or r.subject_version == version]
    return rows[-1] if rows else None


def accepted_versions(view: StoreView, subject_id: str) -> set[int]:
    """Versions with an accepted review, less those a person rejected since (phase 5g: a
    version accepted once, escalated later and rejected in human review never counts)."""
    rows = reviews(view, subject_id)
    latest = {r.subject_version: r.outcome for r in rows}  # oldest first: the last one wins
    return {
        r.subject_version
        for r in rows
        if r.outcome == "accepted" and latest[r.subject_version] != "rejected"
    }


def accepted_estimate(
    view: StoreView, est_id: str, *, below_version: int | None = None
) -> ImpactEstimate | None:
    """The latest accepted version of ``est_id`` (below ``below_version`` if given)."""
    ok = sorted(
        v for v in accepted_versions(view, est_id) if below_version is None or v < below_version
    )
    if not ok:
        return None
    found = view.get(est_id, ok[-1])
    return found if isinstance(found, ImpactEstimate) else None


@dataclass(frozen=True)
class AcceptedEstimates:
    estimates: list[ImpactEstimate]  # what reaches the forecast
    awaiting_review: list[ImpactEstimate] = field(default_factory=list)  # budget: LLM gate not run
    escalated: list[ImpactEstimate] = field(default_factory=list)  # in the human review queue
    rejected: list[ImpactEstimate] = field(default_factory=list)  # rejected in human review (5g)
    in_review: list[ImpactEstimate] = field(default_factory=list)  # newest version not yet accepted


def accepted_estimates(view: StoreView, latest: Sequence[ImpactEstimate]) -> AcceptedEstimates:
    """Split the latest visible estimates into what reaches the forecast and what is held back."""
    out: list[ImpactEstimate] = []
    awaiting: list[ImpactEstimate] = []
    escalated: list[ImpactEstimate] = []
    rejected: list[ImpactEstimate] = []
    in_review: list[ImpactEstimate] = []
    for est in latest:
        if is_verifier_estimate(est):
            continue
        if est.created_by is None:  # a runtime placeholder: no number, nothing to verify
            out.append(est)
            continue
        ok = accepted_versions(view, est.id)
        if est.version in ok:
            out.append(est)
            continue
        last = latest_review(view, est.id, est.version)
        held = accepted_estimate(view, est.id, below_version=est.version)
        if held is not None:
            out.append(held)
        if last is not None and last.outcome == "awaiting_review":
            awaiting.append(est)
        elif last is not None and last.outcome == "escalated":
            escalated.append(est)
        elif last is not None and last.outcome == "rejected":
            rejected.append(est)
        else:
            in_review.append(est)
    return AcceptedEstimates(
        out, awaiting_review=awaiting, escalated=escalated, rejected=rejected, in_review=in_review
    )


def accepted_evidence(view: StoreView, latest: Sequence[MarketEvidence]) -> list[MarketEvidence]:
    """Latest market evidence versions that may be combined: passed ones need an accepted review."""
    out = []
    for m in latest:
        if m.status != "passed":
            out.append(m)  # never combined (4c ignores it); kept so the latest version is known
        elif m.version in accepted_versions(view, m.id):
            out.append(m)
    return out


def claim_flags(view: StoreView) -> dict[str, ClaimFlag]:
    """Claim id -> its active flag at the view's time. A store from before phase 5e has no flag
    table: no flags."""
    try:
        found = view.query(ClaimFlag)
    except sqlite3.OperationalError as exc:
        if "no such table" in str(exc):
            return {}
        raise
    return {f.claim_id: f for f in found if f.active}


def flagged_citations(est: ImpactEstimate, flags: dict[str, ClaimFlag]) -> list[str]:
    return [c for c in dict.fromkeys(est.claim_ids) if c in flags]


def hold_flagged(
    view: StoreView, estimates: Sequence[ImpactEstimate], held: Sequence[Held] = ()
) -> tuple[list[ImpactEstimate], list[Held]]:
    """Drop every estimate citing a flagged claim; record it as held ``in_review``."""
    flags = claim_flags(view)
    if not flags:
        return list(estimates), list(held)
    keep: list[ImpactEstimate] = []
    out = list(held)
    seen = {h.estimate_id for h in out}
    for e in estimates:
        if flagged_citations(e, flags):
            if e.id not in seen:
                out.append(Held(e.id, e.outcome_id, e.target_id, "in_review"))
                seen.add(e.id)
            continue
        keep.append(e)
    return keep, out


def verified_inputs(
    view: StoreView, latest: Sequence[ImpactEstimate]
) -> tuple[list[ImpactEstimate], list[Held]]:
    """The estimates the aggregator may use and the ones held back, as :class:`Held` rows."""
    split = accepted_estimates(view, latest)
    groups: tuple[tuple[HeldState, list[ImpactEstimate]], ...] = (
        ("awaiting_review", split.awaiting_review),
        ("escalated", split.escalated),
        ("rejected", split.rejected),
        ("in_review", split.in_review),
    )
    held = [Held(e.id, e.outcome_id, e.target_id, state) for state, group in groups for e in group]
    return split.estimates, held
