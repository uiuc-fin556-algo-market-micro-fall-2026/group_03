"""GET /scenarios/{id}/targets/{target}/graph (phase-5.md §5a): nodes, edges, rejected claims and
the forecast's arithmetic, all computed in code."""

from __future__ import annotations

import shutil
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from api_run import LOCAL, SCENARIO_ID, START
from conftest import open_data
from fastapi.testclient import TestClient

from harness.api.app import create_app
from harness.core.models import Forecast, GateResult, Verification
from harness.store import RunStore, ToolCallRecord

BASE = f"/scenarios/{SCENARIO_ID}/targets"


def graph(client: TestClient, target: str = "SYN_ENRG", **params: str) -> dict[str, Any]:
    r = client.get(f"{BASE}/{target}/graph", params=params)
    assert r.status_code == 200, r.text
    body: dict[str, Any] = r.json()
    return body


def by_kind(body: dict[str, Any], kind: str) -> list[dict[str, Any]]:
    return [n for n in body["nodes"] if n["kind"] == kind]


def test_columns_and_edges_join_existing_nodes(client: TestClient) -> None:
    body = graph(client)
    ids = {n["id"] for n in body["nodes"]}
    assert all(e["source"] in ids and e["target"] in ids for e in body["edges"])
    cols = {n["kind"]: n["column"] for n in body["nodes"]}
    assert cols == {
        "source": 0,
        "claim": 1,
        "market_evidence": 1,
        "outcome_estimate": 2,
        "forecast": 3,
    }
    assert {n["ref"] for n in by_kind(body, "source")} == {"doc_0004", "doc_0005"}
    assert {n["ref"] for n in by_kind(body, "claim")} == {
        "clm_stance_researcher-1_001",
        "clm_stance_researcher-2_001",
    }
    assert len(by_kind(body, "outcome_estimate")) == 6
    [f] = by_kind(body, "forecast")
    assert f["status"] == "estimated" and f["ref"].startswith("fct_tgt_SYN_ENRG@v")


def test_claims_link_their_source_and_the_outcome_they_support(client: TestClient) -> None:
    body = graph(client)
    edges = {(e["source"], e["target"], e["kind"]) for e in body["edges"]}
    assert ("src:doc_0005", "claim:clm_stance_researcher-2_001", "quotes") in edges
    assert ("claim:clm_stance_researcher-2_001", "cell:out_SENATE_D_yes", "cites") in edges
    assert ("claim:clm_stance_researcher-1_001", "cell:out_SENATE_D_no", "cites") in edges
    claim = next(n for n in by_kind(body, "claim") if n["ref"] == "clm_stance_researcher-1_001")
    assert claim["details"]["span"]["exact"] is True and claim["rejected"] is False


def test_market_evidence_that_did_not_pass_is_shown_as_not_used(client: TestClient) -> None:
    body = graph(client)
    [m] = by_kind(body, "market_evidence")
    assert m["status"] == "insufficient_data" and m["details"]["used"] is False
    kinds = {(e["target"], e["kind"]) for e in body["edges"] if e["source"] == m["id"]}
    assert kinds == {("cell:out_HOUSE_D_yes", "not_used"), ("cell:out_HOUSE_D_no", "not_used")}


def test_null_outcome_estimates_have_no_mean(client: TestClient) -> None:
    body = graph(client)
    cells = by_kind(body, "outcome_estimate")
    nulls = [c for c in cells if c["status"] == "no_detectable_effect"]
    assert len(nulls) == 4
    for c in nulls:
        assert "mean" not in c["details"] and "sd" not in c["details"]
    est = {c["id"]: c for c in cells if c["status"] == "estimated"}
    assert est["cell:out_SENATE_D_yes"]["details"]["mean"] == -0.05


def test_the_forecast_arithmetic(client: TestClient, store: RunStore) -> None:
    body = graph(client)
    a = body["arithmetic"]
    f = store.objects.get("fct_tgt_SYN_ENRG")
    assert isinstance(f, Forecast) and a["version"] == f.version
    weights = {e["source"]: e["weight"] for e in body["edges"] if e["kind"] == "weighted"}
    total = 0.0
    for d in a["drivers"]:
        for t in d["terms"]:
            assert t["probability"] == f.probabilities_used[t["outcome_id"]]
            assert weights[f"cell:{t['outcome_id']}"] == t["probability"]
            if t["cell_status"] == "estimated":
                assert t["product"] == pytest.approx(t["probability"] * t["cell_mean"])
                total += t["product"]
            else:
                assert "product" not in t and "cell_mean" not in t and t["note"]
        if all(t["cell_status"] != "estimated" for t in d["terms"]):
            assert "contribution" not in d  # a null driver adds nothing, never "0"
    assert a["analytic_mean"] == pytest.approx(total)
    assert a["forecast_mean"] == f.mean
    assert abs(a["analytic_mean"] - a["forecast_mean"]) < 0.01  # MC with a band, 2000 draws


