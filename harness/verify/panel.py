"""The verifier panel (phase-4.md §4d; design §7, §10). Plain code around two LLM judges.

**What is reviewed** at an event (``review(at, event)``): every latest estimate version and every
latest *passed* market-evidence version that has no final review yet (no review, or the last one
``awaiting_review``). So the setup pass, estimates written during the event, and changes held back
for budget reasons earlier are all picked up. Runtime placeholders and the independent instances'
own estimates are not reviewed (see :mod:`harness.verify.accepted`).

**One review of an estimate version** (a new :class:`Verification` version, every gate stored):

1. The change, in sds of the previous *accepted* version: ``first``, ``status`` (estimated <->
   null) or ``mean`` (``|Δmean| / previous sd``), else ``below_threshold`` when under
   ``verify_threshold``.
2. Code gates (:mod:`harness.verify.gates`). A ``fail`` -> ``revise`` with no LLM call.
3. Below the threshold -> ``accepted`` on the code gates alone.
4. Reasoning review (LLM). ``revise`` -> back to the proposer. No verdict twice -> failed gate.
5. Double estimate (LLM + code) when sampled: always for a mean change of at least
   ``double_estimate_min_change`` sds; otherwise (also first versions and status changes,
   ASSUMPTION) with probability ``double_estimate_sample_rate``, seeded by scenario, estimate id
   and version. Disagreement -> ``escalated``.
6. Escalation (code): a mean change of at least ``escalate_change`` sds; at least two cited claims
   the reviewer named as conflicting with confidence of at least ``high_confidence``; the same gate
   failing or flagging ``same_gate_failures`` reviews in a row; an inconclusive double estimate.
7. Otherwise ``accepted``.

A judge the budget meter stops, or LLM roles disabled for the day, gives ``awaiting_review``: the
version never reaches the forecast, is counted, and is reviewed again at a later event.

**Revision loop:** after ``revise`` the proposing instance is rerun with the reasons as notes (in
a replay through the executor, as a directive with source ``verifier``), up to ``max_revisions``
times; then ``escalated``. A proposer that writes no new version is escalated (also when there
is no way to rerun it); one stopped by the budget leaves the change ``awaiting_review``.
Escalations go to the ``escalations`` log, the human review queue.
See docs/decisions.md "Verifier panel".
"""

from __future__ import annotations

import logging
import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from hashlib import sha256
from typing import Any

from harness.agents.research_pass import role_token_cap
from harness.agents.setup import SetupResult
from harness.core.budget import BudgetMeter
from harness.core.clock import ReplayClock
from harness.core.models import (
    Claim,
    Event,
    GateResult,
    ImpactEstimate,
    MarketEvidence,
    Outcome,
    Verification,
    VerificationOutcome,
)
from harness.core.scenario_config import ScenarioConfig
from harness.data.interfaces import DataSource
from harness.llm.client import LLMClient
from harness.store import EscalationRecord, RunStore, StoreView
from harness.tools.context import ToolContext
from harness.tools.registry import Registry
from harness.verify import gates as g
from harness.verify.accepted import (
    accepted_estimate,
    is_verifier_estimate,
    latest_review,
    reviews,
    verification_id,
)
from harness.verify.judges import compare, run_double_estimate, run_reasoning_review

log = logging.getLogger(__name__)

FINAL: frozenset[str] = frozenset({"accepted", "escalated", "rejected"})  # rejected: 5g, a person
SETUP_EVENT_ID = "evt_setup"  # the event id of a review of the setup pass (as in the executor)


@dataclass(frozen=True)
class RerunOutcome:
    status: str  # the proposer's run status (RoleResult.status), or "rejected"
    llm_calls: int = 0
    note: str | None = None


# (the estimate sent back, the notes for its proposer, as_of, the event, the revision number)
Rerun = Callable[[ImpactEstimate, list[str], datetime, Event, int], RerunOutcome]
Register = Callable[[str, str, ImpactEstimate, datetime, Event], None]


@dataclass
class PanelResult:
    reviews: list[Verification] = field(default_factory=list)

    @property
    def llm_calls(self) -> int:
        return sum(v.llm_calls for v in self.reviews)


