"""7c v3 synthetic check: a scoped driver (GOV_XX, linked to SYN_XXUT only) on the mini fixture.

The decoy (SYN_NUL1, not linked) must get no term for it: no estimate (the tool refuses one),
no cell, no probability in its forecast, and a forecast that does not move with GOV_XX.
"""

from __future__ import annotations

import sys
from dataclasses import replace
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "agents"))
sys.path.insert(0, str(ROOT / "tests" / "runtime"))

from scripted import ScriptedLLM  # noqa: E402
from test_replay import END, config, replay  # noqa: E402

from harness.core.models import DriverMarket, Forecast, ImpactEstimate  # noqa: E402
from harness.core.scenario_config import DriverScope  # noqa: E402
from harness.data.filestore import FileStoreAdapter  # noqa: E402
from harness.llm.client import FakeLLM, LLMRequest, LLMResponse  # noqa: E402
from harness.runtime.forecasting import Forecaster  # noqa: E402
from harness.store import RunStore  # noqa: E402

FACT = "Most of its customers are in the XX territory."
EXPOSED, DECOY = "tgt_SYN_XXUT", "tgt_SYN_NUL1"


def proposal(target: str) -> dict[str, object]:
    return {
        "propose_estimate": {
            "outcome_id": "out_GOV_XX_yes",
            "target_id": target,
            "status": "estimated",
            "mean": -0.04,
            "sd": 0.05,
            "horizon_days": 1,
            "claim_ids": ["clm_stance_researcher-2_001"],
            "method": "stated policy mechanism",
            "rationale": "the stated policy cuts the company's business in that territory",
        }
    }


@pytest.fixture(scope="module")
def run(tmp_path_factory: pytest.TempPathFactory):  # type: ignore[no-untyped-def]
    cfg = config()
    cfg = replace(cfg, driver_scopes={"GOV_XX": DriverScope(targets={"SYN_XXUT": FACT})})
    roles = ScriptedLLM("mini_synthetic.yaml")
    # the GOV yes analyst tries both the linked target and the decoy
    roles.turns["impact_analyst#5"] = [[proposal(EXPOSED), proposal(DECOY)]]
    prompts: dict[str, str] = {}

    def answer(req: LLMRequest) -> LLMResponse:
        prompts.setdefault(str(req.metadata.get("agent_id")), req.system)
        assert req.metadata.get("role") != "orchestrator"
        return roles(req)

    out = tmp_path_factory.mktemp("scoped") / "run"
    result = replay(out, cfg=cfg, llm=FakeLLM(answer))
    return cfg, out, result, prompts


def test_the_decoy_gets_no_governor_term(run) -> None:  # type: ignore[no-untyped-def]
    cfg, out, result, prompts = run
    with RunStore.open(out / "store.sqlite", scenario_id=cfg.scenario.id, readonly=True) as s:
        view = s.objects.as_of(END)
        [gov] = view.query(DriverMarket, contract_id="GOV_XX")
        assert gov.target_scope == [EXPOSED]
        ests = view.query(ImpactEstimate)
        gov_cells = {(e.outcome_id, e.target_id) for e in ests if "GOV_XX" in e.outcome_id}
        assert {t for _, t in gov_cells} == {EXPOSED}  # opening analysts and the tool kept scope
        refused = [
            c for c in s.logs.tool_calls(run_id="replay_test") if not c.ok and DECOY in str(c.args)
        ]
        assert any("does not apply" in (c.error or "") for c in refused)
        fc = {f.target_id: f for f in view.query(Forecast)}
        assert "out_GOV_XX_yes" not in fc[DECOY].probabilities_used
        assert "out_GOV_XX_yes" in fc[EXPOSED].probabilities_used
        forecaster = Forecaster(
            s,
            FileStoreAdapter(ROOT / cfg.dataset),
            scenario_id=cfg.scenario.id,
            rules=cfg.scenario.trigger_rules,
            analysis=cfg.analysis,
            verify=cfg.verify,
        )
        at = END
        yes = {
            f.target_id: f
            for f in forecaster.compute([EXPOSED, DECOY], at, fixed={"GOV_XX": True}).forecasts
        }
        no = {
            f.target_id: f
            for f in forecaster.compute([EXPOSED, DECOY], at, fixed={"GOV_XX": False}).forecasts
        }
        assert yes[DECOY].mean == no[DECOY].mean  # GOV_XX's outcome cannot move the decoy
        assert yes[DECOY].status == no[DECOY].status
        assert yes[EXPOSED].mean is not None and no[EXPOSED].mean is not None
        assert yes[EXPOSED].mean - no[EXPOSED].mean == pytest.approx(-0.04, abs=0.01)


def test_the_linked_analyst_sees_the_exposure_fact_and_the_section(run) -> None:  # type: ignore[no-untyped-def]
    cfg, out, result, prompts = run
    gov = [
        p
        for a, p in prompts.items()
        if a.startswith("impact_analyst") and "out_GOV_XX_yes" in p.split("Your outcome:")[-1][:40]
    ]
    assert gov and FACT in gov[0] and "Drivers that apply to some targets only" in gov[0]
    assert "applies only to these targets" in gov[0]
    house = [p for a, p in prompts.items() if a == "impact_analyst#1"]
    assert house and FACT not in house[0]
