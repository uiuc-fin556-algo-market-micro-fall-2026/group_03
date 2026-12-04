"""The fixed-order research pass: planner -> stance researchers -> impact analysts."""

from __future__ import annotations

import re
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from agents_samples import done, mini_scenario, reply
from tools_samples import AS_OF, FIXTURE, RUN_ID

from harness.agents.research_pass import PassResult, analyst_groups, run_research_pass
from harness.core.models import ActorProfile, Claim, ImpactEstimate, ImpactTarget
from harness.data.filestore import FileStoreAdapter
from harness.llm.client import FakeLLM, LLMRequest, LLMResponse
from harness.store import RunStore

DATA = FileStoreAdapter(FIXTURE)
R_QUOTE = "they will open more federal land to oil and gas drilling"
D_QUOTE = "they will tighten drilling permits on federal land"

PLAN = {
    "actors": [
        {"entity_id": "ACT_SENATE_R", "why": "one side"},
        {"entity_id": "ACT_SENATE_D", "why": "other side"},
    ],
    "tasks": [
        {"actor_id": "ACT_SENATE_R", "question": "Plans for drilling on federal land?"},
        {"actor_id": "ACT_SENATE_D", "question": "Plans for drilling permits?"},
    ],
}


def claim(doc: str, quote: str, actor: str) -> dict[str, Any]:
    return {
        "source_id": doc,
        "quoted_span": quote,
        "text": f"{actor} states a plan on federal land drilling.",
        "confidence": 0.8,
        "about": [f"act_{actor}"],
    }


def stance(actor: str, claim_id: str, position: str) -> dict[str, Any]:
    return {
        "actor_id": f"act_{actor}",
        "stances": [
            {"topic": "drilling", "position": position, "claim_ids": [claim_id], "confidence": 0.8}
        ],
    }


def null(outcome: str, target: str) -> tuple[str, dict[str, Any]]:
    return (
        "declare_no_effect",
        {
            "outcome_id": outcome,
            "target_id": target,
            "reason": "no sourced link",
            "horizon_days": 1,
        },
    )


class Script:
    """FakeLLM script keyed by agent id and step, so concurrent roles stay deterministic."""

    def __init__(self, *, pause: float = 0.0) -> None:
        self.pause = pause
        self.order: list[str] = []
        self.active = 0
        self.max_active = 0
        self._lock = threading.Lock()

    def __call__(self, req: LLMRequest) -> LLMResponse:
        agent, step = req.metadata["agent_id"], req.metadata["step"]
        with self._lock:
            self.order.append(agent)
            self.active += 1
            self.max_active = max(self.max_active, self.active)
        try:
            if self.pause:
                time.sleep(self.pause)
            return self.respond(agent, step, req)
        finally:
            with self._lock:
                self.active -= 1

    def respond(self, agent: str, step: int, req: LLMRequest) -> LLMResponse:
        if agent == "planner#1":
            return reply(("submit_plan", PLAN)) if step == 1 else done("planned")
        if agent == "stance_researcher#1":  # ACT_SENATE_R
            steps = {
                1: reply(("write_claim", claim("doc_0004", R_QUOTE, "ACT_SENATE_R"))),
                2: reply(
                    (
                        "update_actor_profile",
                        stance("ACT_SENATE_R", "clm_stance_researcher-1_001", "opens land"),
                    )
                ),
            }
            return steps.get(step, done())
        if agent == "stance_researcher#2":  # ACT_SENATE_D
            steps = {
                1: reply(("write_claim", claim("doc_0005", D_QUOTE, "ACT_SENATE_D"))),
                2: reply(
                    (
                        "update_actor_profile",
                        stance("ACT_SENATE_D", "clm_stance_researcher-2_001", "tightens permits"),
                    )
                ),
            }
            return steps.get(step, done())
        # impact analysts: read the outcome and targets from the analyst's own prompt
        outcome = re.search(r"Your outcome: (out_\w+):", req.system).group(1)  # type: ignore[union-attr]
        mine = req.system.split("Your targets", 1)[1].split("Use horizon_days", 1)[0]
        targets = re.findall(r"^- (tgt_\w+):", mine, flags=re.M)
        if step > 1:
            return done()
        if outcome == "out_SENATE_D_yes" and targets == ["tgt_SYN_ENRG", "tgt_SYN_NUL1"]:
            return reply(
                (
                    "propose_estimate",
                    {
                        "outcome_id": outcome,
                        "target_id": "tgt_SYN_ENRG",
                        "status": "estimated",
                        "mean": -0.04,
                        "sd": 0.02,
                        "horizon_days": 1,
                        "claim_ids": ["clm_stance_researcher-2_001"],
                        "method": "mechanism",
                    },
                ),
                null(outcome, "tgt_SYN_NUL1"),
            )
        if outcome == "out_GOV_XX_no":
            return done("left everything open")  # its cells become pending
        return reply(*(null(outcome, t) for t in targets))


