"""query_claims, update_actor_profile and read_sibling_trail."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from tools_samples import AS_OF, EARLIER, LATER, make_context

from harness.core.models import ActorProfile, Claim, ImpactEstimate, Stance
from harness.store import RunStore
from harness.tools import knowledge
from harness.tools.context import ToolContext
from harness.tools.registry import Registry, ToolResult

ACTOR = "act_ACT_SENATE_R"


@pytest.fixture
def reg() -> Registry:
    return Registry(knowledge.TOOLS, {"r": frozenset(t.name for t in knowledge.TOOLS)})


def call(reg: Registry, ctx: ToolContext, name: str, **args: Any) -> ToolResult:
    return reg.call("r", name, args, ctx)


def claim(
    store: RunStore, cid: str, *, by: str, created_at: Any = AS_OF, about: list[str] | None = None
) -> Claim:
    c = Claim(
        id=cid,
        created_at=created_at,
        text=f"Claim {cid}.",
        source_id="doc_0004",
        source_url="synthetic://news/doc_0004",
        quoted_span="they will open more federal land",
        retrieved_at=created_at,
        published_at=AS_OF - timedelta(days=1),
        confidence=0.7,
        about=about or [ACTOR],
        created_by=by,
    )
    store.objects.put(c)
    return c


def estimate(store: RunStore, eid: str, *, by: str, target: str = "tgt_SYN_ENRG") -> None:
    store.objects.put(
        ImpactEstimate(
            id=eid,
            created_at=AS_OF,
            outcome_id="out_SENATE_D",
            target_id=target,
            status="estimated",
            mean=-0.05,
            sd=0.02,
            horizon=timedelta(days=1),
            claim_ids=["clm_a"],
            method="mechanism",
            rationale="drilling permits",
            created_by=by,
        )
    )


def ok(res: ToolResult) -> dict[str, Any]:
    assert res.ok, res.error
    assert res.result is not None
    return res.result


# ------------------------------------------------------------------ query_claims


def test_query_claims_filters(reg: Registry, ctx: ToolContext, run_store: RunStore) -> None:
    claim(run_store, "clm_a", by="stance_researcher#1")
    claim(run_store, "clm_b", by="stance_researcher#2", about=["tgt_SYN_ENRG"])
    ids = lambda **f: [c["claim_id"] for c in ok(call(reg, ctx, "query_claims", **f))["claims"]]  # noqa: E731
    assert ids() == ["clm_a", "clm_b"]
    assert ids(about=ACTOR) == ["clm_a"]
    assert ids(created_by="stance_researcher#2") == ["clm_b"]
    assert ids(contains="CLAIM CLM_B") == ["clm_b"]  # case-insensitive substring of the text
    assert ids(source_id="doc_9999") == []


def test_query_claims_respects_as_of(reg: Registry, ctx: ToolContext, run_store: RunStore) -> None:
    claim(run_store, "clm_old", by="x#1", created_at=EARLIER)
    claim(run_store, "clm_new", by="x#1", created_at=AS_OF)
    out = ok(call(reg, ctx, "query_claims", as_of=(EARLIER + timedelta(minutes=1)).isoformat()))
    assert [c["claim_id"] for c in out["claims"]] == ["clm_old"]
    clipped = call(reg, ctx, "query_claims", as_of=LATER.isoformat())
    assert clipped.as_of_clipped and len(ok(clipped)["claims"]) == 2


def test_query_claims_marks_quotes_untrusted(
    reg: Registry, ctx: ToolContext, run_store: RunStore
) -> None:
    claim(run_store, "clm_a", by="x#1")
    res = call(reg, ctx, "query_claims")
    assert res.untrusted_content
    assert ok(res)["claims"][0]["quoted_span"] == "they will open more federal land"


# ------------------------------------------------------------------ update_actor_profile


@pytest.fixture
def profile(run_store: RunStore) -> ActorProfile:
    p = ActorProfile(
        id=ACTOR,
        created_at=EARLIER,
        name="Actor R",
        kind="actor",
        stances=[Stance(topic="t_old", position="opposes", claim_ids=["clm_a"], confidence=0.5)],
    )
    claim(run_store, "clm_a", by="stance_researcher#1", created_at=EARLIER)
    run_store.objects.put(p)
    return p


def stance(topic: str, claim_ids: list[str], position: str = "supports") -> dict[str, Any]:
    return {"topic": topic, "position": position, "claim_ids": claim_ids, "confidence": 0.8}


def test_update_merges_by_topic_and_writes_a_new_version(
    reg: Registry, ctx: ToolContext, run_store: RunStore, profile: ActorProfile
) -> None:
    claim(run_store, "clm_b", by="stance_researcher#1")
    res = call(
        reg,
        ctx,
        "update_actor_profile",
        actor_id=ACTOR,
        stances=[stance("t_new", ["clm_b"]), stance("t_old", ["clm_a", "clm_b"], "supports")],
    )
    out = ok(res)
    assert out["version"] == 2
    latest = run_store.objects.get(ACTOR)
    assert isinstance(latest, ActorProfile) and latest.version == 2
    assert [(s.topic, s.position) for s in latest.stances] == [
        ("t_old", "supports"),  # replaced in place
        ("t_new", "supports"),  # appended
    ]
    assert latest.created_at == ctx.clock.now()
    assert run_store.objects.get(ACTOR, version=1) == profile  # v1 untouched


@pytest.mark.parametrize(
    ("kw", "code", "reason"),
    [
        ({"actor_id": "act_nobody"}, "not_found", "no actor profile"),
        ({"stances": [stance("t", ["clm_missing"])]}, "rejected", "clm_missing"),
        ({"stances": [stance("t", [])]}, "invalid_args", "claim_ids"),
        ({"stances": []}, "invalid_args", "stances"),
    ],
)
def test_update_rejections(
    reg: Registry,
    ctx: ToolContext,
    profile: ActorProfile,
    kw: dict[str, Any],
    code: str,
    reason: str,
) -> None:
    args = {"actor_id": ACTOR, "stances": [stance("t", ["clm_a"])]} | kw
    res = call(reg, ctx, "update_actor_profile", **args)
    assert res.error is not None and res.error.code == code and reason in res.error.message
    assert ctx.store.objects.get(ACTOR) == profile


def test_update_rejects_a_claim_written_after_as_of(
    reg: Registry, run_store: RunStore, profile: ActorProfile
) -> None:
    claim(run_store, "clm_future", by="x#1", created_at=LATER)
    ctx = make_context(run_store)
    res = call(
        reg, ctx, "update_actor_profile", actor_id=ACTOR, stances=[stance("t", ["clm_future"])]
    )
    assert res.error is not None and res.error.code == "rejected"


# ------------------------------------------------------------------ read_sibling_trail


def test_sibling_trail_shows_other_agents_only(reg: Registry, run_store: RunStore) -> None:
    me = make_context(run_store, agent_id="impact_analyst#1")
    claim(run_store, "clm_mine", by="impact_analyst#1")
    claim(run_store, "clm_theirs", by="stance_researcher#1")
    estimate(run_store, "est_mine", by="impact_analyst#1")
    estimate(run_store, "est_theirs", by="impact_analyst#2")
    estimate(run_store, "est_other_target", by="impact_analyst#3", target="tgt_SYN_NUL1")
    out = ok(call(reg, me, "read_sibling_trail"))
    assert [c["claim_id"] for c in out["claims"]] == ["clm_theirs"]
    assert [e["estimate_id"] for e in out["estimates"]] == ["est_other_target", "est_theirs"]
    est = next(e for e in out["estimates"] if e["estimate_id"] == "est_theirs")
    assert est["created_by"] == "impact_analyst#2" and est["rationale"] == "drilling permits"
    filtered = ok(call(reg, me, "read_sibling_trail", target_id="tgt_SYN_ENRG"))
    assert [e["estimate_id"] for e in filtered["estimates"]] == ["est_theirs"]


def test_sibling_trail_is_read_only_and_marked_untrusted(
    reg: Registry, run_store: RunStore
) -> None:
    me = make_context(run_store, agent_id="impact_analyst#1")
    estimate(run_store, "est_theirs", by="impact_analyst#2")
    before = run_store.objects.history("est_theirs")
    res = call(reg, me, "read_sibling_trail")
    assert res.ok and res.untrusted_content
    assert run_store.objects.history("est_theirs") == before
