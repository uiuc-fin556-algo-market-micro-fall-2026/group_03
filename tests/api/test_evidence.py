"""Claims, sources and estimate lineage (phase-5.md §5a): /scenarios/{id}/claims, /claims/{id},
/sources/{id}, /estimates/{id}/lineage. The two rejection paths are also checked on a small store
written by hand (the fixture replay has no refused or gate-rejected claim).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from api_run import SCENARIO_ID, START
from fastapi.testclient import TestClient

from harness.api import evidence
from harness.api.runs import ReadAt, RunRegistry
from harness.core.models import (
    Claim,
    GateResult,
    Scenario,
    Verification,
)
from harness.store import RunRecord, RunStore, ToolCallRecord

BASE = f"/scenarios/{SCENARIO_ID}"
EST4 = "est_impact_analyst-4_out_SENATE_D_no_tgt_SYN_ENRG"


def ids(body: dict) -> set[str]:  # type: ignore[type-arg]
    return {c["claim"]["id"] for c in body["claims"]}


def test_claims_carry_source_quote_and_retrieval_time(client: TestClient) -> None:
    body = client.get(f"{BASE}/claims").json()
    assert len(body["claims"]) == 5 and body["refused"] == []
    for c in body["claims"]:
        claim, src = c["claim"], c["source"]
        assert c["status"] == "accepted" and "rejected_because" not in c
        assert claim["source_url"].startswith("synthetic://") and claim["quoted_span"]
        assert claim["retrieved_at"] and claim["published_at"]
        assert src["source_type"] and src["title"] and src["published_at"]
        assert src["span"]["exact"] is True
    assert {a["id"] for a in body["actors"]} == {"act_ACT_SENATE_R", "act_ACT_SENATE_D"}


def test_claims_filter_by_actor_target_and_source_type(client: TestClient) -> None:
    get = lambda **p: client.get(f"{BASE}/claims", params=p).json()  # noqa: E731
    r = get(actor="ACT_SENATE_R")
    assert ids(r) and all(i.startswith("clm_stance_researcher-1_") for i in ids(r))
    assert ids(get(actor="act_ACT_SENATE_D")) == ids(get(actor="ACT_SENATE_D"))
    assert ids(get(target="SYN_ENRG")) == {
        "clm_stance_researcher-1_001",
        "clm_stance_researcher-2_001",
    }
    assert ids(get(target="SYN_NUL1")) == set()
    types = {c["source"]["source_type"] for c in get()["claims"]}
    assert sum(len(ids(get(source_type=t))) for t in types) == 5
    assert ids(get(source_type="no-such-type")) == set()
    assert client.get(f"{BASE}/claims", params={"actor": "nobody"}).status_code == 404


def test_claims_written_later_are_not_shown(client: TestClient) -> None:
    early = client.get(f"{BASE}/claims", params={"as_of": START.isoformat()}).json()
    late = client.get(f"{BASE}/claims").json()
    assert ids(early) < ids(late)
    for c in early["claims"]:
        assert c["claim"]["created_at"] <= early["meta"]["as_of"]


def test_claim_detail_and_its_span_in_the_source(client: TestClient) -> None:
    cid = "clm_stance_researcher-1_001"
    body = client.get(f"/claims/{cid}").json()
    assert body["meta"]["run_id"] == "api_test" and body["versions"] == [1]
    claim = body["claim"]
    assert claim["cited_by"] == [EST4]
    src = client.get(f"/sources/{claim['claim']['source_id']}").json()
    span = claim["source"]["span"]
    assert src["text"][span["start"] : span["end"]] == claim["claim"]["quoted_span"]
    assert cid in {s["claim_id"] for s in src["claims"]}
    assert client.get("/claims/clm_nope").status_code == 404


def test_a_source_is_not_shown_before_it_is_published(client: TestClient) -> None:
    published = client.get("/sources/doc_0005").json()["published_at"]
    before = datetime.fromisoformat(published.replace("Z", "+00:00")) - timedelta(minutes=1)
    r = client.get("/sources/doc_0005", params={"as_of": before.isoformat()})
    assert r.status_code == 404
    assert client.get("/sources/doc_nope").status_code == 404


def test_lineage_of_an_estimate(client: TestClient) -> None:
    body = client.get(f"/estimates/{EST4}/lineage").json()
    est = body["estimate"]
    assert est["id"] == EST4 and est["status"] == "estimated" and body["versions"] == [1, 2, 3]
    assert [c["claim"]["id"] for c in body["claims"]] == est["claim_ids"]
    assert body["market_evidence"] == []  # this run attributed HOUSE_D moves only
    reviews = body["verifications"]
    assert [v["subject_version"] for v in reviews] == [1, 2, 3]
    assert reviews[-1]["outcome"] == "escalated"
    assert {g["gate"] for g in reviews[-1]["gates"]} >= {"source_check", "overconfidence"}
    d = body["directives"]
    assert d and d[0]["kind"] == "spawn" and d[0]["reason"] == "initial research pass"
    assert all(t["tool"] in {"propose_estimate", "declare_no_effect"} for t in body["tool_calls"])
    assert body["llm_calls"] and all("tokens_in" in c for c in body["llm_calls"])
    assert all(set(c) <= {*LLM_KEYS} for c in body["llm_calls"])


def test_lineage_shows_the_market_evidence_of_the_outcomes_driver(client: TestClient) -> None:
    """A HOUSE_D estimate: the attributor's evidence for (target, HOUSE_D), whatever its status."""
    est = "est_impact_analyst-1_out_HOUSE_D_yes_tgt_SYN_ENRG"
    body = client.get(f"/estimates/{est}/lineage").json()
    assert body["estimate"]["status"] == "no_detectable_effect"
    assert "mean" not in body["estimate"]  # null is a result
    [m] = body["market_evidence"]
    assert m["contract_id"] == "HOUSE_D" and m["target_id"] == "tgt_SYN_ENRG"
    assert m["status"] == "insufficient_data" and m["note"]
    assert {"move_pts", "n_windows", "placebo_n", "lookback_start", "beta_units"} <= set(m)


