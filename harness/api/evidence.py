"""Claims, sources and estimate lineage at ``as_of`` (phase-5.md §5a, Evidence and lineage views).

**Rejected claims** stay visible (design §10, mockup v2), from two places:

- a stored claim named by a failing ``source_check`` gate of a review visible at ``as_of`` is
  ``rejected``, with the gate's reasons;
- a ``write_claim`` call the tool refused (e.g. its source was not visible yet) never became a
  claim; it is listed under ``refused`` with what was attempted and the refusal.

Sources are read through the data interfaces at ``as_of`` (``data`` may be ``None`` when the run's
dataset is not available; claims are then returned without source details). Call records are
summarised: no arguments, results, prompts or replies.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from harness.api.models import (
    CitedCell,
    ClaimDetail,
    ClaimList,
    ClaimOut,
    DirectiveOut,
    LineageOut,
    LLMCallOut,
    RefusedClaim,
    SourceOut,
    SourceRef,
    SourceSpan,
    Span,
    ToolCallOut,
)
from harness.api.queries import meta, target_id
from harness.api.runs import ApiError, ReadAt, old_run
from harness.core.models import (
    ActorProfile,
    Claim,
    Event,
    Forecast,
    ImpactEstimate,
    MarketEvidence,
    Outcome,
    Verification,
)
from harness.data.interfaces import DataSource, Document
from harness.store import DirectiveRecord, LLMCallRecord, StoreView, ToolCallRecord

_CLAIM_IN_REASON = re.compile(r"\bclaim (clm_\S+?):")
_ESTIMATE_TOOLS = frozenset({"propose_estimate", "propose_exposure_estimate", "declare_no_effect"})


# ------------------------------------------------------------------ spans


def find_span(text: str, quoted: str) -> Span | None:
    """The quoted span's offsets in ``text``: exact, else ignoring case and runs of whitespace."""
    i = text.find(quoted)
    if i >= 0:
        return Span(start=i, end=i + len(quoted), exact=True)
    words = quoted.split()
    if not words:
        return None
    m = re.search(r"\s+".join(re.escape(w) for w in words), text, flags=re.IGNORECASE)
    return Span(start=m.start(), end=m.end(), exact=False) if m else None


# ------------------------------------------------------------------ claims


def gate_rejections(view: StoreView) -> dict[str, list[str]]:
    """claim id -> reasons, from failing source_check gates of every review visible now."""
    out: dict[str, list[str]] = {}
    for latest in view.query(Verification):
        for review in view.history(latest.id):
            if not isinstance(review, Verification):
                continue
            gate = review.gate("source_check")
            if gate is None or gate.status != "fail":
                continue
            for reason in gate.reasons:
                m = _CLAIM_IN_REASON.search(reason)
                if m and reason not in out.setdefault(m.group(1), []):
                    out[m.group(1)].append(reason)
    return out


def citations(view: StoreView) -> dict[str, list[str]]:
    """claim id -> ids of the estimates citing it (latest versions at the view's cutoff)."""
    out: dict[str, list[str]] = {}
    for e in view.query(ImpactEstimate):
        for cid in dict.fromkeys(e.claim_ids):
            out.setdefault(cid, []).append(e.id)
    return out


def cited_cells(view: StoreView) -> dict[str, list[CitedCell]]:
    """claim id -> the outcome x target cells of the estimates citing it (latest versions)."""
    outcomes = {o.id: o for o in view.query(Outcome)}
    out: dict[str, dict[tuple[str, str], CitedCell]] = {}
    for e in view.query(ImpactEstimate):
        o = outcomes.get(e.outcome_id)
        single = o is not None and len(o.components) == 1
        cid, val = next(iter(o.components.items())) if single and o is not None else (None, None)
        cell = CitedCell(
            outcome_id=e.outcome_id,
            target_id=e.target_id,
            contract_id=cid,
            outcome=None if val is None else ("yes" if val else "no"),
        )
        for c in dict.fromkeys(e.claim_ids):
            out.setdefault(c, {})[(e.outcome_id, e.target_id)] = cell
    return {
        k: sorted(v.values(), key=lambda x: (x.contract_id or "", x.outcome_id, x.target_id))
        for k, v in out.items()
    }


def _doc(data: DataSource | None, source_id: str, r: ReadAt) -> Document | None:
    if data is None or source_id.startswith("mev_"):
        return None
    return data.text.get(source_id, as_of=r.as_of)


