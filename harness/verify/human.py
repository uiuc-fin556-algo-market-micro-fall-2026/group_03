"""Human review of escalations (phase 5g). Plain code, no LLM.

An escalation (the ``escalations`` log, written by the verifier panel) links the subject version
under review (``<subject id>@v<n>``) and the review that escalated it (``<ver id>@v<m>``). A person
resolves it with a verdict, applied by the replay worker as an operator action
(:mod:`harness.runtime.operator`):

- **accept**: a new version of the subject's review with outcome ``accepted``, the escalated
  review's gates kept, and a ``human_review`` gate (kind ``human``). The forecast then uses that
  version. ASSUMPTION (approved): refused when a **code** gate failed in the escalated review
  (the ``escalation`` gate, which only says why it was escalated, is not counted): what code
  enforces is not overruled by hand, so only reject is possible then.
- **reject**: the same, with outcome ``rejected`` (final). The version never reaches the forecast;
  the cell keeps its earlier accepted version, or its status (never a 0).

An escalation's status at a time: ``accepted`` / ``rejected`` once a verdict on its subject version
is visible; ``superseded`` when the subject has a newer version (nothing left to decide); else
``open``. Every escalation of one subject version is settled by one verdict.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Final, Literal

from harness.core.models import GateResult, Verification
from harness.store import EscalationRecord, StoreView
from harness.verify.accepted import reviews

HUMAN_GATE: Final = "human_review"
NOT_COUNTED = frozenset({"escalation"})  # the gate that records why it was escalated
_LINK = re.compile(r"^(\S+)@v(\d+)$")

EscalationStatus = Literal["open", "accepted", "rejected", "superseded"]
Decision = Literal["accept", "reject"]


def parse_link(link: str) -> tuple[str, int] | None:
    m = _LINK.match(link)
    return (m.group(1), int(m.group(2))) if m else None


@dataclass(frozen=True)
class EscalationState:
    status: EscalationStatus
    subject_id: str
    subject_version: int
    review: Verification | None  # the review that escalated it
    verdict: Verification | None  # the person's verdict, once given
    latest_version: int | None  # the subject's newest version at this time

    @property
    def code_failures(self) -> list[str]:
        """Code gates that failed in the escalated review (accept is refused when any did)."""
        if self.review is None:
            return []
        return [
            g.gate
            for g in self.review.gates
            if g.kind == "code" and g.status == "fail" and g.gate not in NOT_COUNTED
        ]

    @property
    def failed_gates(self) -> list[GateResult]:
        """The escalated review's gates that did not pass (the reviewers' reasons)."""
        if self.review is None:
            return []
        return [g for g in self.review.gates if g.status in ("fail", "flag")]


def verdict_on(view: StoreView, subject_id: str, version: int) -> Verification | None:
    """The person's verdict on one subject version, if one is visible."""
    for r in reversed(reviews(view, subject_id)):
        if r.subject_version == version and any(g.gate == HUMAN_GATE for g in r.gates):
            return r
    return None


def escalation_state(view: StoreView, esc: EscalationRecord) -> EscalationState | None:
    """The escalation's status in ``view``; None when its links name no subject version."""
    subject = parse_link(esc.links[0]) if esc.links else None
    if subject is None:
        return None
    subject_id, version = subject
    review: Verification | None = None
    ref = parse_link(esc.links[1]) if len(esc.links) > 1 else None
    if ref is not None:
        found = view.get(ref[0], ref[1])
        review = found if isinstance(found, Verification) else None
    latest = view.get(subject_id)
    latest_version = getattr(latest, "version", None)
    verdict = verdict_on(view, subject_id, version)
    status: EscalationStatus
    if verdict is not None:
        status = "accepted" if verdict.outcome == "accepted" else "rejected"
    elif latest_version is not None and latest_version > version:
        status = "superseded"
    else:
        status = "open"
    return EscalationState(status, subject_id, version, review, verdict, latest_version)


def check_resolution(state: EscalationState | None, esc_id: str, decision: Decision) -> list[str]:
    """Why this verdict can't be given now (empty: it can)."""
    if state is None:
        return [f"{esc_id} names no subject version to decide on"]
    if state.status == "superseded":
        return [
            f"{esc_id} is superseded: {state.subject_id} has version {state.latest_version} now, "
            f"after the escalated version {state.subject_version}; nothing left to decide"
        ]
    if state.status != "open":
        return [f"{esc_id} is already resolved ({state.status})"]
    if state.review is None:
        return [f"the review that escalated {esc_id} is not visible"]
    if decision == "accept" and state.code_failures:
        return [
            f"accept refused: code gate(s) failed in the escalated review "
            f"({', '.join(state.code_failures)}); only reject is possible"
        ]
    return []


def verdict_review(
    view: StoreView,
    state: EscalationState,
    *,
    decision: Decision,
    reason: str,
    esc_id: str,
    event_id: str,
    at: datetime,
    by: str = "user",
) -> Verification:
    """The new review version that records the person's verdict (not yet stored)."""
    assert state.review is not None
    latest = view.get(state.review.id)
    assert isinstance(latest, Verification)
    gate = GateResult(
        gate=HUMAN_GATE,
        kind="human",
        status="pass" if decision == "accept" else "fail",
        reasons=[reason],
        # operator_marker: not a panel review, so the panel's same-gate streaks skip it
        details={"by": by, "escalation_id": esc_id, "decision": decision, "operator_marker": True},
    )
    words = "accepted" if decision == "accept" else "rejected"
    return latest.next_version(
        created_at=at,
        as_of=at,
        event_id=event_id,
        subject_version=state.subject_version,
        change=state.review.change,
        change_sd=state.review.change_sd,
        gates=[*state.review.gates, gate],
        outcome="accepted" if decision == "accept" else "rejected",
        reasons=[f"{words} in human review by {by}: {reason}"],
        llm_calls=0,
        rerun_llm_calls=0,
    )