LLM_KEYS = (
    "created_at",
    "role",
    "agent_id",
    "backend",
    "model",
    "ok",
    "error",
    "latency_ms",
    "tokens_in",
    "tokens_out",
    "event_id",  # phase 5g: None for the opening pass
)


def test_lineage_as_of_shows_only_earlier_reviews(client: TestClient) -> None:
    late = client.get(f"/estimates/{EST4}/lineage").json()
    first = late["verifications"][0]["as_of"]
    early = client.get(f"/estimates/{EST4}/lineage", params={"as_of": first}).json()
    assert len(early["verifications"]) < len(late["verifications"])
    assert early["estimate"]["version"] < late["estimate"]["version"]
    assert client.get("/estimates/est_nope/lineage").status_code == 404


# ------------------------------------------------------------------ rejection, hand-built store

T = datetime(2026, 11, 3, 12, tzinfo=UTC)


def _claim(cid: str) -> Claim:
    return Claim(
        id=cid,
        created_at=T,
        text="a statement",
        source_id="doc_x",
        source_url="synthetic://news/doc_x",
        quoted_span="the words",
        retrieved_at=T,
        published_at=T,
        confidence=0.5,
        about=["act_A"],
    )


def test_rejected_claims_stay_visible_with_their_reasons(tmp_path: Path) -> None:
    root = tmp_path / "runs"
    with RunStore.open(root / "r1" / "store.sqlite", scenario_id="scn_t") as s:
        s.logs.record_run(
            RunRecord(
                run_id="r1",
                scenario_id="scn_t",
                dataset_manifest={},
                config_hash="0" * 64,
                created_at=T,
            )
        )
        s.objects.put(Scenario(id="scn_t", created_at=T, question="q?", driver_market_ids=["m"]))
        s.objects.put(_claim("clm_ok"))
        s.objects.put(_claim("clm_bad"))
        gate = GateResult(
            gate="source_check",
            kind="code",
            status="fail",
            reasons=["claim clm_bad: its quoted span is not in doc_x"],
        )
        s.objects.put(
            Verification(
                id="ver_est_1",
                created_at=T,
                subject_id="est_1",
                subject_version=1,
                subject_kind="estimate",
                target_id="tgt_X",
                as_of=T,
                change="first",
                gates=[gate],
                outcome="revise",
            )
        )
        s.logs.log_tool_call(
            ToolCallRecord(
                run_id="r1",
                role="stance_researcher",
                agent_id="stance_researcher#1",
                tool="write_claim",
                args={"source_id": "doc_y", "quoted_span": "later words", "about": ["act_A"]},
                result_summary="",
                ok=False,
                error="rejected: source 'doc_y' is not visible",
                latency_ms=1.0,
                as_of=T,
                created_at=T + timedelta(hours=1),
            )
        )
    reg = RunRegistry(root)
    info = reg.run("r1")
    at = ReadAt(info, reg.store(info), T + timedelta(hours=2), T + timedelta(hours=2))
    body = evidence.claims(at, None)
    status = {c.claim.id: (c.status, c.rejected_because) for c in body.claims}
    assert status["clm_ok"] == ("accepted", None)
    assert status["clm_bad"][0] == "rejected" and "not in doc_x" in status["clm_bad"][1][0]
    [refused] = body.refused
    assert refused.status == "rejected" and refused.source_id == "doc_y"
    assert "not visible" in refused.reason
    before = ReadAt(info, reg.store(info), T, T)
    assert evidence.claims(before, None).refused == []  # refused after T: not shown at T
    reg.close()


def test_spans_are_found_exactly_or_ignoring_case_and_whitespace() -> None:
    text = "Intro.  They WILL open\nmore land, said one."
    exact = evidence.find_span(text, "more land")
    assert exact is not None and exact.exact and text[exact.start : exact.end] == "more land"
    loose = evidence.find_span(text, "they will open more land")
    assert loose is not None and not loose.exact
    assert text[loose.start : loose.end] == "They WILL open\nmore land"
    assert evidence.find_span(text, "not there") is None


def test_a_claim_lists_the_cells_that_cite_it(client: TestClient, store: RunStore) -> None:
    """Phase 5e: the drivers and targets a claim is about, from the estimates citing it."""
    from harness.core.models import ImpactEstimate

    body = client.get(f"/scenarios/{SCENARIO_ID}/claims").json()
    view = store.objects.as_of(datetime.fromisoformat(body["meta"]["as_of"].replace("Z", "+00:00")))
    for c in body["claims"]:
        cid = c["claim"]["id"]
        want = {
            (e.outcome_id, e.target_id) for e in view.query(ImpactEstimate) if cid in e.claim_ids
        }
        got = {(x["outcome_id"], x["target_id"]) for x in c.get("cells", [])}
        assert got == want
        for x in c.get("cells", []):
            assert x["outcome_id"] == f"out_{x['contract_id']}_{x['outcome']}"
    assert any(c.get("cells") for c in body["claims"])
