"""Replay with the verifier panel on (phase-4.md §4d), on the committed mini fixture.

Research roles answer from the phase-2 script; the reasoning reviewer passes everything; the
double estimate is off (sample rate 0, no large changes in this short replay) unless a test
turns it on. Checks: only verified estimates reach the forecast; the number of judge calls per
event equals the cost formula; a tight budget leaves estimates "awaiting review", counted in the
run summary, never accepted and never plain pending.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from test_replay import END, ROOT, START, ReplayResult, config, open_store, replay, scripted

from harness.core.models import Forecast, ImpactEstimate, Verification
from harness.core.scenario_config import ScenarioConfig, VerifySettings
from harness.llm.client import FakeLLM, LLMRequest, LLMResponse, ToolCall, Usage
from harness.verify.accepted import is_verifier_estimate, latest_review

assert ROOT and END


def verified(cfg: ScenarioConfig | None = None, **verify: Any) -> ScenarioConfig:
    cfg = cfg or config()
    return replace(
        cfg,
        verify=VerifySettings(**({"enabled": True, "double_estimate_sample_rate": 0.0} | verify)),
    )


def with_judges() -> FakeLLM:
    roles = scripted()

    def answer(req: LLMRequest) -> LLMResponse:
        if req.metadata.get("role") == "reasoning_reviewer":
            return LLMResponse(
                tool_calls=[ToolCall(id="v", name="submit_verdict", arguments={"verdict": "pass"})],
                model="fake",
                usage=Usage(input_tokens=20, output_tokens=5),
            )
        return roles.complete(req.system, req.messages, req.tools, metadata=req.metadata)

    return FakeLLM(answer)


def proposed(view: Any) -> list[ImpactEstimate]:
    """The latest proposed estimates in a store view (not placeholders, not double estimates)."""
    return [
        e
        for e in view.query(ImpactEstimate)
        if e.created_by is not None and not is_verifier_estimate(e)
    ]


@pytest.fixture(scope="module")
def verified_run(tmp_path_factory: pytest.TempPathFactory) -> ReplayResult:
    return replay(tmp_path_factory.mktemp("ver") / "run", cfg=verified(), llm=with_judges())


def test_every_forecast_input_has_an_accepted_review(verified_run: ReplayResult) -> None:
    with open_store(verified_run) as s:
        forecasts = s.objects.query(Forecast)
        assert forecasts
        for f in forecasts:
            for eid in f.input_estimate_ids:
                est = s.objects.get(eid)
                assert isinstance(est, ImpactEstimate)
                if est.created_by is None:
                    continue  # a runtime placeholder carries no number
                versions = [
                    v.subject_version
                    for v in s.objects.history(f"ver_{eid}")
                    if isinstance(v, Verification) and v.outcome == "accepted"
                ]
                assert versions, eid


def test_judge_calls_per_event_match_the_cost_formula(verified_run: ReplayResult) -> None:
    """R = 1 call per review that ran the reviewer, q = 0 (no double estimates), no revisions."""
    v = verified_run.verification
    assert v and v["awaiting_review"] == 0
    with open_store(verified_run) as s:
        reviews = [
            r
            for x in s.objects.query(Verification)
            for r in s.objects.history(x.id)
            if isinstance(r, Verification)
        ]
        ran = [
            r
            for r in reviews
            if (g := r.gate("reasoning_review")) is not None and g.status != "skipped"
        ]
        expected: dict[str, int] = {}
        for r in ran:
            expected[r.event_id or "none"] = expected.get(r.event_id or "none", 0) + 1
        judge_calls = len(s.logs.llm_calls(role="reasoning_reviewer"))
    per_event = {k: e["judges"] for k, e in v["llm_calls"]["per_event"].items() if e["judges"]}
    assert per_event == expected
    assert v["llm_calls"]["judges"] == judge_calls == len(ran)
    assert verified_run.manifest["verification"] == v


def test_the_setup_pass_is_reviewed_before_its_first_forecast(verified_run: ReplayResult) -> None:
    with open_store(verified_run) as s:
        view = s.objects.as_of(START)
        setup_estimates = proposed(view)
        assert setup_estimates
        for est in setup_estimates:
            last = latest_review(view, est.id, est.version)
            assert last is not None and last.event_id == "evt_setup"
        for f in view.query(Forecast):  # the first forecasts use only reviewed estimates
            assert all(
                latest_review(view, eid) is not None
                or (isinstance(e := view.get(eid), ImpactEstimate) and e.created_by is None)
                for eid in f.input_estimate_ids
            )


def setup_calls(tmp: Path) -> int:
    """LLM calls of the initial research pass (no verification): the tight budget below."""
    r = replay(tmp / "probe", llm=scripted(), end=START + timedelta(hours=1))
    with open_store(r) as s:
        return len([c for c in s.logs.llm_calls() if c.created_at <= START])


def test_a_tight_budget_leaves_estimates_awaiting_review_and_counts_them(tmp_path: Path) -> None:
    calls = setup_calls(tmp_path)
    two_reviews = calls + 2  # the setup pass, then exactly two reviewer calls
    cfg = verified(config(max_llm_calls_per_run=two_reviews))
    r = replay(tmp_path / "run", cfg=cfg, llm=with_judges())
    with open_store(r) as s:
        view = s.objects.as_of(r.days[-1].clock_time)
        latest = proposed(view)
        outcomes = [latest_review(view, e.id, e.version) for e in latest]
        accepted = [
            o for o in outcomes if o is not None and o.outcome == "accepted" and o.llm_calls
        ]
        waiting = [o for o in outcomes if o is not None and o.outcome == "awaiting_review"]
        assert len(s.logs.llm_calls(role="reasoning_reviewer")) == 2
        held = {k: v for f in view.query(Forecast) for k, v in f.held_estimates.items()}
    assert len(accepted) == 2
    assert len(waiting) == len(latest) - len(
        [o for o in outcomes if o is not None and o.outcome == "accepted"]
    )
    assert r.verification["awaiting_review"] == len(waiting) > 0
    assert set(held.values()) == {"awaiting_review"} and len(held) == len(waiting)
    with open_store(r) as s:
        for f in s.objects.as_of(r.days[-1].clock_time).query(Forecast):
            if f.held_estimates and f.status == "pending":
                assert all(v == "awaiting_review" for v in f.held_estimates.values())