def run(
    tmp_path: Path, store: RunStore, script: Script, *, research: str = "", **kw: Any
) -> PassResult:
    cfg = mini_scenario(tmp_path, research=research)
    if "budget" in kw:
        budget = kw.pop("budget")
        cfg = type(cfg)(
            **{**cfg.__dict__, "scenario": cfg.scenario.model_copy(update={"budget": budget})}
        )
    return run_research_pass(
        cfg, data=DATA, store=store, llm=FakeLLM(script), run_id=RUN_ID, as_of=AS_OF, **kw
    )


# ------------------------------------------------------------------ the scripted pass


def test_full_pass_runs_in_order_and_stores_the_work(tmp_path: Path, run_store: RunStore) -> None:
    script = Script()
    res = run(tmp_path, run_store, script, max_concurrency=2)
    assert res.planner.status == "done"
    assert [r.agent_id for r in res.researchers] == ["stance_researcher#1", "stance_researcher#2"]
    assert all(r.status == "done" for r in res.researchers)
    assert len(res.analysts) == 6 and all(r.status == "done" for r in res.analysts)

    # fixed order: every planner call before any researcher call, researchers before analysts
    kinds = [a.split("#")[0] for a in script.order]
    first = {k: kinds.index(k) for k in set(kinds)}
    last = {k: len(kinds) - 1 - kinds[::-1].index(k) for k in set(kinds)}
    assert last["planner"] < first["stance_researcher"]
    assert last["stance_researcher"] < first["impact_analyst"]

    store = run_store.objects
    assert len(store.query(Claim)) == 2
    r = store.get("act_ACT_SENATE_R")
    assert isinstance(r, ActorProfile) and r.version == 2 and r.stances[0].position == "opens land"
    est = store.get("est_impact_analyst-3_out_SENATE_D_yes_tgt_SYN_ENRG")
    assert isinstance(est, ImpactEstimate) and est.mean == -0.04
    statuses = sorted(e.status for e in store.query(ImpactEstimate))
    assert statuses.count("estimated") == 1
    assert statuses.count("no_detectable_effect") == 9  # 4 analysts x 2 + 1
    assert statuses.count("pending") == 2  # the analyst that left its cells open
    assert sorted(res.pending) == [
        "est_impact_analyst-6_out_GOV_XX_no_tgt_SYN_ENRG",
        "est_impact_analyst-6_out_GOV_XX_no_tgt_SYN_NUL1",
    ]
    pend = store.get(res.pending[0])
    assert isinstance(pend, ImpactEstimate)
    assert pend.mean is None and pend.created_by is None and pend.method == "runtime"
    assert pend.rationale is not None and "impact_analyst#6" in pend.rationale


def test_analyst_prompt_carries_profiles_targets_and_horizon(
    tmp_path: Path, run_store: RunStore
) -> None:
    script = Script()
    seen: dict[str, str] = {}
    original = script.respond

    def spy(agent: str, step: int, req: LLMRequest) -> LLMResponse:
        seen.setdefault(agent, req.system)
        return original(agent, step, req)

    script.respond = spy  # type: ignore[method-assign]
    run(tmp_path, run_store, script, research="research: {horizon_days: 5}\n")
    system = seen["impact_analyst#3"]
    assert "out_SENATE_D_yes" in system and "tgt_SYN_ENRG" in system and "tgt_SYN_NUL1" in system
    assert "tightens permits" in system and "clm_stance_researcher-2_001" in system
    assert "horizon_days: 5" in system
    researcher = seen["stance_researcher#1"]
    assert "act_ACT_SENATE_R" in researcher and "Plans for drilling on federal land?" in researcher


def test_concurrency_is_limited_and_used(tmp_path: Path, run_store: RunStore) -> None:
    script = Script(pause=0.02)
    run(tmp_path, run_store, script, max_concurrency=2)
    assert script.max_active == 2


def test_concurrency_of_one_is_sequential(tmp_path: Path, run_store: RunStore) -> None:
    script = Script(pause=0.01)
    run(tmp_path, run_store, script, max_concurrency=1)
    assert script.max_active == 1


def test_groups_follow_the_setting(tmp_path: Path, run_store: RunStore) -> None:
    res = run(tmp_path, run_store, Script(), research="research: {analyst_group_size: 1}\n")
    assert len(res.analysts) == 12  # 6 outcomes x 2 groups of one


def test_analyst_groups() -> None:
    targets = [
        ImpactTarget(id=f"tgt_{i}", created_at=AS_OF, target_id=str(i), kind="asset")
        for i in range(5)
    ]
    assert [[t.id for t in g] for g in analyst_groups(targets, 2)] == [
        ["tgt_0", "tgt_1"],
        ["tgt_2", "tgt_3"],
        ["tgt_4"],
    ]
    assert analyst_groups([], 3) == []


