"""Report check (code): numbers need footnotes, footnotes need real claims (phase-2.md §2d)."""

from __future__ import annotations

from typing import Any

import pytest
from agents_samples import seed_report_store
from tools_samples import AS_OF, RUN_ID, SCENARIO_ID

from harness.agents.report import build_report_data, render_markdown
from harness.agents.report_check import check_report, numbers_in
from harness.store import RunStore


@pytest.fixture
def md(run_store: RunStore) -> str:
    seeded: dict[str, Any] = seed_report_store(run_store)
    data = build_report_data(
        run_store.objects.as_of(AS_OF),
        run_id=RUN_ID,
        scenario_id=SCENARIO_ID,
        as_of=AS_OF,
        probabilities=seeded["probabilities"],
        cells=seeded["aggregate"].cells,
    )
    return render_markdown(data)


def problems(md: str, store: RunStore) -> list[str]:
    return check_report(md, store.objects).problems


def test_clean_report_passes(md: str, run_store: RunStore) -> None:
    assert problems(md, run_store) == []


def test_number_without_footnote_in_forecast_table_fails(md: str, run_store: RunStore) -> None:
    broken = md.replace(" [^f1]", "", 1)
    found = problems(broken, run_store)
    assert any("Forecast" in p and "no footnote" in p for p in found), found


def test_number_without_footnote_in_matrix_fails(md: str, run_store: RunStore) -> None:
    line = next(ln for ln in md.splitlines() if ln.startswith("| out_A_yes"))
    fixed = line.replace("[^c1]", "")
    found = problems(md.replace(line, fixed), run_store)
    assert any("Conditional matrix" in p for p in found), found


def test_number_without_footnote_in_probability_table_fails(md: str, run_store: RunStore) -> None:
    found = problems(md.replace("0.600 [^p1]", "0.600"), run_store)
    assert any("Driver probabilities" in p for p in found), found


def test_reference_without_definition_fails(md: str, run_store: RunStore) -> None:
    found = problems(md.replace("[^p1]: ", "[^zz]: "), run_store)
    assert any("[^p1]" in p and "no definition" in p for p in found), found


def test_footnote_naming_an_unknown_claim_fails(md: str, run_store: RunStore) -> None:
    found = problems(md.replace("clm_r-1_001", "clm_ghost_001"), run_store)
    assert any("clm_ghost_001" in p and "not in the store" in p for p in found), found


def test_footnote_naming_an_unknown_estimate_fails(md: str, run_store: RunStore) -> None:
    found = problems(md.replace("est_a-1_out_A_yes_tgt_SYN_ENRG", "est_ghost"), run_store)
    assert any("est_ghost" in p for p in found), found


def test_prose_decimal_or_percent_needs_a_footnote(md: str, run_store: RunStore) -> None:
    def with_summary(text: str) -> str:
        return md.replace("_The reporter wrote no summary._", text)

    assert problems(with_summary("The target falls by 0.04 [^f1]."), run_store) == []
    assert problems(with_summary("The target falls 4% if it happens [^c1]."), run_store) == []
    bad = problems(with_summary("The target falls by 0.04. That is all."), run_store)
    assert any("Summary" in p and "0.04" in p for p in bad), bad
    bad_pct = problems(with_summary("About 4% lower."), run_store)
    assert any("4%" in p for p in bad_pct), bad_pct
    # dates and counts are exempt
    assert problems(with_summary("On 2026-11-03, 3 targets were checked."), run_store) == []


def test_prose_reference_must_resolve(md: str, run_store: RunStore) -> None:
    found = problems(md.replace("_The reporter wrote no summary._", "See [^nope]."), run_store)
    assert any("[^nope]" in p for p in found), found


def test_numbers_in_skips_names_refs_and_dates() -> None:
    assert numbers_in("SYN_NUL1 [^c12] 2026-11-03") == []
    assert numbers_in("-0.040 ± 0.020") == ["-0.040", "0.020"]
    assert numbers_in("4% and 12.5%") == ["4%", "12.5%"]