def sampled(scenario_id: str, est: ImpactEstimate, rate: float) -> bool:
    """A repeatable draw: is this estimate version in the double-estimate sample?"""
    key = f"{scenario_id}|{est.id}|{est.version}".encode()
    u = int.from_bytes(sha256(key).digest()[:8], "big") / 2**64
    return u < rate


def classify(
    est: ImpactEstimate, previous: ImpactEstimate | None, threshold: float
) -> tuple[str, float | None]:
    if previous is None:
        return "first", None
    if previous.status != est.status:
        return "status", None
    if est.status != "estimated":
        return "below_threshold", 0.0  # a null that stays a null
    assert est.mean is not None and previous.mean is not None and previous.sd is not None
    z = abs(est.mean - previous.mean) / previous.sd if previous.sd > 0 else math.inf
    return ("mean" if z > threshold else "below_threshold"), z


def same_gate_streak(
    history: Sequence[Verification], current: Sequence[GateResult]
) -> dict[str, int]:
    """For each gate, how many reviews in a row (ending with ``current``) it failed or flagged.
    The re-review marker an operator's flag writes (phase 5e) is not a review: it doesn't count."""
    reviewed = [v for v in history if not any(g.details.get("operator_marker") for g in v.gates)]
    seq = [[x for x in v.gates] for v in reviewed] + [list(current)]
    out: dict[str, int] = {}
    for gate in {r.gate for r in current if r.status in ("fail", "flag")}:
        n = 0
        for rows in reversed(seq):
            hit = any(r.gate == gate and r.status in ("fail", "flag") for r in rows)
            if not hit:
                break
            n += 1
        out[gate] = n
    return out


