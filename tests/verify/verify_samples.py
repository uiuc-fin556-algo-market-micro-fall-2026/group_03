"""Helpers for the verifier tests (imported by bare name): a store on the mini fixture."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from harness.core.models import (
    Claim,
    ImpactEstimate,
    ImpactTarget,
    MarketEvidence,
    Outcome,
    PriceRef,
)
from harness.data.filestore import FileStoreAdapter
from harness.store import RunStore
from harness.tools.knowledge import normalise

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "mini_dataset"
SCENARIO_ID = "scn_test"
RUN_ID = "run_test"
AS_OF = datetime(2026, 11, 3, 12, 0, tzinfo=UTC)  # inside the mini dataset
T0 = AS_OF - timedelta(hours=6)
DATA = FileStoreAdapter(FIXTURE)
OUTCOME, TARGET = "out_SENATE_D_yes", "tgt_SYN_ENRG"


def docs(n: int = 3) -> list[Any]:
    found = [d for d in DATA.text.search("", as_of=T0) if len(normalise(d.text)) > 80]
    assert len(found) >= n, "the mini fixture needs visible documents"
    return found[:n]


def claim(
    i: int, doc: Any, *, by: str = "stance_researcher#1", conf: float = 0.7, **kw: Any
) -> Claim:
    base: dict[str, Any] = dict(
        id=f"clm_{by.replace('#', '-')}_{i:03d}",
        created_at=T0,
        text=f"claim {i}",
        source_id=doc.doc_id,
        source_url=doc.source_url,
        quoted_span=normalise(doc.text)[:60],
        retrieved_at=T0,
        published_at=doc.published_at,
        confidence=conf,
        created_by=by,
    )
    return Claim(**(base | kw))


def world(store: RunStore) -> list[Claim]:
    """An outcome, a target and three claims on three different documents."""
    store.objects.put(
        Outcome(id=OUTCOME, created_at=T0, label="yes", components={"SENATE_D": True})
    )
    store.objects.put(
        Outcome(id="out_SENATE_D_no", created_at=T0, label="no", components={"SENATE_D": False})
    )
    store.objects.put(
        ImpactTarget(
            id=TARGET, created_at=T0, target_id="SYN_ENRG", kind="asset", ticker="SYN_ENRG"
        )
    )
    out = [claim(i + 1, d) for i, d in enumerate(docs(3))]
    for c in out:
        store.objects.put(c)
    return out


def estimate(store: RunStore | None = None, *, version: int = 1, **kw: Any) -> ImpactEstimate:
    base: dict[str, Any] = dict(
        id=f"est_impact_analyst-1_{OUTCOME}_{TARGET}",
        version=version,
        created_at=T0 + timedelta(hours=version),
        outcome_id=OUTCOME,
        target_id=TARGET,
        status="estimated",
        mean=-0.03,
        sd=0.03,
        horizon=timedelta(days=1),
        claim_ids=["clm_stance_researcher-1_001", "clm_stance_researcher-1_002"],
        method="mechanism",
        rationale="clm_stance_researcher-1_001 and clm_stance_researcher-1_002 point the same way",
        created_by="impact_analyst#1",
    )
    data = base | kw
    if data["status"] != "estimated":
        data["mean"] = data["sd"] = None
    est = ImpactEstimate.model_validate(data)
    if store is not None:
        store.objects.put(est)
    return est


def evidence(
    *, version: int = 1, passed: bool = True, placebo_p: float = 0.01, **kw: Any
) -> MarketEvidence:
    base: dict[str, Any] = dict(
        id=f"mev_{TARGET}_SENATE_D",
        version=version,
        created_at=T0,
        target_id=TARGET,
        contract_id="SENATE_D",
        venue="VENUE_A",
        as_of=T0,
        lookback_start=T0 - timedelta(days=60),
        status="passed" if passed else "no_detectable_market_evidence",
        move_past_threshold=True,
        residual_significant=True,
        placebo_clear=passed,
        move_pts=8.0,
        beta=-0.08,
        se=0.01,
        placebo_p=placebo_p,
    )
    return MarketEvidence(**(base | kw))


def price_ref() -> PriceRef:
    return PriceRef(ticker="SYN_ENRG", start=T0 - timedelta(days=2), end=T0)
