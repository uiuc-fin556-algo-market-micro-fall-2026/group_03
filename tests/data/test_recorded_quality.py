"""The data quality report on the raw-sample dataset (phase 7b)."""

from __future__ import annotations

import pytest
from recorded_sample import build_sample

from harness.data.recorded.quality import quality_report


@pytest.fixture(scope="module")
def report(tmp_path_factory: pytest.TempPathFactory) -> str:
    return quality_report(build_sample(tmp_path_factory.mktemp("q")))


def test_report_has_every_section(report: str) -> None:
    for heading in (
        "# Data quality report — `raw_sample_v1`",
        "## Known gaps",
        "## Manifest notes",
        "## Markets",
        "### Per contract",
        "### Longest gaps between priced quotes (drivers)",
        "### Outliers: moves of 10+ points",
        "### Consistency between contracts",
        "### Joint contract vs product of marginals",
        "## Prices (daily bars)",
        "## Factors (daily returns)",
        "## Documents",
        "### Documents per actor per week",
        "## Inputs",
    ):
        assert heading in report, heading


def test_report_states_gaps_and_fixes(report: str) -> None:
    assert "- Only three days of sample trades." in report
    assert "One venue only, so there is no cross-venue gap to measure." in report
    assert "block trades: 2," in report and "trades on unmapped tickers ignored: 1" in report
    assert "buckets with only block trades (no `last`): 1" in report
    assert (
        "Dropped before computing returns: ^VIX 2026-11-01: a closed day that has a row" in report
    )
    assert "Moved later by a time shift: 1 (doc_s3)" in report
    assert "with no actor at all: 2" in report
    assert "Missing daily bars (ticker-days absent while other tickers have a bar): 0" in report


def test_report_counts_documents_per_actor_per_week(report: str) -> None:
    # 2026-11-02..05 is ISO week 2026-W45.
    assert "| actor | total | 2026-W45 |" in report
    assert "| Pat Doe | 2 | 2 |" in report
    assert "| (no actor) | 2 | 2 |" in report
    assert "Actors with no documents: none." in report


def test_report_flags_the_factor_stamped_off_the_bars(report: str) -> None:
    line = next(x for x in report.splitlines() if x.startswith("| VOL |"))
    assert line.split("|")[5].strip() == "3"  # all three VOL days sit at 16:15, not at a bar
    mkt = next(x for x in report.splitlines() if x.startswith("| MKT |"))
    assert mkt.split("|")[5].strip() == "0"


def test_sum_check_for_the_two_sided_event(report: str) -> None:
    line = next(x for x in report.splitlines() if x.startswith("| sum of FAKEC-2026 contracts"))
    assert line.count("|") == 6
