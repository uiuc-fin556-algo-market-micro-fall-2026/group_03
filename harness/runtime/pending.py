"""Pending cells at the heartbeat (phase 5g).

A *pending cell* is an outcome x target cell whose every current estimate is ``pending`` (verifier
estimates left out): in practice the runtime placeholder the opening pass wrote for a cell its
analyst left without an estimate (an ``llm_error``, the budget, or no answer). The heartbeat puts
these cells before its usual refresh of the oldest estimate, so the orchestrators research them.

A cell gets at most :data:`MAX_PENDING_RETRIES` heartbeat attempts. An attempt is an executed
``spawn`` / ``rerun`` of an impact analyst whose scope covers the cell, issued by an orchestrator
(rule, LLM or fallback) for a heartbeat event before this one. A directive skipped for the budget
is a ``noop`` and is not an attempt. After that the cell stays pending: its placeholder gets a new
version whose rationale says "retries exhausted" (:func:`mark_exhausted`), and no heartbeat tags
it again. Everything here is read from the store, so a resumed replay counts the same.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from harness.core.models import Event, ImpactEstimate
from harness.runtime.instances import RoleRegistry
from harness.store import RunStore, StoreView
from harness.verify.accepted import is_verifier_estimate

# ASSUMPTION (5g, approved): heartbeat re-research attempts per pending cell.
MAX_PENDING_RETRIES = 2
EXHAUSTED = "retries exhausted"
ORCHESTRATOR_SOURCES = frozenset({"rule", "llm", "rule_fallback"})


@dataclass(frozen=True)
class PendingCell:
    outcome_id: str
    target_id: str
    estimate_id: str  # the cell's placeholder (or its first pending estimate)
    reason: str | None
    attempts: int

    @property
    def exhausted(self) -> bool:
        return self.attempts >= MAX_PENDING_RETRIES

    @property
    def key(self) -> str:
        return f"{self.outcome_id}|{self.target_id}"

    @classmethod
    def from_summary(cls, s: dict[str, Any]) -> PendingCell:
        return cls(s["outcome_id"], s["target_id"], s["estimate_id"], s["reason"], s["attempts"])

    def summary(self) -> dict[str, Any]:
        return {
            "outcome_id": self.outcome_id,
            "target_id": self.target_id,
            "estimate_id": self.estimate_id,
            "reason": self.reason,
            "attempts": self.attempts,
            "max_attempts": MAX_PENDING_RETRIES,
        }


def is_placeholder(est: ImpactEstimate) -> bool:
    """A runtime placeholder: written by code for a cell with no estimate (no proposer)."""
    return est.created_by is None and est.status == "pending"


def heartbeat_attempts(store: RunStore, run_id: str, before: datetime) -> Counter[tuple[str, str]]:
    """Per cell, the analyst runs heartbeats before ``before`` started on a scope covering it."""
    registry = RoleRegistry.from_store(store, run_id)
    kinds: dict[str, str | None] = {}
    out: Counter[tuple[str, str]] = Counter()
    for rec in store.logs.directives(run_id=run_id, status="executed"):
        if rec.created_at >= before or rec.kind not in ("spawn", "rerun"):
            continue
        if rec.source not in ORCHESTRATOR_SOURCES or "run" not in rec.result:
            continue
        if rec.event_id not in kinds:
            ev = store.objects.get(rec.event_id)
            kinds[rec.event_id] = ev.kind if isinstance(ev, Event) else None
        if kinds[rec.event_id] != "heartbeat":
            continue
        inst = registry.get(rec.instance_id) if rec.instance_id else None
        if inst is None or inst.role != "impact_analyst" or inst.outcome_id is None:
            continue
        for t in inst.target_ids:
            out[(inst.outcome_id, t)] += 1
    return out


def pending_cells(view: StoreView, store: RunStore, run_id: str, at: datetime) -> list[PendingCell]:
    """The pending cells visible in ``view`` (at ``at``), with their heartbeat attempts so far."""
    by_cell: dict[tuple[str, str], list[ImpactEstimate]] = {}
    for e in view.query(ImpactEstimate):
        if not is_verifier_estimate(e):
            by_cell.setdefault((e.outcome_id, e.target_id), []).append(e)
    pending = {c: es for c, es in by_cell.items() if all(e.status == "pending" for e in es)}
    if not pending:
        return []
    attempts = heartbeat_attempts(store, run_id, at)
    out: list[PendingCell] = []
    for cell in sorted(pending):
        ests = sorted(pending[cell], key=lambda e: (not is_placeholder(e), e.id))
        first = ests[0]
        out.append(PendingCell(cell[0], cell[1], first.id, first.rationale, attempts[cell]))
    return out


def mark_exhausted(store: RunStore, cells: list[PendingCell], at: datetime) -> list[str]:
    """Give each exhausted cell's placeholder a version saying so (once). Returns the ids."""
    written: list[str] = []
    for c in cells:
        if not c.exhausted:
            continue
        est = store.objects.get(c.estimate_id)
        if not isinstance(est, ImpactEstimate) or not is_placeholder(est):
            continue
        if EXHAUSTED in (est.rationale or "") or est.created_at > at:
            continue
        before = (est.rationale or "").removeprefix("not estimated: ")
        why = f"not estimated: {EXHAUSTED} ({c.attempts} heartbeat attempts; first: {before})"
        store.objects.put(est.next_version(created_at=at, rationale=why))
        written.append(est.id)
    return written
