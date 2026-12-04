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
from typing import Any, Literal

from pydantic import Field, SerializerFunctionWrapHandler, model_serializer

from harness.core.footnotes import numbers_in
from harness.core.models import (
    ActorProfile,
    Claim,
    ImpactEstimate,
    MarketEvidence,
    NonBlankStr,
    Stance,
    Unit,
)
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


ANALYST_ROLES = frozenset({"impact_analyst", "independent_analyst"})
VERIFIER = frozenset({"independent_analyst", "reasoning_reviewer"})


def _role(agent_id: str | None) -> str | None:
    return agent_id.split("#", 1)[0] if agent_id else None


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
    exposure_basis: list[dict[str, Any]] | None = None  # 7c v2; left out when there is none
    note: str | None = None  # 7c v2.2: what the tool changed (a widened sd); left out when none

    @model_serializer(mode="wrap")
    def _drop_empty_exposure(self, handler: SerializerFunctionWrapHandler) -> Any:
        data = handler(self)
        if isinstance(data, dict):
            for key in ("exposure_basis", "note"):
                if getattr(self, key) is None:
                    data.pop(key, None)
        return data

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
            exposure_basis=(
                [f.model_dump(mode="json", exclude_none=True) for f in e.exposure_basis]
                if e.exposure_basis
                else None
            ),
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


# ------------------------------------------------------------------ write_market_claim (4b)

MARKET_FLAGS = (
    "thin_liquidity",
    "sign_opposite_prior",
    "few_windows",
    "confounded_nearby",
    "large_cross_venue_gap",
    "other",
)
MarketFlag = Literal[
    "thin_liquidity",
    "sign_opposite_prior",
    "few_windows",
    "confounded_nearby",
    "large_cross_venue_gap",
    "other",
]
MAX_MARKET_CLAIM_WORDS = 120


def render_evidence(m: MarketEvidence) -> str:
    """The code-written quote of a market-evidence record: every number the claim rests on."""
    return (
        f"market evidence {m.id} v{m.version} at {m.as_of.isoformat()}: target {m.target_id}, "
        f"driver {m.contract_id} on {m.venue}; beta {m.beta:.4f} (se {m.se:.4f}, "
        f"{m.beta_units}); p {m.p_value:.4g}; n {m.n} bars; {m.n_windows} event windows; "
        f"placebo p {m.placebo_p:.4g} over {m.placebo_n} windows; "
        f"{len(m.excluded_windows)} confounded bars excluded; se {m.se_method}"
        + ("; move condition waived (opening pass, no move yet)" if m.move_condition_waived else "")
    )


class WriteMarketClaimIn(ToolInput):
    evidence_id: NonBlankStr = Field(description="id of a market-evidence record that passed.")
    text: NonBlankStr = Field(
        description="Your reading of the numbers in words: no decimal numbers or percentages."
    )
    flags: list[MarketFlag] = Field(
        default_factory=list, description=f"Anything odd, from: {', '.join(MARKET_FLAGS)}."
    )


class WriteMarketClaimOut(ToolOutput):
    claim_id: str
    source_id: str
    quoted_span: str
    confidence: float
    flags: list[str]


def write_market_claim(
    args: WriteMarketClaimIn, ctx: ToolContext, as_of: datetime
) -> WriteMarketClaimOut:
    ev = (
        ctx.store.objects.as_of(as_of).get(args.evidence_id)
        if args.evidence_id.startswith("mev_")
        else None
    )
    if not isinstance(ev, MarketEvidence):
        raise ToolRejected(
            "rejected", f"market evidence {args.evidence_id!r} is not visible at {as_of}"
        )
    if ev.status != "passed":
        raise ToolRejected(
            "rejected", f"{ev.id} has status {ev.status}: only passed evidence can be cited"
        )
    nums = [n for n in numbers_in(args.text) if "." in n or n.endswith("%")]
    if nums:
        raise ToolRejected(
            "rejected",
            f"text: no decimal numbers or percentages ({', '.join(nums)}); the numbers come "
            "from the evidence record and are quoted by code",
        )
    words = len(args.text.split())
    if words > MAX_MARKET_CLAIM_WORDS:
        raise ToolRejected("rejected", f"text: {words} words, at most {MAX_MARKET_CLAIM_WORDS}")
    flags: list[str] = list(dict.fromkeys(args.flags))
    text = args.text.strip()
    if flags:
        text += f" Flags: {', '.join(flags)}."
    assert ev.p_value is not None and ev.placebo_p is not None
    # ASSUMPTION: confidence is set by code from the evidence, never by the model.
    confidence = round(min(0.99, max(0.0, 1.0 - max(ev.p_value, ev.placebo_p))), 4)
    mine = ctx.store.objects.query(Claim, created_by=ctx.agent_id)
    claim = Claim(
        id=f"clm_{agent_slug(ctx.agent_id)}_{len(mine) + 1:03d}",
        created_at=ctx.clock.now(),
        text=text,
        source_id=f"{ev.id}@v{ev.version}",
        source_url=f"store://market_evidence/{ev.id}?version={ev.version}",
        quoted_span=render_evidence(ev),
        retrieved_at=as_of,
        published_at=ev.as_of,
        confidence=confidence,
        about=[ev.target_id, f"mkt_{ev.contract_id}"],
        created_by=ctx.agent_id,
    )
    ctx.store.objects.put(claim)
    return WriteMarketClaimOut(
        claim_id=claim.id,
        source_id=claim.source_id,
        quoted_span=claim.quoted_span,
        confidence=confidence,
        flags=flags,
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
    if _role(ctx.agent_id) == "independent_analyst":
        # Phase 4d: the independent double estimate sees the shared evidence (researchers'
        # and the attributor's claims), never what analysts wrote (docs/decisions.md
        # "Verifier panel").
        found = [
            c
            for c in found
            if c.created_by == ctx.agent_id or _role(c.created_by) not in ANALYST_ROLES
        ]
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
    # Phase 4d: the verifier panel's own instances are not siblings (an analyst revising its
    # estimate must not see, or copy, the independent double estimate).
    claims = [
        c for c in view.query(Claim) if other(c.created_by) and _role(c.created_by) not in VERIFIER
    ]
    estimates = [
        e
        for e in view.query(ImpactEstimate, **filters)
        if other(e.created_by) and _role(e.created_by) not in VERIFIER
    ]
    return SiblingTrailOut(
        claims=[ClaimRow.of(c) for c in claims],
        estimates=[EstimateRow.of(e) for e in estimates],
    )


TOOLS = [
    Tool(
        "write_market_claim",
        "Write a claim about a passed market-evidence record: your reading in words (no decimal "
        "numbers or percentages) plus flags. The record's numbers are quoted by code.",
        WriteMarketClaimIn,
        WriteMarketClaimOut,
        write_market_claim,
    ),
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
