"""Report data and rendering: code renders every number, with a footnote (phase-2.md §2d)."""

from __future__ import annotations

import json
import re
from typing import Any

import pytest
from agents_samples import seed_report_store
from tools_samples import AS_OF, RUN_ID, SCENARIO_ID

from harness.agents.report import (
    MATRIX_HEADING,
    build_report_data,
    render_markdown,
)
from harness.agents.report_check import check_report
from harness.store import RunStore


@pytest.fixture
def seeded(run_store: RunStore) -> dict[str, Any]:
    return seed_report_store(run_store)


def data_for(store: RunStore, seeded: dict[str, Any], **kw: Any):  # type: ignore[no-untyped-def]
    return build_report_data(
        store.objects.as_of(AS_OF),
        run_id=RUN_ID,
        scenario_id=SCENARIO_ID,
        as_of=AS_OF,
        probabilities=seeded["probabilities"],
        cells=seeded["aggregate"].cells,
        **kw,
    )


def test_report_has_the_spec_sections_in_order(run_store: RunStore, seeded: dict[str, Any]) -> None:
    md = render_markdown(data_for(run_store, seeded))
    headings = re.findall(r"^## (.+)$", md, flags=re.M)
    assert headings == [
        "Question",
        "Summary",
        "Driver probabilities used",
        "Forecast",
        "Conditional matrix",
        "Reading the evidence",
        "Notes",
        "Evidence",
        "Footnotes",
    ]
    assert "If X happens, what happens to Y?" in md and AS_OF.isoformat() in md


def test_rendered_report_passes_the_check(run_store: RunStore, seeded: dict[str, Any]) -> None:
    md = render_markdown(data_for(run_store, seeded))
    result = check_report(md, run_store.objects)
    assert result.ok, result.problems


def test_every_number_in_the_tables_has_a_footnote_with_sources(
    run_store: RunStore, seeded: dict[str, Any]
) -> None:
    data = data_for(run_store, seeded)
    md = render_markdown(data)
    assert "0.600 [^p1]" in md and "0.300 [^p2]" in md
    est_row = next(r for r in data.forecasts if r.target_id == "tgt_SYN_ENRG")
    assert est_row.footnote == "f1" and f"[^{est_row.footnote}]" in md
    cell = next(c for c in data.matrix if c.status == "estimated")
    fn = next(f for f in data.footnotes if f.id == cell.footnote)
    assert fn.claim_ids == ["clm_r-1_001"]
    assert fn.sources[0].source_url == "synthetic://news/doc_0005"
    assert fn.sources[0].quoted_span == "they will tighten drilling permits on federal land"
    assert f"[^{fn.id}]: " in md and "synthetic://news/doc_0005" in md
    prob = next(f for f in data.footnotes if f.id == "p1")
    assert prob.kind == "probability" and "VENUE_A" in prob.text and "bid 0.580" in prob.text


def test_null_is_text_never_zero_in_both_files(run_store: RunStore, seeded: dict[str, Any]) -> None:
    data = data_for(run_store, seeded)
    md = render_markdown(data)
    nul = next(r for r in data.forecasts if r.target_id == "tgt_SYN_NUL1")
    assert nul.status == "no_detectable_effect" and nul.mean is None
    row = next(ln for ln in md.splitlines() if ln.startswith("| tgt_SYN_NUL1"))
    assert "no detectable effect" in row and not re.search(r"\b0\.0+\b", row)
    matrix = md.split(f"## {MATRIX_HEADING}")[1].split("## ")[0]
    assert matrix.count("no detectable effect") == 7  # 8 cells, one estimated
    js = json.loads(data.model_dump_json())
    j_nul = next(r for r in js["forecasts"] if r["target_id"] == "tgt_SYN_NUL1")
    assert j_nul["status"] == "no_detectable_effect" and j_nul["mean"] is None
    for c in js["matrix"]:
        if c["status"] != "estimated":
            assert c["mean"] is None and c["sd"] is None


def test_prose_is_placed_and_defaults_when_missing(
    run_store: RunStore, seeded: dict[str, Any]
) -> None:
    data = data_for(run_store, seeded)
    md = render_markdown(data)
    assert "_The reporter wrote no summary._" in md
    data2 = data.model_copy(
        update={"prose": {"summary": "One target moves [^f1].", "reading": "Weak."}}
    )
    md2 = render_markdown(data2)
    summary = md2.split("## Summary")[1].split("## ")[0]
    assert "One target moves [^f1]." in summary
    assert "Weak." in md2.split("## Reading the evidence")[1].split("## ")[0]


def test_notes_and_discovery(run_store: RunStore, seeded: dict[str, Any]) -> None:
    from harness.agents.report import DiscoverySummary

    disc = DiscoverySummary(
        proposed=4, kept=2, dropped=[("SYN_GONE", "no price data at as_of")], with_effect=1
    )
    data = data_for(
        run_store, seeded, notes=["budget exhausted: max_llm_calls_per_run"], discovery=disc
    )
    md = render_markdown(data)
    assert "## Target discovery" in md
    assert "4 targets were proposed" in md and "2 were kept" in md and "1 showed" in md
    assert "SYN_GONE" in md and "accepted automatically" in md
    assert "budget exhausted" in md.split("## Notes")[1]


def test_evidence_lists_every_claim(run_store: RunStore, seeded: dict[str, Any]) -> None:
    data = data_for(run_store, seeded)
    assert [e.claim_id for e in data.evidence] == ["clm_r-1_001"]
    md = render_markdown(data)
    assert "clm_r-1_001" in md.split("## Evidence")[1]


def test_report_json_round_trips(run_store: RunStore, seeded: dict[str, Any]) -> None:
    from harness.agents.report import ReportData

    data = data_for(run_store, seeded)
    assert ReportData.model_validate_json(data.model_dump_json()) == data