def claim_out(
    c: Claim,
    r: ReadAt,
    data: DataSource | None,
    rejected: dict[str, list[str]],
    cited: dict[str, list[str]],
    cells: dict[str, list[CitedCell]] | None = None,
) -> ClaimOut:
    doc = _doc(data, c.source_id, r)
    source = SourceRef(
        source_id=c.source_id,
        source_url=c.source_url,
        title=doc.title if doc else None,
        source_type=doc.source_type if doc else None,
        published_at=doc.published_at if doc else None,
        span=find_span(doc.text, c.quoted_span) if doc else None,
    )
    reasons = rejected.get(c.id)
    return ClaimOut(
        claim=c,
        status="rejected" if reasons else "accepted",
        rejected_because=reasons,
        cited_by=cited.get(c.id, []),
        cells=(cells or {}).get(c.id, []),
        source=source,
    )


def _actor_id(view: StoreView, actor: str) -> str:
    for a in view.query(ActorProfile):
        if actor in (a.id, a.id.removeprefix("act_"), a.name):
            return a.id
    raise ApiError(404, f"no actor {actor!r}")


def refused_claims(r: ReadAt, agent_ids: Sequence[str] | None = None) -> list[RefusedClaim]:
    out = []
    for t in r.store.logs.tool_calls(run_id=r.info.run_id, tool="write_claim", ok=False):
        if t.created_at > r.as_of or (agent_ids is not None and t.agent_id not in agent_ids):
            continue
        args = t.args
        about = args.get("about")
        out.append(
            RefusedClaim(
                agent_id=t.agent_id,
                attempted_at=t.created_at,
                source_id=_str(args.get("source_id")),
                quoted_span=_str(args.get("quoted_span")),
                text=_str(args.get("text")),
                about=[str(a) for a in about] if isinstance(about, list) else None,
                reason=t.error or "refused",
            )
        )
    return out


def _str(v: object) -> str | None:
    return v if isinstance(v, str) else None


def claims(
    r: ReadAt,
    data: DataSource | None,
    *,
    actor: str | None = None,
    target: str | None = None,
    source_type: str | None = None,
) -> ClaimList:
    view = r.store.objects.as_of(r.as_of)
    rejected, cited = gate_rejections(view), citations(view)
    found = view.query(Claim)
    refused = refused_claims(r)
    if actor:
        aid = _actor_id(view, actor)
        found = [c for c in found if aid in c.about]
        refused = [x for x in refused if x.about and aid in x.about]
    if target:
        tid = target_id(view, target)
        mine = {e.id for e in view.query(ImpactEstimate, target_id=tid)}
        found = [c for c in found if tid in c.about or mine & set(cited.get(c.id, []))]
        refused = [x for x in refused if x.about and tid in x.about]
    cells = cited_cells(view)
    out = [claim_out(c, r, data, rejected, cited, cells) for c in found]
    if source_type:
        out = [c for c in out if c.source and c.source.source_type == source_type]
        refused = []  # a refused claim's source may not even exist
    return ClaimList(meta=meta(r), claims=out, refused=refused, actors=view.query(ActorProfile))


def claim_detail(r: ReadAt, data: DataSource | None, claim_id: str) -> ClaimDetail:
    view = r.store.objects.as_of(r.as_of)
    c = view.get(claim_id)
    if not isinstance(c, Claim):
        raise ApiError(404, f"no claim {claim_id!r} at {r.as_of.isoformat()}")
    return ClaimDetail(
        meta=meta(r),
        claim=claim_out(c, r, data, gate_rejections(view), citations(view), cited_cells(view)),
        versions=[v.version for v in view.history(claim_id)],
    )


def source(r: ReadAt, data: DataSource | None, source_id: str) -> SourceOut:
    if data is None:
        raise old_run("its dataset is no longer available or has changed")
    doc = data.text.get(source_id, as_of=r.as_of)
    if doc is None:
        raise ApiError(404, f"no source {source_id!r} visible at {r.as_of.isoformat()}")
    view = r.store.objects.as_of(r.as_of)
    rejected = gate_rejections(view)
    spans = [
        SourceSpan(
            claim_id=c.id,
            quoted_span=c.quoted_span,
            status="rejected" if c.id in rejected else "accepted",
            span=find_span(doc.text, c.quoted_span),
        )
        for c in view.query(Claim, source_id=source_id)
    ]
    return SourceOut(
        meta=meta(r),
        source_id=doc.doc_id,
        source_url=doc.source_url,
        title=doc.title,
        source_type=doc.source_type,
        published_at=doc.published_at,
        actor_ids=list(doc.actor_ids),
        text=doc.text,
        claims=spans,
    )