class VerifierPanel:
    def __init__(
        self,
        cfg: ScenarioConfig,
        *,
        setup: Callable[[], SetupResult],
        data: DataSource,
        store: RunStore,
        llm: LLMClient,
        budget: BudgetMeter,
        registry: Registry,
        run_id: str,
        rerun: Rerun | None = None,
        register: Register | None = None,
        new_instance_id: Callable[[str], str] | None = None,
        llm_disabled: Callable[[], str | None] = lambda: None,
    ) -> None:
        self.cfg = cfg
        self.settings = cfg.verify
        self._setup = setup
        self._data = data
        self._store = store
        self._llm = llm
        self._budget = budget
        self._registry = registry
        self._run_id = run_id
        self._rerun = rerun
        self._register = register
        self._new_instance_id = new_instance_id
        self._llm_disabled = llm_disabled
        self._counters: dict[str, int] = {}

    # ------------------------------------------------------------------ public

    @property
    def enabled(self) -> bool:
        return self.settings.enabled

    def review(self, at: datetime, event: Event) -> PanelResult:
        """Review everything that has no final review yet, as visible at ``at``."""
        out = PanelResult()
        if not self.enabled:
            return out
        view = self._store.objects.as_of(at)
        for m in view.query(MarketEvidence):
            if m.status == "passed" and self._needs_review(view, m.id, m.version):
                out.reviews.append(self._review_evidence(m, at, event))
        for est in view.query(ImpactEstimate):
            if est.created_by is None or is_verifier_estimate(est):
                continue
            if self._needs_review(view, est.id, est.version):
                out.reviews += self._review_estimate(est, at, event)
        return out

    # ------------------------------------------------------------------ pieces

    def _needs_review(self, view: StoreView, subject_id: str, version: int) -> bool:
        last = latest_review(view, subject_id, version)
        return last is None or last.outcome not in FINAL

    def _put(self, **fields: Any) -> Verification:
        vid = verification_id(fields["subject_id"])
        prev = self._store.objects.get(vid)
        if isinstance(prev, Verification):
            blank: dict[str, Any] = dict(
                outcome_id=None,
                proposed_by=None,
                change_sd=None,
                gates=[],
                reasons=[],
                revision=0,
                double_estimate_sampled=False,
                double_estimate_id=None,
                llm_calls=0,
                rerun_llm_calls=0,
                event_id=None,
            )
            v = prev.next_version(**(blank | fields))
        else:
            v = Verification(id=vid, **fields)
        self._store.objects.put(v)
        return v

    def _escalate(self, v: Verification, event: Event) -> None:
        n = len(self._store.logs.escalations(run_id=self._run_id)) + 1
        self._store.logs.log_escalation(
            EscalationRecord(
                id=f"esc_{v.id}_v{v.version}_{n}",
                run_id=self._run_id,
                event_id=event.id,
                reason="verifier: " + "; ".join(v.reasons)[:400],
                links=[f"{v.subject_id}@v{v.subject_version}", f"{v.id}@v{v.version}"],
                created_at=v.created_at,
            )
        )

    def _next_id(self, role: str) -> str:
        if self._new_instance_id is not None and role == "independent_analyst":
            return self._new_instance_id(role)
        if role not in self._counters:
            used = [
                c.agent_id
                for c in self._store.logs.llm_calls(run_id=self._run_id, role=role)
                if c.agent_id
            ]
            nums = [
                int(a.split("#", 1)[1]) for a in used if "#" in a and a.split("#", 1)[1].isdigit()
            ]
            self._counters[role] = max(nums, default=0)
        self._counters[role] += 1
        return f"{role}#{self._counters[role]}"

    def _ctx(self, at: datetime) -> Callable[[str], ToolContext]:
        def make(agent_id: str) -> ToolContext:
            return ToolContext(
                as_of=at,
                run_id=self._run_id,
                scenario_id=self.cfg.scenario.id,
                agent_id=agent_id,
                data=self._data,
                store=self._store,
                budget=self._budget,
                clock=ReplayClock(start=at, end=at),
                analysis=self.cfg.analysis,
                research=self.cfg.research,
            )

        return make

    def _cap(self) -> int:
        return role_token_cap(
            self.cfg.research, self.cfg.scenario.budget.max_tokens_per_run, "verifier", 1
        )

    def _evidence_for(self, view: StoreView, est: ImpactEstimate) -> list[MarketEvidence]:
        """Market evidence the estimate uses: cited through market claims, or combined (4c)."""
        out: dict[str, MarketEvidence] = {}
        for c in g.cited_claims(view, est).values():
            if isinstance(c, Claim) and c.source_id.startswith("mev_"):
                mid, ver = g.parse_mev_ref(c.source_id)
                m = view.get(mid, ver)
                if isinstance(m, MarketEvidence):
                    out[f"{m.id}@v{m.version}"] = m
        if self.cfg.analysis.aggregation == "bayesian":
            outcome = view.get(est.outcome_id)
            if isinstance(outcome, Outcome) and len(outcome.components) == 1:
                [cid] = outcome.components
                m = view.get(f"mev_{est.target_id}_{cid}")
                if isinstance(m, MarketEvidence) and m.status == "passed":
                    out[f"{m.id}@v{m.version}"] = m
        return list(out.values())

    def _review_evidence(self, m: MarketEvidence, at: datetime, event: Event) -> Verification:
        rows = [g.market_evidence_point_in_time(m, at), g.placebo([m], self.cfg.analysis)]
        failed = [r for r in rows if r.status == "fail"]
        outcome: VerificationOutcome = "escalated" if failed else "accepted"
        v = self._put(
            subject_id=m.id,
            subject_version=m.version,
            subject_kind="market_evidence",
            target_id=m.target_id,
            proposed_by=m.created_by,
            as_of=at,
            event_id=event.id,
            created_at=at,
            change="market_evidence",
            gates=rows,
            outcome=outcome,
            reasons=[x for r in failed for x in r.reasons],
        )
        if failed:
            self._escalate(v, event)
        return v

    def _review_estimate(
        self, est: ImpactEstimate, at: datetime, event: Event
    ) -> list[Verification]:
        out: list[Verification] = []
        view = self._store.objects.as_of(at)
        revision = sum(1 for r in reviews(view, est.id) if r.outcome == "revise")
        rerun_calls = 0
        while True:
            v = self._review_once(est, at, event, revision, rerun_calls)
            out.append(v)
            if v.outcome != "revise":
                return out
            if revision >= self.settings.max_revisions:
                out.append(
                    self._final(
                        v, "escalated", [f"still failing after {revision} revision(s)"], event
                    )
                )
                return out
            notes = [
                f"The verifier panel sent back {est.id} (version {est.version}). Fix these and "
                "propose it again:",
                *v.reasons,
            ]
            disabled = self._llm_disabled()
            if disabled:  # a budget hold: reviewed again at a later event
                out.append(
                    self._final(v, "awaiting_review", [f"revision not run: {disabled}"], event)
                )
                return out
            if self._rerun is None:
                out.append(self._final(v, "escalated", ["no way to rerun the proposer"], event))
                return out
            r = self._rerun(est, notes, at, event, revision + 1)
            latest = self._store.objects.as_of(at).get(est.id)
            if not isinstance(latest, ImpactEstimate) or latest.version == est.version:
                if r.status in ("budget_exhausted", "role_budget_exhausted"):
                    final: VerificationOutcome = "awaiting_review"
                    why = f"the proposer's revision stopped: {r.status}"
                else:
                    final, why = "escalated", f"the proposer wrote no new version ({r.status})"
                out.append(self._final(v, final, [why], event, rerun_calls=r.llm_calls))
                return out
            est = latest
            revision += 1
            rerun_calls = r.llm_calls

    def _final(
        self,
        v: Verification,
        outcome: VerificationOutcome,
        reasons: list[str],
        event: Event,
        rerun_calls: int = 0,
    ) -> Verification:
        """A closing version of the same review (same subject version, gates kept)."""
        fields = v.model_dump(
            exclude={"id", "version", "schema_version", "created_at"}, mode="python"
        )
        fields.update(
            outcome=outcome,
            reasons=[*v.reasons, *reasons],
            llm_calls=0,
            rerun_llm_calls=rerun_calls,
            created_at=v.created_at,
        )
        fields["gates"] = [GateResult.model_validate(x) for x in fields["gates"]]
        nv = self._put(**fields)
        if outcome == "escalated":
            self._escalate(nv, event)
        return nv

    def _review_once(
        self, est: ImpactEstimate, at: datetime, event: Event, revision: int, rerun_calls: int = 0
    ) -> Verification:
        s, an = self.settings, self.cfg.analysis
        view = self._store.objects.as_of(at)
        previous = accepted_estimate(view, est.id, below_version=est.version)
        change, change_sd = classify(est, previous, s.verify_threshold)
        evidence = self._evidence_for(view, est)
        rows: list[GateResult] = [
            g.point_in_time(view, est, at, evidence),
            g.source_check(view, self._data, est, at),
            g.operator_flag(view, est),
            g.rationale_ids(view, self._data, est, at, evidence),
            g.overconfidence(view, est, previous, s, an),
            g.placebo(evidence, an),
            g.honest_null(est),
        ]
        if est.exposure_basis:  # 7c v2; absent otherwise, so other reviews are stored as before
            from harness.tools.control import proposer_event_studies

            studies = proposer_event_studies(
                self._store.logs.tool_calls(run_id=self._run_id, agent_id=est.created_by),
                before=est.created_at,
            )
            rows.append(g.exposure_basis(view, self._data, est, at, an, self.cfg.research, studies))
        reasons: list[str] = []
        calls = 0
        is_sampled = False
        double_id: str | None = None
        history = reviews(view, est.id)

        def done(o: VerificationOutcome, why: Sequence[str] = ()) -> Verification:
            streak = same_gate_streak(history, rows)
            hit = [k for k, n in streak.items() if n >= s.same_gate_failures]
            final_reasons = [*reasons, *why]
            if hit and o != "awaiting_review":
                o = "escalated"
                final_reasons.append(
                    f"gate(s) {', '.join(sorted(hit))} failed or flagged "
                    f"{s.same_gate_failures} reviews in a row"
                )
            v = self._put(
                subject_id=est.id,
                subject_version=est.version,
                subject_kind="estimate",
                target_id=est.target_id,
                outcome_id=est.outcome_id,
                proposed_by=est.created_by,
                as_of=at,
                event_id=event.id,
                created_at=at,
                change=change,
                change_sd=change_sd if change_sd is not None and math.isfinite(change_sd) else None,
                gates=rows,
                outcome=o,
                reasons=final_reasons,
                revision=revision,
                double_estimate_sampled=is_sampled,
                double_estimate_id=double_id,
                llm_calls=calls,
                rerun_llm_calls=rerun_calls,
            )
            if o == "escalated":
                self._escalate(v, event)
            return v

        failed = [r for r in rows if r.status == "fail"]
        if failed:
            rows += [
                g.skipped("reasoning_review", "a code gate failed", "llm"),
                g.skipped("double_estimate", "a code gate failed", "llm_and_code"),
            ]
            reasons += [x for r in failed for x in r.reasons]
            return done("revise")
        if change == "below_threshold":
            below = f"change below verify_threshold ({s.verify_threshold:g} sd)"
            rows += [
                g.skipped("reasoning_review", below, "llm"),
                g.skipped("double_estimate", below, "llm_and_code"),
            ]
            return done("accepted")
        disabled = self._llm_disabled()
        if disabled:
            rows += [g.skipped("reasoning_review", disabled, "llm")]
            return done("awaiting_review", [f"LLM judges not run: {disabled}"])

        # Phase 5g: the judges' scenario block shows the review's time, not the setup's (a reviewer
        # told the run's start time took a later, visible claim for look-ahead).
        setup = replace(self._setup(), as_of=at)
        trail = self._store.logs.tool_calls(run_id=self._run_id, agent_id=est.created_by)
        rev = run_reasoning_review(
            self.cfg,
            setup,
            est,
            evidence,
            view=view,
            trail=trail,
            at=at,
            llm=self._llm,
            registry=self._registry,
            new_ctx=self._ctx(at),
            new_id=self._next_id,
            max_role_tokens=self._cap(),
        )
        calls += rev.llm_calls
        if rev.status == "budget":
            rows.append(g.skipped("reasoning_review", f"stopped by the budget ({rev.note})", "llm"))
            return done("awaiting_review", ["reasoning review stopped by the budget"])
        if rev.status == "failed" or rev.verdict == "revise":
            objections = rev.objections or [rev.note or "no verdict"]
            rows.append(
                GateResult(
                    gate="reasoning_review",
                    kind="llm",
                    status="fail",
                    reasons=objections,
                    details={"reviewers": rev.agent_ids},
                )
            )
            rows.append(
                g.skipped("double_estimate", "the reasoning review did not pass", "llm_and_code")
            )
            reasons.extend(objections)
            return done("revise")
        rows.append(
            GateResult(
                gate="reasoning_review",
                kind="llm",
                status="pass",
                details={
                    "reviewers": rev.agent_ids,
                    "conflicting_claim_ids": rev.conflicting_claim_ids,
                },
            )
        )

        forced = (
            change == "mean" and change_sd is not None and change_sd >= s.double_estimate_min_change
        )
        is_sampled = forced or sampled(self.cfg.scenario.id, est, s.double_estimate_sample_rate)
        if not is_sampled:
            rows.append(g.skipped("double_estimate", "not in the sample", "llm_and_code"))
        else:
            double_id = self._next_id("independent_analyst")
            if self._register is not None:
                self._register(double_id, "independent_analyst", est, at, event)
            d = run_double_estimate(
                self.cfg,
                setup,
                est,
                view=view,
                llm=self._llm,
                registry=self._registry,
                new_ctx=self._ctx(at),
                agent_id=double_id,
                max_role_tokens=self._cap(),
            )
            calls += d.llm_calls
            if d.status == "budget":
                rows.append(
                    g.skipped(
                        "double_estimate", f"stopped by the budget ({d.note})", "llm_and_code"
                    )
                )
                return done("awaiting_review", ["double estimate stopped by the budget"])
            if d.estimate is None:
                rows.append(
                    GateResult(
                        gate="double_estimate",
                        kind="llm_and_code",
                        status="fail",
                        reasons=[f"inconclusive: {d.note}"],
                    )
                )
                return done("escalated", [f"double estimate inconclusive: {d.note}"])
            cmp = compare(est, d.estimate, s.double_estimate_threshold)
            rows.append(cmp)
            if cmp.status == "fail":
                return done("escalated", cmp.reasons)

        why: list[str] = []
        if change == "mean" and change_sd is not None and change_sd >= s.escalate_change:
            why.append(f"large change: {change_sd:.2f} sd (escalate_change {s.escalate_change:g})")
        confident = [
            cid
            for cid in rev.conflicting_claim_ids
            if isinstance(c := g.cited_claims(view, est).get(cid), Claim)
            and c.confidence >= s.high_confidence
        ]
        if len(confident) >= 2:
            why.append(f"conflicting high-confidence claims: {', '.join(confident)}")
        rows.append(
            GateResult(
                gate="escalation",
                kind="code",
                status="fail" if why else "pass",
                reasons=why,
            )
        )
        return done("escalated" if why else "accepted", why)
