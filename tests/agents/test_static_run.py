"""End-to-end static runs with scripted FakeLLM (phase-2.md "Tests (all with FakeLLM)")."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
from scripted import ScriptedLLM
from tools_samples import AS_OF, FIXTURE

from harness.agents.static_run import StaticRunResult, run_static
from harness.core.models import Budget, Claim, Forecast, ImpactEstimate
from harness.core.scenario_config import ScenarioConfig, load_scenario
from harness.data.filestore import FileStoreAdapter
from harness.llm.client import FakeLLM
from harness.store import RunStore
from harness.tools.knowledge import normalise

SCENARIOS = Path(__file__).resolve().parents[1] / "fixtures" / "scenarios"
DATA = FileStoreAdapter(FIXTURE)


def config(name: str = "mini_synthetic.yaml", **budget: int) -> ScenarioConfig:
    cfg = load_scenario(SCENARIOS / name, created_at=AS_OF)
    if budget:
        new_budget = cfg.scenario.budget.model_copy(update=budget)
        Budget.model_validate(new_budget.model_dump())
        cfg = ScenarioConfig(
            **{**cfg.__dict__, "scenario": cfg.scenario.model_copy(update={"budget": new_budget})}
        )
    return cfg


def run(tmp_path: Path, cfg: ScenarioConfig, *scripts: str) -> StaticRunResult:
    return run_static(
        cfg,
        data=DATA,
        run_dir=tmp_path / "run_test",
        run_id="run_test",
        llm=FakeLLM(ScriptedLLM(*(scripts or ("mini_synthetic.yaml",)))),
        as_of=AS_OF,
        max_concurrency=2,
        git_commit="0" * 40,
        config_hash=cfg.config_hash,
    )


def store_of(res: StaticRunResult) -> RunStore:
    return RunStore.open(res.run_dir / "store.sqlite", scenario_id=res.scenario_id)


def report(res: StaticRunResult) -> tuple[str, dict[str, Any]]:
    return res.report_md.read_text(), json.loads(res.report_json.read_text())


# ------------------------------------------------------------------ scripted end-to-end


def test_scripted_run_finishes_and_the_report_passes_the_check(tmp_path: Path) -> None:
    res = run(tmp_path, config())
    assert res.check.ok, res.check.problems
    md, js = report(res)
    assert js["check"] == {"ok": True, "problems": []}
    assert res.pass_result.planner.status == "done"
    assert all(r.status == "done" for r in res.pass_result.researchers)
    assert all(r.status == "done" for r in res.pass_result.analysts)
    assert res.reporter is not None and res.reporter.status == "done"
    assert res.pass_result.pending == []

    by_target = {f["target_id"]: f for f in js["forecasts"]}
    assert by_target["tgt_SYN_ENRG"]["status"] == "estimated"
    assert by_target["tgt_SYN_ENRG"]["mean"] == pytest.approx(
        js["probabilities"][1]["p"] * -0.05 + (1 - js["probabilities"][1]["p"]) * 0.03
    )
    for t in ("tgt_SYN_XXUT", "tgt_SYN_NUL1", "tgt_SYN_WEAK"):
        assert by_target[t]["status"] == "no_detectable_effect" and by_target[t]["mean"] is None
    assert "Only tgt_SYN_ENRG shows a detectable effect" in md


def test_every_stored_claim_passes_the_source_rule(tmp_path: Path) -> None:
    res = run(tmp_path, config())
    with store_of(res) as store:
        claims = store.objects.query(Claim)
        assert len(claims) == 2
        for c in claims:
            doc = DATA.text.get(c.source_id, as_of=AS_OF)
            assert doc is not None and doc.source_url == c.source_url
            assert normalise(c.quoted_span) in normalise(doc.text)
            assert c.published_at <= AS_OF


def test_run_record_logs_and_files(tmp_path: Path) -> None:
    res = run(tmp_path, config())
    assert res.report_md == tmp_path / "run_test" / "report.md"
    assert res.report_json == tmp_path / "run_test" / "report.json"
    with store_of(res) as store:
        rec = store.logs.run("run_test")
        assert rec is not None and rec.scenario_id == "scn_mini_synthetic"
        assert rec.dataset_manifest["dataset_id"] == "mini" and rec.git_commit == "0" * 40
        assert len(store.logs.llm_calls()) == res.budget.llm_calls
        assert store.logs.tool_calls()
        assert len(store.objects.query(Forecast)) == 4


# ------------------------------------------------------------------ bad tool use: run continues


def test_bad_tool_use_gets_structured_errors_and_the_run_continues(tmp_path: Path) -> None:
    res = run(tmp_path, config(), "mini_synthetic.yaml", "mini_errors.yaml")
    assert res.check.ok, res.check.problems
    r1 = res.pass_result.researchers[0]
    assert r1.agent_id == "stance_researcher#1" and r1.status == "done"
    with store_of(res) as store:
        calls = store.logs.tool_calls(agent_id="stance_researcher#1")
        web = next(c for c in calls if c.tool == "web_search")
        assert web.ok and web.as_of == AS_OF and web.as_of_requested is not None  # clipped
        bad_claim = next(c for c in calls if c.tool == "write_claim" and not c.ok)
        assert bad_claim.error is not None and bad_claim.error.startswith("rejected")
        future = next(c for c in calls if c.tool == "fetch_page")
        assert not future.ok and (future.error or "").startswith("not_found")
        llm = store.logs.llm_calls(agent_id="stance_researcher#1")
        assert any(not c.ok and "not offered" in (c.error or "") for c in llm)
        assert store.objects.get("clm_stance_researcher-1_001") is not None


# ------------------------------------------------------------------ budget cap


def test_low_budget_stops_cleanly_marks_pending_and_says_so(tmp_path: Path) -> None:
    res = run(tmp_path, config(max_llm_calls_per_run=3))
    assert res.budget.llm_calls == 3 and res.budget.reason == "max_llm_calls_per_run"
    assert res.check.ok, res.check.problems
    md, js = report(res)
    assert {f["status"] for f in js["forecasts"]} == {"pending"}
    assert all(c["status"] == "pending" for c in js["matrix"])
    notes = md.split("## Notes")[1].split("## ")[0]
    assert "Budget exhausted (max_llm_calls_per_run)" in notes
    assert "24 outcome × target cells are pending" in notes
    assert "did not start" in notes
    assert res.reporter is not None and res.reporter.status == "budget_exhausted"
    assert "_The reporter wrote no summary._" in md
    with store_of(res) as store:
        assert {e.status for e in store.objects.query(ImpactEstimate)} == {"pending"}


# ------------------------------------------------------------------ discovery


def test_discovery_drops_low_scores_and_counts_honestly(tmp_path: Path) -> None:
    res = run(tmp_path, config("mini_discovery.yaml"), "mini_synthetic.yaml", "mini_discovery.yaml")
    assert res.check.ok, res.check.problems
    md, js = report(res)
    d = js["discovery"]
    assert (d["proposed"], d["kept"], d["with_effect"], d["auto_accepted"]) == (4, 2, 1, True)
    assert dict(map(tuple, d["dropped"])) == {
        "SYN_NUL1": "score 0.2 below min_target_score 0.5",
        "SYN_GONE": "no price data at as_of",
    }
    section = md.split("## Target discovery")[1].split("## ")[0]
    assert "4 targets were proposed; 2 were kept and 1 showed a detectable effect" in section
    assert "accepted automatically" in section and "SYN_NUL1" in section
    assert js["targets"] == ["tgt_SYN_ENRG", "tgt_SYN_XXUT"]


# ------------------------------------------------------------------ null handling


def test_all_null_target_reads_no_detectable_effect_in_both_files_never_zero(
    tmp_path: Path,
) -> None:
    res = run(tmp_path, config())
    md, js = report(res)
    row = next(ln for ln in md.splitlines() if ln.startswith("| tgt_SYN_NUL1"))
    assert "no detectable effect" in row and not re.search(r"(?<![\w.])-?0\.0+\b", row)
    col = [
        ln.split("|")[4]
        for ln in md.split("## Conditional matrix")[1].splitlines()
        if ln.startswith("| out_")
    ]
    assert col and all("no detectable effect" in c for c in col)  # the SYN_NUL1 column
    j = next(f for f in js["forecasts"] if f["target_id"] == "tgt_SYN_NUL1")
    assert j["status"] == "no_detectable_effect" and j["mean"] is None and j["ci_low"] is None
    for c in js["matrix"]:
        if c["target_id"] == "tgt_SYN_NUL1":
            assert c["status"] == "no_detectable_effect" and c["mean"] is None


def test_scripted_run_with_bayesian_aggregation(tmp_path: Path) -> None:
    """``analysis.aggregation: bayesian`` (phase 4c): Monte Carlo forecasts, notes say so."""
    cfg = config()
    cfg = ScenarioConfig(
        **{**cfg.__dict__, "analysis": cfg.analysis.model_copy(update={"aggregation": "bayesian"})}
    )
    res = run(tmp_path, cfg)
    assert res.check.ok, res.check.problems
    md, js = report(res)
    by_target = {f["target_id"]: f for f in js["forecasts"]}
    assert by_target["tgt_SYN_ENRG"]["status"] == "estimated"
    for t in ("tgt_SYN_XXUT", "tgt_SYN_NUL1", "tgt_SYN_WEAK"):
        assert by_target[t]["status"] == "no_detectable_effect" and by_target[t]["mean"] is None
    s = store_of(res)
    try:
        f = s.objects.get("fct_tgt_SYN_ENRG")
        assert f is not None and f.method == "bayesian"  # type: ignore[attr-defined]
        assert f.mc_draws == cfg.analysis.mc_draws  # type: ignore[attr-defined]
    finally:
        s.close()
    assert "Gaussian copula" in md and "Monte Carlo" in md


# ------------------------------------------------------------------ verification (phase 4d)


def verified(cfg: ScenarioConfig) -> ScenarioConfig:
    from harness.core.scenario_config import VerifySettings

    return ScenarioConfig(
        **{**cfg.__dict__, "verify": VerifySettings(enabled=True, double_estimate_sample_rate=0.0)}
    )


class PassingJudges(ScriptedLLM):
    def __call__(self, req: Any) -> Any:
        if req.metadata.get("role") == "reasoning_reviewer":
            from agents_samples import reply

            return reply(("submit_verdict", {"verdict": "pass"}))
        return super().__call__(req)


def run_judged(tmp_path: Path, cfg: ScenarioConfig) -> StaticRunResult:
    return run_static(
        cfg,
        data=DATA,
        run_dir=tmp_path / "run_test",
        run_id="run_test",
        llm=FakeLLM(PassingJudges("mini_synthetic.yaml")),
        as_of=AS_OF,
        max_concurrency=2,
        git_commit="0" * 40,
        config_hash=cfg.config_hash,
    )


def test_a_verified_static_run_reports_what_the_panel_did(tmp_path: Path) -> None:
    res = run_judged(tmp_path, verified(config()))
    assert res.check.ok, res.check.problems
    md, js = report(res)
    v = js["run_info"]["verification"]
    assert v["estimates"] and set(v["estimates"]) == {"accepted"} and v["awaiting_review"] == 0
    by_target = {f["target_id"]: f for f in js["forecasts"]}
    assert by_target["tgt_SYN_ENRG"]["status"] == "estimated"
    assert "Verifier panel:" in md and "Only accepted estimates reach the forecast" in md


def test_estimates_left_unverified_by_the_budget_read_awaiting_review_never_pending(
    tmp_path: Path,
) -> None:
    probe = run(tmp_path / "probe", config())  # the same research without verification
    with store_of(probe) as s:
        research_calls = len([c for c in s.logs.llm_calls() if c.role != "reporter"])
    res = run_judged(tmp_path, verified(config(max_llm_calls_per_run=research_calls)))
    md, js = report(res)
    v = js["run_info"]["verification"]
    assert v["awaiting_review"] > 0 and v["estimates"].get("accepted", 0) == 0
    statuses = {f["target_id"]: f["status"] for f in js["forecasts"]}
    assert statuses["tgt_SYN_ENRG"] == "awaiting_review"
    assert "pending" not in statuses.values()
    assert all(c["status"] != "pending" for c in js["matrix"])
    assert "awaiting review" in md
    assert f"{v['awaiting_review']} estimate(s) are awaiting review" in md