# ------------------------------------------------------------------ lineage


def directive_out(d: DirectiveRecord) -> DirectiveOut:
    body = d.directive
    reason = body.get("reason")
    role = body.get("role")
    return DirectiveOut(
        event_id=d.event_id,
        round=d.round,
        index=d.index,
        kind=d.kind,
        status=d.status,
        source=d.source,
        instance_id=d.instance_id,
        role=role if isinstance(role, str) else None,
        reason=reason if isinstance(reason, str) else None,
        errors=list(d.errors) or None,
        created_at=d.created_at,
    )


def tool_call_out(t: ToolCallRecord) -> ToolCallOut:
    return ToolCallOut(
        created_at=t.created_at,
        role=t.role,
        agent_id=t.agent_id,
        tool=t.tool,
        ok=t.ok,
        error=t.error,
        latency_ms=t.latency_ms,
        as_of=t.as_of,
    )


def llm_call_out(c: LLMCallRecord) -> LLMCallOut:
    return LLMCallOut(
        created_at=c.created_at,
        role=c.role,
        agent_id=c.agent_id,
        backend=c.backend,
        model=c.model,
        ok=c.ok,
        error=c.error,
        latency_ms=c.latency_ms,
        tokens_in=c.tokens_in,
        tokens_out=c.tokens_out,
        event_id=c.event_id,
    )


def _contracts_of(view: StoreView, outcome_id: str) -> list[str]:
    o = view.get(outcome_id)
    return sorted(o.components) if isinstance(o, Outcome) else []


def lineage(r: ReadAt, data: DataSource | None, estimate_id: str) -> LineageOut:
    view = r.store.objects.as_of(r.as_of)
    est = view.get(estimate_id)
    if not isinstance(est, ImpactEstimate):
        raise ApiError(404, f"no estimate {estimate_id!r} at {r.as_of.isoformat()}")
    rejected, cited = gate_rejections(view), citations(view)
    found, missing = [], []
    for cid in dict.fromkeys(est.claim_ids):
        c = view.get(cid)
        if isinstance(c, Claim):
            found.append(claim_out(c, r, data, rejected, cited))
        else:
            missing.append(cid)
    contracts = set(_contracts_of(view, est.outcome_id))
    evidence = [
        m for m in view.query(MarketEvidence, target_id=est.target_id) if m.contract_id in contracts
    ]
    reviews = [v for v in view.history(f"ver_{est.id}") if isinstance(v, Verification)]
    agent = est.created_by
    run_id = r.info.run_id
    directives = (
        [
            d
            for d in r.store.logs.directives(run_id=run_id, instance_id=agent)
            if d.created_at <= r.as_of
        ]
        if agent is not None
        else []
    )
    event_ids = list(dict.fromkeys(d.event_id for d in directives))
    events = [e for e in (view.get(i) for i in event_ids) if isinstance(e, Event)]
    tools = (
        [
            t
            for t in r.store.logs.tool_calls(run_id=run_id, agent_id=agent)
            if t.tool in _ESTIMATE_TOOLS and t.created_at <= r.as_of
        ]
        if agent is not None
        else []
    )
    llms = (
        [
            c
            for c in r.store.logs.llm_calls(run_id=run_id, agent_id=agent)
            if c.created_at <= r.as_of
        ]
        if agent is not None
        else []
    )
    uses = [
        f"{f.id}@v{f.version}"
        for f in view.query(Forecast, target_id=est.target_id)
        if est.id in f.input_estimate_ids
    ]
    return LineageOut(
        meta=meta(r),
        estimate=est,
        versions=[v.version for v in view.history(est.id)],
        claims=found,
        missing_claim_ids=missing or None,
        market_evidence=evidence,
        verifications=reviews,
        directives=[directive_out(d) for d in directives],
        events=events,
        tool_calls=[tool_call_out(t) for t in tools],
        llm_calls=[llm_call_out(c) for c in llms],
        forecasts=uses,
    )
