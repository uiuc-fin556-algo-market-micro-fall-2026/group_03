"""What the verifier panel did in a run, for the run summary and the report (phase 4d). Code only.

- ``estimates``: the latest version of every proposed estimate, by its latest review's outcome.
  ``awaiting_review`` counts estimates left unverified for budget reasons (user request): they do
  not reach the forecast and are shown as "awaiting review", never as plain pending.
- ``llm_calls``: the judges' calls (reasoning reviewer, independent analyst) and the proposers'
  revision runs, in total and per event that ran a review.
- ``gates_by_role``: per proposing role, how often each gate passed, failed, flagged or was
  skipped (logged now for phase 8's calibration; not used to re-weight roles).
"""

from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any

from harness.core.models import ImpactEstimate, Verification
from harness.store import StoreView
from harness.verify.accepted import is_verifier_estimate, latest_review, role_of


def verification_summary(view: StoreView) -> dict[str, Any]:
    estimates: Counter[str] = Counter()
    for est in view.query(ImpactEstimate):
        if est.created_by is None or is_verifier_estimate(est):
            continue
        last = latest_review(view, est.id, est.version)
        estimates[last.outcome if last is not None else "not_reviewed"] += 1
    reviews: list[Verification] = []
    for v in view.query(Verification):
        reviews += [r for r in view.history(v.id) if isinstance(r, Verification)]
    per_event: dict[str, dict[str, int]] = defaultdict(lambda: {"judges": 0, "revisions": 0})
    gates: dict[str, dict[str, Counter[str]]] = defaultdict(lambda: defaultdict(Counter))
    for r in reviews:
        e = per_event[r.event_id or "none"]
        e["judges"] += r.llm_calls
        e["revisions"] += r.rerun_llm_calls
        if r.subject_kind == "estimate":
            role = role_of(r.proposed_by) or "unknown"
            for g in r.gates:
                gates[role][g.gate][g.status] += 1
    judges = sum(e["judges"] for e in per_event.values())
    revisions = sum(e["revisions"] for e in per_event.values())
    events = len(per_event)
    return {
        "estimates": dict(sorted(estimates.items())),
        "awaiting_review": estimates.get("awaiting_review", 0),
        "escalated": estimates.get("escalated", 0),
        "reviews": len(reviews),
        "outcomes": dict(sorted(Counter(r.outcome for r in reviews).items())),
        "llm_calls": {
            "judges": judges,
            "revisions": revisions,
            "events_with_reviews": events,
            "per_event_mean": (judges + revisions) / events if events else 0.0,
            "per_event": {k: dict(v) for k, v in sorted(per_event.items())},
        },
        "gates_by_role": {
            role: {g: dict(c) for g, c in sorted(by_gate.items())}
            for role, by_gate in sorted(gates.items())
        },
    }