def test_a_null_target_has_arithmetic_without_a_number(client: TestClient) -> None:
    a = graph(client, "SYN_NUL1")["arithmetic"]
    assert a["status"] == "no_detectable_effect"
    assert "analytic_mean" not in a and "forecast_mean" not in a
    assert all("product" not in t for d in a["drivers"] for t in d["terms"])


def test_nothing_from_after_as_of(client: TestClient) -> None:
    early = graph(client, as_of=(START + timedelta(minutes=1)).isoformat())
    late = graph(client)
    assert early["meta"]["as_of"] < late["meta"]["as_of"]
    assert {n["ref"] for n in by_kind(early, "claim")} <= {n["ref"] for n in by_kind(late, "claim")}
    for n in by_kind(early, "claim"):
        assert n["details"]["retrieved_at"] <= early["meta"]["as_of"]
    assert early["arithmetic"]["version"] <= late["arithmetic"]["version"]


def test_unknown_target_is_404(client: TestClient) -> None:
    assert client.get(f"{BASE}/NOPE/graph").status_code == 404


# ------------------------------------------------------------------ rejected claims

REFUSED_SPAN = "a sentence that was refused"


@pytest.fixture(scope="module")
def rejected_client(
    runs_root: Path, tmp_path_factory: pytest.TempPathFactory
) -> Iterator[TestClient]:
    """A copy of the full run with a failing source_check review (of an unrelated subject, so
    no cell changes) naming a cited claim, and a refused write_claim about the same actor."""
    run = tmp_path_factory.mktemp("rej") / "api_test"
    run.mkdir()
    shutil.copy(runs_root / "api_test" / "store.sqlite", run / "store.sqlite")
    shutil.copy(runs_root / "api_test" / "run_manifest.json", run / "run_manifest.json")
    with RunStore.open(run / "store.sqlite", scenario_id=SCENARIO_ID) as s:
        at = max(d.clock_time for d in s.logs.replay_days())  # the run's clock
        gate = GateResult(
            gate="source_check",
            kind="code",
            status="fail",
            reasons=["claim clm_stance_researcher-1_001: its quoted span is not in doc_0004"],
        )
        s.objects.put(
            Verification(
                id="ver_est_injected",
                created_at=at,
                subject_id="est_injected",
                subject_version=1,
                subject_kind="estimate",
                target_id="tgt_SYN_ENRG",
                as_of=at,
                change="first",
                gates=[gate],
                outcome="revise",
            )
        )
        s.logs.log_tool_call(
            ToolCallRecord(
                run_id="api_test",
                role="stance_researcher",
                agent_id="stance_researcher#1",
                tool="write_claim",
                args={
                    "source_id": "doc_0099",
                    "quoted_span": REFUSED_SPAN,
                    "text": "A refused claim.",
                    "about": ["act_ACT_SENATE_R"],
                },
                result_summary="",
                ok=False,
                error="rejected: source 'doc_0099' is not visible; claim not stored",
                latency_ms=1.0,
                as_of=at,
                created_at=at,
            )
        )
    app = create_app(run.parent, open_data)
    with TestClient(app, base_url=LOCAL) as c:
        yield c
    app.state.registry.close()


def test_rejected_and_refused_claims_are_drawn_red_and_dashed(
    rejected_client: TestClient, client: TestClient
) -> None:
    body = graph(rejected_client)
    claims = {n["id"]: n for n in by_kind(body, "claim")}
    bad = claims["claim:clm_stance_researcher-1_001"]
    assert bad["rejected"] is True and bad["status"] == "rejected"
    assert "not in doc_0004" in bad["details"]["rejected_because"][0]
    assert all(e["rejected"] for e in body["edges"] if bad["id"] in (e["source"], e["target"]))
    [refused] = [n for n in claims.values() if n["details"].get("refused")]
    assert refused["rejected"] is True and refused["details"]["quoted_span"] == REFUSED_SPAN
    assert "not visible" in refused["details"]["reason"]
    src = next(n for n in by_kind(body, "source") if n["ref"] == "doc_0099")
    assert src["status"] == "not visible at as_of"
    good = claims["claim:clm_stance_researcher-2_001"]
    assert good["rejected"] is False
    # the injected review names no estimate of this target, so the cells are unchanged
    assert body["arithmetic"] == graph(client)["arithmetic"]
