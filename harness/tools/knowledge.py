"""Knowledge tools over the run store (design §8, "Knowledge").

``write_claim`` enforces the source rule in code: the source must be a document visible at
``as_of``, and ``quoted_span`` must appear in that document's text (whitespace-normalised,
case-sensitive substring). Rejected claims are not stored and the reason goes back to the role.

Ids are deterministic so replays and scripted test runs can refer to them:
``clm_<agent>_<n>`` for the agent's n-th claim. See docs/decisions.md "Tool layer: ids".
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any

from pydantic import Field

from harness.core.models import ActorProfile, Claim, ImpactEstimate, NonBlankStr, Stance, Unit
from harness.store import StoreError, StoreView
from harness.tools.context import ToolContext
from harness.tools.registry import LookbackInput, Tool, ToolInput, ToolOutput, ToolRejected

# ASSUMPTION: a quote shorter than this proves too little; see docs/decisions.md.
MIN_QUOTE_CHARS = 12
DEFAULT_CLAIMS = 50
MAX_CLAIMS = 200


def normalise(text: str) -> str:
    """Collapse every run of whitespace to one space and strip the ends."""
    return " ".join(text.split())


def agent_slug(agent_id: str) -> str:
    """``impact_analyst#2`` -> ``impact_analyst-2``: safe inside an object id."""
    return re.sub(r"[^A-Za-z0-9_]+", "-", agent_id).strip("-") or "agent"


# ------------------------------------------------------------------ shared rows


class ClaimRow(ToolOutput):
    claim_id: str
    version: int
    text: str
    source_id: str
    source_url: str
    quoted_span: str
    published_at: datetime
    retrieved_at: datetime
    confidence: float
    about: list[str]
    created_by: str | None

    @classmethod
    def of(cls, c: Claim) -> ClaimRow:
        return cls(
            claim_id=c.id,
            version=c.version,
            text=c.text,
            source_id=c.source_id,
            source_url=c.source_url,
            quoted_span=c.quoted_span,
            published_at=c.published_at,
            retrieved_at=c.retrieved_at,
            confidence=c.confidence,
            about=list(c.about),
            created_by=c.created_by,
        )


class PriceRefRow(ToolOutput):
    ticker: str
    start: datetime
    end: datetime


class EstimateRow(ToolOutput):
    estimate_id: str
    version: int
    outcome_id: str
    target_id: str
    status: str
    mean: float | None  # None unless status is "estimated": a null is never 0
    sd: float | None
    horizon_days: float
    claim_ids: list[str]
    price_refs: list[PriceRefRow]
    method: str
    rationale: str | None
    created_by: str | None

    @classmethod
    def of(cls, e: ImpactEstimate) -> EstimateRow:
        return cls(
            estimate_id=e.id,
            version=e.version,
            outcome_id=e.outcome_id,
            target_id=e.target_id,
            status=e.status,
            mean=e.mean,
            sd=e.sd,
            horizon_days=e.horizon / timedelta(days=1),
            claim_ids=list(e.claim_ids),
            price_refs=[PriceRefRow(**p.model_dump()) for p in e.price_refs],
            method=e.method,
            rationale=e.rationale,
            created_by=e.created_by,
        )


def visible_claim(view: StoreView, claim_id: str) -> Claim | None:
    try:
        found = view.get(claim_id)
    except StoreError:
        return None
    return found if isinstance(found, Claim) else None


def check_claims_visible(view: StoreView, claim_ids: list[str], as_of: datetime) -> None:
    missing = [cid for cid in claim_ids if visible_claim(view, cid) is None]
    if missing:
        raise ToolRejected("rejected", f"unknown claim id(s) at {as_of}: {missing}")


# ------------------------------------------------------------------ write_claim


class WriteClaimIn(ToolInput):
    source_id: NonBlankStr = Field(description="doc_id of the document the quote comes from.")
    quoted_span: NonBlankStr = Field(
        description=f"Exact words from the document text (at least {MIN_QUOTE_CHARS} characters)."
    )
    text: NonBlankStr = Field(description="The claim: one atomic statement the quote supports.")
    confidence: Unit = Field(description="How strongly the quote supports the claim, 0 to 1.")
    about: list[NonBlankStr] = Field(
        default_factory=list, description="Ids the claim is about (actors, targets, outcomes)."
    )


class WriteClaimOut(ToolOutput):
    claim_id: str
    source_url: str
    published_at: datetime


def write_claim(args: WriteClaimIn, ctx: ToolContext, as_of: datetime) -> WriteClaimOut:
    doc = ctx.data.text.get(args.source_id, as_of=as_of)
    if doc is None:
        raise ToolRejected(
            "rejected", f"source {args.source_id!r} is not visible at {as_of}; claim not stored"
        )
    quote = normalise(args.quoted_span)
    if len(quote) < MIN_QUOTE_CHARS:
        raise ToolRejected(
            "rejected", f"quoted_span must be at least {MIN_QUOTE_CHARS} characters; not stored"
        )
    if quote not in normalise(doc.text):
        raise ToolRejected(
            "rejected",
            f"quoted_span does not appear in the text of {args.source_id!r} "
            "(exact words, case-sensitive; whitespace may differ); claim not stored",
        )
    mine = ctx.store.objects.query(Claim, created_by=ctx.agent_id)
    claim = Claim(
        id=f"clm_{agent_slug(ctx.agent_id)}_{len(mine) + 1:03d}",
        created_at=ctx.clock.now(),
        text=args.text,
        source_id=doc.doc_id,
        source_url=doc.source_url,
        quoted_span=quote,
        retrieved_at=as_of,
        published_at=doc.published_at,
        confidence=args.confidence,
        about=list(args.about),
        created_by=ctx.agent_id,
    )
    ctx.store.objects.put(claim)
    return WriteClaimOut(
        claim_id=claim.id, source_url=claim.source_url, published_at=claim.published_at
    )