# ------------------------------------------------------------------ budget


def test_low_budget_stops_cleanly_and_marks_the_rest_pending(
    tmp_path: Path, run_store: RunStore
) -> None:
    from harness.core.models import Budget

    script = Script()
    res = run(
        tmp_path, run_store, script, budget=Budget(max_llm_calls_per_run=3), max_concurrency=1
    )
    assert res.budget.llm_calls == 3 and res.budget.reason == "max_llm_calls_per_run"
    assert len(script.order) == 3
    assert all(r.status == "budget_exhausted" and r.steps == 0 for r in res.analysts)
    assert sorted(res.not_started) == sorted(r.agent_id for r in res.analysts) + [
        "stance_researcher#2"
    ]
    estimates = run_store.objects.query(ImpactEstimate)
    assert len(estimates) == 12 and {e.status for e in estimates} == {"pending"}
    assert all("budget_exhausted" in (e.rationale or "") for e in estimates)


def test_no_plan_means_no_researchers(tmp_path: Path, run_store: RunStore) -> None:
    class NoPlan(Script):
        def respond(self, agent: str, step: int, req: LLMRequest) -> LLMResponse:
            if agent == "planner#1":
                return done("no plan")
            return super().respond(agent, step, req)

    res = run(tmp_path, run_store, NoPlan())
    assert res.researchers == [] and res.plan.plan is None
    assert len(res.analysts) == 6


def test_clock_is_fixed_at_as_of(tmp_path: Path, run_store: RunStore) -> None:
    run(tmp_path, run_store, Script())
    stamps = {c.created_at for c in run_store.objects.query(Claim)}
    stamps |= {e.created_at for e in run_store.objects.query(ImpactEstimate)}
    assert stamps == {AS_OF}


@pytest.mark.parametrize("bad", [0, -2])
def test_max_concurrency_must_be_positive(tmp_path: Path, run_store: RunStore, bad: int) -> None:
    with pytest.raises(ValueError):
        run(tmp_path, run_store, Script(), max_concurrency=bad)


# ------------------------------------------------------------------ per-role budgets (2e)


def test_role_caps_follow_the_shares() -> None:
    from harness.agents.research_pass import role_token_cap
    from harness.core.scenario_config import ResearchSettings

    r = ResearchSettings()
    assert role_token_cap(r, 1_000_000, "planner", 1) == 50_000
    assert role_token_cap(r, 1_000_000, "stance_researcher", 7) == 50_000
    assert role_token_cap(r, 1_000_000, "impact_analyst", 12) == 33_333  # 0.40 since phase 4d
    assert role_token_cap(r, 1_000_000, "verifier", 1) == 100_000
    assert role_token_cap(r, 1_000_000, "reporter", 1) == 50_000
    assert role_token_cap(r, 1_000_000, "stance_researcher", 0) == 350_000


def test_researchers_that_never_finish_leave_budget_for_the_analysts(
    tmp_path: Path, run_store: RunStore
) -> None:
    from harness.core.models import Budget

    class Endless(Script):
        def respond(self, agent: str, step: int, req: LLMRequest) -> LLMResponse:
            if agent.startswith("stance_researcher"):
                return reply(("web_search", {"query": "x"}))  # never declares done
            return super().respond(agent, step, req)

    budget = Budget(max_llm_calls_per_run=1000, max_tokens_per_run=3000, max_steps_per_role=50)
    res = run(tmp_path, run_store, Endless(), budget=budget, max_concurrency=1)
    assert all(r.status == "role_budget_exhausted" for r in res.researchers)
    assert all(r.steps > 0 for r in res.analysts)


@pytest.mark.parametrize("on", [False, True])
def test_stance_doc_coverage_hands_out_every_document_before_as_of(
    tmp_path: Path, run_store: RunStore, on: bool
) -> None:
    """7c v2.1: each document published by as_of is listed for exactly one researcher."""
    script = Script()
    seen: dict[str, str] = {}
    original = script.respond

    def spy(agent: str, step: int, req: LLMRequest) -> LLMResponse:
        seen.setdefault(agent, req.system)
        return original(agent, step, req)

    script.respond = spy  # type: ignore[method-assign]
    research = "research: {stance_doc_coverage: true}\n" if on else ""
    run(tmp_path, run_store, script, research=research)
    docs = [d.doc_id for d in DATA.text.search("", as_of=AS_OF, limit=10_000)]
    assert docs
    systems = [seen[a] for a in ("stance_researcher#1", "stance_researcher#2")]
    for d in docs:
        listed = sum(f'"doc_id": "{d}"' in s for s in systems)
        assert listed == (1 if on else 0), d
