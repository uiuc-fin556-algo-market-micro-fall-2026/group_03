"""Helpers for the agent tests (imported by bare name, like tests/data/fixture.py)."""

from __future__ import annotations

from typing import Any

from harness.llm.client import LLMResponse, ToolCall, Usage

_counter = {"n": 0}


def reply(*calls: tuple[str, dict[str, Any]], text: str | None = None) -> LLMResponse:
    """A scripted model turn: optional text plus tool calls (name, arguments)."""
    tool_calls = []
    for name, args in calls:
        _counter["n"] += 1
        tool_calls.append(ToolCall(id=f"call_{_counter['n']}", name=name, arguments=args))
    return LLMResponse(
        text=text,
        tool_calls=tool_calls,
        model="fake-model",
        usage=Usage(input_tokens=10, output_tokens=5),
    )


def done(summary: str = "finished") -> LLMResponse:
    return reply(("declare_done", {"summary": summary}))


def mini_scenario(tmp_path: Any, *, targets: list[str] | None = None, research: str = "") -> Any:
    """A ScenarioConfig on the committed mini fixture (fixed targets, or discovery if [])."""
    from tools_samples import AS_OF, FIXTURE, SCENARIO_ID

    from harness.core.scenario_config import load_scenario

    tickers = ["SYN_ENRG", "SYN_NUL1"] if targets is None else targets
    text = (
        f"id: {SCENARIO_ID}\n"
        "question: If X happens, what happens to Y?\n"
        f"dataset: {FIXTURE}\n"
        "drivers: [HOUSE_D, SENATE_D, GOV_XX]\n"
        f"targets: [{', '.join(tickers)}]\n" + research
    )
    path = tmp_path / "scenario.yaml"
    path.write_text(text)
    return load_scenario(path, created_at=AS_OF)


def seed_report_store(store: Any) -> dict[str, Any]:
    """A small finished research state for report tests: 2 drivers, 2 targets, claims, estimates.

    SYN_ENRG gets one estimated cell (out_A_yes) and nulls elsewhere; SYN_NUL1 is all null.
    Returns the pieces the report builder needs (probabilities, aggregate result).
    """
    from datetime import timedelta

    from tools_samples import AS_OF, SCENARIO_ID

    from harness.agents.probabilities import DriverProbability
    from harness.core.models import (
        Claim,
        DriverMarket,
        ImpactEstimate,
        ImpactTarget,
        Outcome,
        Scenario,
    )
    from harness.quant.aggregate import Driver, aggregate

    objs = store.objects
    objs.put(
        Scenario(
            id=SCENARIO_ID,
            created_at=AS_OF,
            question="If X happens, what happens to Y?",
            driver_market_ids=["mkt_A", "mkt_B"],
            target_ids=["tgt_SYN_ENRG", "tgt_SYN_NUL1"],
        )
    )
    for cid, title in (("A", "Contract A in 2026"), ("B", "Contract B")):
        objs.put(
            DriverMarket(
                id=f"mkt_{cid}",
                created_at=AS_OF,
                contract_id=cid,
                venue="VENUE_A",
                title=title,
                outcome_id=f"out_{cid}_yes",
                resolves_at=AS_OF + timedelta(days=9),
            )
        )
        objs.put(
            Outcome(
                id=f"out_{cid}_yes", created_at=AS_OF, label=f"{cid} yes", components={cid: True}
            )
        )
        objs.put(
            Outcome(
                id=f"out_{cid}_no",
                created_at=AS_OF,
                label=f"not: {cid} yes",
                components={cid: False},
            )
        )
    targets = []
    for t, name in (
        ("SYN_ENRG", "Synthetic Petroleum Corp"),
        ("SYN_NUL1", "Synthetic Consumer Brands"),
    ):
        target = ImpactTarget(
            id=f"tgt_{t}",
            created_at=AS_OF,
            target_id=t,
            kind="asset",
            ticker=t,
            metadata={"name": name},
        )
        objs.put(target)
        targets.append(target)
    claim = Claim(
        id="clm_r-1_001",
        created_at=AS_OF,
        text="D plans to tighten permits.",
        source_id="doc_0005",
        source_url="synthetic://news/doc_0005",
        quoted_span="they will tighten drilling permits on federal land",
        retrieved_at=AS_OF,
        published_at=AS_OF - timedelta(hours=8),
        confidence=0.8,
        created_by="stance_researcher#1",
    )
    objs.put(claim)
    estimates = []
    for oid in ("out_A_yes", "out_A_no", "out_B_yes", "out_B_no"):
        for t in ("SYN_ENRG", "SYN_NUL1"):
            numeric = oid == "out_A_yes" and t == "SYN_ENRG"
            e = ImpactEstimate(
                id=f"est_a-1_{oid}_tgt_{t}",
                created_at=AS_OF,
                outcome_id=oid,
                target_id=f"tgt_{t}",
                status="estimated" if numeric else "no_detectable_effect",
                mean=-0.04 if numeric else None,
                sd=0.02 if numeric else None,
                horizon=timedelta(days=1),
                claim_ids=["clm_r-1_001"] if numeric else [],
                method="mechanism" if numeric else "declare_no_effect",
                rationale="permits cut output" if numeric else "no sourced link",
                created_by="impact_analyst#1",
            )
            objs.put(e)
            estimates.append(e)
    probabilities = {
        "A": DriverProbability(
            contract_id="A",
            venue="VENUE_A",
            p=0.6,
            method="mid",
            quote_ts=AS_OF,
            bid=0.58,
            ask=0.62,
            last=0.6,
        ),
        "B": DriverProbability(
            contract_id="B",
            venue="VENUE_A",
            p=0.3,
            method="mid",
            quote_ts=AS_OF,
            bid=0.29,
            ask=0.31,
            last=0.3,
        ),
    }
    drivers = [Driver(c, f"out_{c}_yes", f"out_{c}_no") for c in ("A", "B")]
    agg = aggregate(
        scenario_id=SCENARIO_ID,
        as_of=AS_OF,
        targets=targets,
        drivers=drivers,
        probabilities={k: v.p for k, v in probabilities.items()},
        estimates=estimates,
        claims={claim.id: claim},
    )
    for f in agg.forecasts:
        objs.put(f)
    return {"probabilities": probabilities, "aggregate": agg, "drivers": drivers}
