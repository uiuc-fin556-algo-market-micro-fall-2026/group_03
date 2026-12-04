"""The verifier panel's code gates (phase-4.md §4d; design §10). Plain code, no LLM.

Each gate takes the store as it was at ``at`` (a :class:`StoreView` cut at ``at``), the data
interface where a document must be checked, and the subject; it returns a :class:`GateResult`.
``fail`` sends the change back for revision; ``flag`` is stored and shown but does not block
(approved Q1); ``skipped`` means the gate does not apply.

**Ids in a rationale** (user request, after phase 2's real run showed a rationale citing a claim
that did not exist): every ``clm_``, ``mev_`` (optionally ``@v<n>``), ``est_`` and ``doc_`` id
written in the rationale must exist and have been visible at ``at``; a claim, document or market
evidence that exists but is not among what the estimate cites fails too (approved Q2: "no source,
no claim"). Another estimate may be mentioned if it was visible. This gate runs before any LLM.
See docs/decisions.md "Verifier panel".
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import datetime

from harness.core.models import (
    Claim,
    GateResult,
    ImpactEstimate,
    MarketEvidence,
    Outcome,
    VersionedModel,
)
from harness.core.scenario_config import AnalysisSettings, ResearchSettings, VerifySettings
from harness.core.timeutils import later_dates
from harness.data.interfaces import DataSource
from harness.store import StoreView
from harness.store.objects import StoreError
from harness.tools.knowledge import MIN_QUOTE_CHARS, normalise
from harness.verify.accepted import claim_flags, flagged_citations

ID_PATTERN = re.compile(r"\b(?:clm|mev|est|doc)_[A-Za-z0-9_\-]*[A-Za-z0-9](?:@v\d+)?")
_MEV_REF = re.compile(r"^(?P<id>mev_\S+?)@v(?P<v>\d+)$")


def mentioned_ids(text: str | None) -> list[str]:
    """Ids written in ``text``, in order, without repeats."""
    return list(dict.fromkeys(ID_PATTERN.findall(text or "")))


def _get(view: StoreView, object_id: str, version: int | None = None) -> VersionedModel | None:
    try:
        return view.get(object_id, version)
    except StoreError:
        return None


def parse_mev_ref(ref: str) -> tuple[str, int | None]:
    m = _MEV_REF.match(ref)
    return (m.group("id"), int(m.group("v"))) if m else (ref, None)


def cited_claims(view: StoreView, est: ImpactEstimate) -> dict[str, Claim | None]:
    out: dict[str, Claim | None] = {}
    for cid in dict.fromkeys(est.claim_ids):
        c = _get(view, cid)
        out[cid] = c if isinstance(c, Claim) else None
    return out


def _gate(name: str, fails: list[str], flags: Sequence[str] = (), **details: object) -> GateResult:
    status = "fail" if fails else ("flag" if flags else "pass")
    return GateResult.model_validate(
        {
            "gate": name,
            "kind": "code",
            "status": status,
            "reasons": [*fails, *flags],
            "details": details,
        }
    )


def skipped(name: str, reason: str, kind: str = "code") -> GateResult:
    return GateResult.model_validate(
        {"gate": name, "kind": kind, "status": "skipped", "reasons": [reason]}
    )


# ------------------------------------------------------------------ estimate gates


def point_in_time(
    view: StoreView, est: ImpactEstimate, at: datetime, evidence: Sequence[MarketEvidence] = ()
) -> GateResult:
    """Everything cited, and any market evidence used, was visible at ``at``."""
    fails: list[str] = []
    if est.created_at > at:
        fails.append(f"{est.id} v{est.version} was written after {at.isoformat()}")
    for cid, c in cited_claims(view, est).items():
        if c is None:
            fails.append(f"cited claim {cid} is not visible at {at.isoformat()}")
        elif c.published_at > at or c.retrieved_at > at:
            fails.append(f"cited claim {cid} rests on a source published after {at.isoformat()}")
    for r in est.price_refs:
        if r.end > at:
            fails.append(f"price window of {r.ticker} ends after {at.isoformat()}")
    for m in evidence:
        if m.created_at > at or m.as_of > at:
            fails.append(f"market evidence {m.id} v{m.version} is from after {at.isoformat()}")
    return _gate("point_in_time", fails)


def source_check(
    view: StoreView, data: DataSource, est: ImpactEstimate, at: datetime
) -> GateResult:
    """Cited claims still exist and still pass the claim source rule."""
    fails: list[str] = []
    for cid, c in cited_claims(view, est).items():
        if c is None:
            fails.append(f"cited claim {cid} does not exist")
            continue
        if c.source_id.startswith("mev_"):
            mid, ver = parse_mev_ref(c.source_id)
            if not isinstance(_get(view, mid, ver), MarketEvidence):
                fails.append(f"claim {cid}: its market evidence {c.source_id} does not exist")
            continue
        doc = data.text.get(c.source_id, as_of=at)
        if doc is None:
            fails.append(f"claim {cid}: source {c.source_id} is not visible at {at.isoformat()}")
            continue
        quote = normalise(c.quoted_span)
        if len(quote) < MIN_QUOTE_CHARS or quote not in normalise(doc.text):
            fails.append(f"claim {cid}: its quoted span is not in {c.source_id}")
    return _gate("source_check", fails)


def operator_flag(view: StoreView, est: ImpactEstimate) -> GateResult:
    """Phase 5e: the estimate cites no claim the operator flagged as wrong (active at the view)."""
    flags = claim_flags(view)
    fails = [
        f"cites {cid}, flagged as wrong by the operator: {flags[cid].reason}"
        for cid in flagged_citations(est, flags)
    ]
    return _gate("operator_flag", fails)


def evidence_used(view: StoreView, est: ImpactEstimate, aggregation: str) -> list[MarketEvidence]:
    """Market evidence the estimate uses: cited through market claims, or combined (4c)."""
    out: dict[str, MarketEvidence] = {}
    for c in cited_claims(view, est).values():
        if isinstance(c, Claim) and c.source_id.startswith("mev_"):
            mid, ver = parse_mev_ref(c.source_id)
            m = _get(view, mid, ver)
            if isinstance(m, MarketEvidence):
                out[f"{m.id}@v{m.version}"] = m
    if aggregation == "bayesian":
        outcome = _get(view, est.outcome_id)
        if isinstance(outcome, Outcome) and len(outcome.components) == 1:
            [cid] = outcome.components
            m = _get(view, f"mev_{est.target_id}_{cid}")
            if isinstance(m, MarketEvidence) and m.status == "passed":
                out[f"{m.id}@v{m.version}"] = m
    return list(out.values())


def rationale_ids(
    view: StoreView,
    data: DataSource,
    est: ImpactEstimate,
    at: datetime,
    evidence: Sequence[MarketEvidence] = (),
) -> GateResult:
    """Every id the rationale mentions exists, was visible at ``at`` and is cited."""
    ids = mentioned_ids(est.rationale)
    claims = cited_claims(view, est)
    cited_sources = {c.source_id for c in claims.values() if c is not None}
    used_mev = {f"{m.id}@v{m.version}" for m in evidence} | {m.id for m in evidence}
    used_mev |= {s for s in cited_sources if s.startswith("mev_")}
    used_mev |= {parse_mev_ref(s)[0] for s in cited_sources if s.startswith("mev_")}
    fails: list[str] = []
    for ref in ids:
        if ref.startswith("clm_"):
            c = _get(view, ref)
            if not isinstance(c, Claim):
                fails.append(f"rationale mentions {ref}, which does not exist at {at.isoformat()}")
            elif ref not in claims:
                fails.append(f"rationale mentions {ref} but the estimate does not cite it")
        elif ref.startswith("mev_"):
            mid, ver = parse_mev_ref(ref)
            m = _get(view, mid, ver)
            if not isinstance(m, MarketEvidence):
                fails.append(f"rationale mentions {ref}, which does not exist at {at.isoformat()}")
            elif ref not in used_mev:
                fails.append(f"rationale mentions {ref} but the estimate does not use it")
        elif ref.startswith("est_"):
            if not isinstance(_get(view, ref), ImpactEstimate):
                fails.append(f"rationale mentions {ref}, which does not exist at {at.isoformat()}")
        elif ref.startswith("doc_"):
            if data.text.get(ref, as_of=at) is None:
                fails.append(f"rationale mentions {ref}, which is not visible at {at.isoformat()}")
            elif ref not in cited_sources:
                fails.append(f"rationale mentions {ref} but no cited claim quotes it")
    return _gate("rationale_ids", fails, mentioned=ids)


def distinct_sources(view: StoreView, est: ImpactEstimate) -> int:
    """Distinct cited claim sources plus distinct price windows (as the aggregator counts them)."""
    sources: set[tuple[object, ...]] = {
        ("claim", c.source_id) for c in cited_claims(view, est).values() if c is not None
    }
    sources |= {("price", r.ticker, r.start, r.end) for r in est.price_refs}
    return len(sources)


def overconfidence(
    view: StoreView,
    est: ImpactEstimate,
    previous: ImpactEstimate | None,
    settings: VerifySettings,
    analysis: AnalysisSettings,
    *,
    wide_sd: float | None = None,
) -> GateResult:
    """Flags (never fails): too narrow, too few sources, narrowed without new evidence.

    ``wide_sd`` (7c v2.1 ``commit_to_views``): an estimate with ``sd >= max(wide_sd, |mean|)`` is
    honest about resting on few sources, so too few sources is not flagged for it.
    """
    if est.status != "estimated" or est.sd is None:
        return skipped("overconfidence", "no number to be overconfident about")
    flags: list[str] = []
    n = distinct_sources(view, est)
    wide = wide_sd is not None and est.mean is not None and est.sd >= max(wide_sd, abs(est.mean))
    if n < settings.min_independent_sources and not wide:
        flags.append(
            f"rests on {n} distinct source(s), fewer than {settings.min_independent_sources}"
        )
    floor = analysis.min_prior_sd
    if floor is not None and est.sd < floor:
        flags.append(f"sd {est.sd:g} is narrower than min_prior_sd {floor:g} (return)")
    if previous is not None and previous.status == "estimated" and previous.sd is not None:
        new_claims = set(est.claim_ids) - set(previous.claim_ids)
        new_refs = {(r.ticker, r.start, r.end) for r in est.price_refs} - {
            (r.ticker, r.start, r.end) for r in previous.price_refs
        }
        if est.sd < previous.sd and not new_claims and not new_refs:
            flags.append(
                f"interval narrowed (sd {previous.sd:g} -> {est.sd:g}) without new claims or "
                "price windows"
            )
    return _gate("overconfidence", [], flags, distinct_sources=n)


def placebo(evidence: Sequence[MarketEvidence], analysis: AnalysisSettings) -> GateResult:
    """Market evidence used still passed its placebo test."""
    if not evidence:
        return skipped("placebo", "no market evidence used")
    fails = []
    for m in evidence:
        if m.status != "passed" or m.placebo_clear is not True:
            fails.append(f"{m.id} v{m.version} did not pass its placebo test")
        elif m.placebo_p is None or m.placebo_p >= analysis.attribution_alpha:
            fails.append(
                f"{m.id} v{m.version}: placebo p {m.placebo_p} not below "
                f"{analysis.attribution_alpha}"
            )
    return _gate("placebo", fails)


def exposure_basis(
    view: StoreView,
    data: DataSource,
    est: ImpactEstimate,
    at: datetime,
    analysis: AnalysisSettings,
    research: ResearchSettings,
) -> GateResult:
    """7c v2: an estimate that rests on labelled exposure facts. Fails when the scenario does not
    allow them, when no sourced claim states the mechanism, when an exposure fact names a time
    after ``at`` or an entity record not visible at ``at``, when the sd is under the floor
    (``exposure_min_sd_multiple`` x ``min_prior_sd``, and at least ``|mean|``), or when prices
    contradict it (:func:`harness.tools.control.exposure_contradictions`). The facts never count
    as sources: ``overconfidence`` counts only claims and price windows."""
    from harness.tools.control import exposure_contradictions

    fails: list[str] = []
    if not research.exposure_reasoning:
        fails.append("exposure reasoning is not enabled for this scenario")
    if not [c for c in cited_claims(view, est).values() if c is not None]:
        fails.append("no visible sourced claim states the mechanism")
    for f in est.exposure_basis:
        later = later_dates(f.text, at)
        if later:
            fails.append(f"an exposure fact names a later time: {later}")
        if f.kind == "entity_record" and (
            not f.entity_id or data.entities.lookup(f.entity_id, as_of=at) is None
        ):
            fails.append(f"no entity record {f.entity_id!r} at {at.isoformat()}")
    if est.mean is not None and est.sd is not None:
        floor = max(
            research.exposure_min_sd_multiple * (analysis.min_prior_sd or 0.0), abs(est.mean)
        )
        if est.sd < floor - 1e-12:
            fails.append(f"sd {est.sd:g} is under the exposure floor {floor:g}")
        fails += exposure_contradictions(
            view,
            target_id=est.target_id,
            outcome_id=est.outcome_id,
            mean=est.mean,
        )
    return _gate("exposure_basis", fails)


def honest_null(est: ImpactEstimate) -> GateResult:
    """A null passes without a number; it needs its reason."""
    if est.status != "no_detectable_effect":
        return skipped("honest_null", "not a null")
    if est.mean is not None or est.sd is not None:  # the model forbids it; kept as a guard
        return _gate("honest_null", ["a null carries a number"])
    if not (est.rationale or "").strip():
        return _gate("honest_null", ["a null needs its reason"])
    return _gate("honest_null", [])


def market_evidence_point_in_time(m: MarketEvidence, at: datetime) -> GateResult:
    fails = []
    if m.created_at > at or m.as_of > at:
        fails.append(f"{m.id} v{m.version} is from after {at.isoformat()}")
    return _gate("point_in_time", fails)