# ------------------------------------------------------------------ query_claims


class QueryClaimsIn(LookbackInput):
    about: str | None = Field(default=None, description="Only claims about this id.")
    source_id: str | None = None
    created_by: str | None = Field(default=None, description="Only claims by this agent.")
    contains: str | None = Field(default=None, description="Case-insensitive text substring.")
    limit: int = Field(default=DEFAULT_CLAIMS, ge=1, le=MAX_CLAIMS)


class QueryClaimsOut(ToolOutput):
    claims: list[ClaimRow]


def query_claims(args: QueryClaimsIn, ctx: ToolContext, as_of: datetime) -> QueryClaimsOut:
    filters: dict[str, Any] = {}
    if args.source_id is not None:
        filters["source_id"] = args.source_id
    if args.created_by is not None:
        filters["created_by"] = args.created_by
    found = ctx.store.objects.as_of(as_of).query(Claim, **filters)
    if args.about is not None:
        found = [c for c in found if args.about in c.about]
    if args.contains is not None:
        needle = args.contains.lower()
        found = [c for c in found if needle in c.text.lower()]
    return QueryClaimsOut(claims=[ClaimRow.of(c) for c in found[: args.limit]])


# ------------------------------------------------------------------ update_actor_profile


class StanceIn(ToolInput):
    topic: NonBlankStr
    position: NonBlankStr
    claim_ids: list[NonBlankStr] = Field(min_length=1, description="Claims backing the stance.")
    confidence: Unit


class UpdateProfileIn(ToolInput):
    actor_id: NonBlankStr = Field(description="Id of an existing actor profile (act_...).")
    stances: list[StanceIn] = Field(
        min_length=1, description="Stances to set; one with an existing topic replaces it."
    )


class UpdateProfileOut(ToolOutput):
    actor_id: str
    version: int
    topics: list[str]


def update_actor_profile(
    args: UpdateProfileIn, ctx: ToolContext, as_of: datetime
) -> UpdateProfileOut:
    try:
        profile = ctx.store.objects.get(args.actor_id)
    except StoreError:
        profile = None
    if not isinstance(profile, ActorProfile):
        raise ToolRejected("not_found", f"no actor profile {args.actor_id!r}")
    view = ctx.store.objects.as_of(as_of)
    check_claims_visible(view, [cid for s in args.stances for cid in s.claim_ids], as_of)
    merged = list(profile.stances)
    for new in args.stances:
        stance = Stance(**new.model_dump())
        at = next((i for i, s in enumerate(merged) if s.topic == stance.topic), None)
        if at is None:
            merged.append(stance)
        else:
            merged[at] = stance
    updated = profile.next_version(created_at=ctx.clock.now(), stances=merged)
    ctx.store.objects.put(updated)
    return UpdateProfileOut(
        actor_id=updated.id, version=updated.version, topics=[s.topic for s in merged]
    )


# ------------------------------------------------------------------ read_sibling_trail


class SiblingTrailIn(LookbackInput):
    outcome_id: str | None = Field(default=None, description="Only estimates for this outcome.")
    target_id: str | None = Field(default=None, description="Only estimates for this target.")


class SiblingTrailOut(ToolOutput):
    claims: list[ClaimRow]
    estimates: list[EstimateRow]


def read_sibling_trail(args: SiblingTrailIn, ctx: ToolContext, as_of: datetime) -> SiblingTrailOut:
    view = ctx.store.objects.as_of(as_of)

    def other(by: str | None) -> bool:
        return by is not None and by != ctx.agent_id

    filters: dict[str, Any] = {}
    if args.outcome_id is not None:
        filters["outcome_id"] = args.outcome_id
    if args.target_id is not None:
        filters["target_id"] = args.target_id
    claims = [c for c in view.query(Claim) if other(c.created_by)]
    estimates = [e for e in view.query(ImpactEstimate, **filters) if other(e.created_by)]
    return SiblingTrailOut(
        claims=[ClaimRow.of(c) for c in claims],
        estimates=[EstimateRow.of(e) for e in estimates],
    )


TOOLS = [
    Tool(
        "write_claim",
        "Store one sourced claim. `source_id` must be a document you can see now, and "
        "`quoted_span` must be exact words from its text; otherwise the claim is rejected.",
        WriteClaimIn,
        WriteClaimOut,
        write_claim,
    ),
    Tool(
        "query_claims",
        "Read stored claims, optionally filtered by subject, source, author or text.",
        QueryClaimsIn,
        QueryClaimsOut,
        query_claims,
        untrusted=True,
    ),
    Tool(
        "update_actor_profile",
        "Set stances on an existing actor profile. Every stance cites claim ids. A stance on an "
        "existing topic replaces it; the profile is stored as a new version.",
        UpdateProfileIn,
        UpdateProfileOut,
        update_actor_profile,
    ),
    Tool(
        "read_sibling_trail",
        "Read the claims and estimates other agents in this run have written (read-only).",
        SiblingTrailIn,
        SiblingTrailOut,
        read_sibling_trail,
        untrusted=True,
    ),
]
