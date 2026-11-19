"""Full-tier scorer on scripted replays of the committed mini fixture (FakeLLM, no network).

The scorer reads the fixture's truth (rule 3 allows the scorer and tests). These tests check
the plumbing: the right time, inputs and counts, not the scores of a scripted run.
"""

from __future__ import annotations

import json
import shutil
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "runtime"))

from test_replay import config, replay  # noqa: E402
from test_replay_verify import verified, with_judges  # noqa: E402

from harness.core.models import Claim, ImpactEstimate, Verification  # noqa: E402
from harness.eval.full_tier import ScoreError, score_and_write  # noqa: E402
from harness.eval.truth_access import TruthMismatch, load_truth  # noqa: E402
from harness.store import RunStore  # noqa: E402
from harness.verify.accepted import accepted_estimates  # noqa: E402

FIXTURE = ROOT / "tests" / "fixtures" / "mini_dataset"
SCENARIO_ID = "scn_mini_synthetic"


@pytest.fixture(scope="module")
def run(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("full") / "run"
    replay(out, cfg=verified(), llm=with_judges())
    return out


@pytest.fixture(scope="module")
def score(run: Path) -> dict[str, Any]:
    mp = pytest.MonkeyPatch()
    mp.chdir(ROOT)
    try:
        return score_and_write(run)
    finally:
        mp.undo()


def test_writes_score_files_at_the_scoring_time(run: Path, score: dict[str, Any]) -> None:
    on_disk = json.loads((run / "score.json").read_text())
    assert on_disk == score
    assert score["tier"] == "full" and score["seed"] == 7
    assert score["score_time"] == "2026-11-04T05:00:00+00:00"  # result published 06:00
    assert score["notes"] == []
    assert set(score["checks"]) == {
        "recovery",
        "null_control",
        "coverage_gap",
        "coverage_combined",
        "confounding",
    }
    assert not score["checks"]["coverage_combined"]["judged"]  # 4 intervals: too few
    md = (run / "score.md").read_text()
    for heading in ("## The four checks", "## Misleading documents", "## LLM cost"):
        assert heading in md
    assert len(score["forecasts"]) == 4


def test_llm_costs_add_up(run: Path, score: dict[str, Any]) -> None:
    with RunStore.open(run / "store.sqlite", scenario_id=SCENARIO_ID) as s:
        calls = s.logs.llm_calls(run_id="replay_test")
    llm = score["llm"]
    assert llm["total"]["calls"] == len(calls)
    assert llm["opening_pass"]["calls"] == sum(1 for c in calls if c.event_id is None)
    by_kind = sum(v["calls"] for v in llm["by_event_kind"].values())
    assert llm["opening_pass"]["calls"] + by_kind == len(calls)
    assert sum(v["calls"] for v in llm["by_role"].values()) == len(calls)
    assert llm["double_estimate_cost_A"]["runs"] == 0  # sample rate 0 in this replay


def test_verification_counts(run: Path, score: dict[str, Any]) -> None:
    with RunStore.open(run / "store.sqlite", scenario_id=SCENARIO_ID) as s:
        rows = [
            r
            for v in s.objects.query(Verification)
            for r in s.objects.history(v.id)
            if isinstance(r, Verification)
        ]
    ver = score["verification"]
    assert sum(ver["reviews_by_outcome"].values()) == len(rows)
    assert ver["reviews_by_outcome"].get("accepted", 0) > 0
    assert ver["subjects_awaiting_review"] == 0


def test_misleading_citations_match_the_truth(run: Path, score: dict[str, Any]) -> None:
    truth = load_truth(FIXTURE)
    bad = set(truth.misleading_doc_ids)
    with RunStore.open(run / "store.sqlite", scenario_id=SCENARIO_ID) as s:
        view = s.objects.as_of(datetime(2026, 11, 4, 5, tzinfo=UTC))
        claims = {c.id: c for c in view.query(Claim)}
        used = accepted_estimates(view, view.query(ImpactEstimate)).estimates
        expected = {
            claims[c].source_id for e in used for c in e.claim_ids if claims[c].source_id in bad
        }
        any_claim = {c.source_id for c in claims.values() if c.source_id in bad}
    mis = score["misleading"]
    assert mis["misleading_docs_in_dataset"] == len(bad)
    assert mis["cited_by_accepted_estimates"] == len(expected)
    assert mis["cited_by_any_claim"] == len(any_claim)


def test_a_tight_budget_counts_estimates_awaiting_review(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out = tmp_path / "tight"
    replay(out, cfg=verified(config(max_llm_calls_per_run=27)), llm=with_judges())
    monkeypatch.chdir(ROOT)
    score = score_and_write(out)
    assert score["verification"]["subjects_awaiting_review"] > 0
    assert score["verification"]["forecast_held_estimates"].get("awaiting_review", 0) > 0


def test_a_run_that_ends_early_is_scored_at_its_end(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out = tmp_path / "short"
    replay(out, end=datetime(2026, 11, 3, 12, tzinfo=UTC), edits=False)
    monkeypatch.chdir(ROOT)
    score = score_and_write(out)
    assert score["score_time"] == "2026-11-03T12:00:00+00:00"
    assert "before the scoring time" in score["notes"][0]


def test_refuses_another_dataset_and_a_non_replay_dir(
    run: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(ROOT)
    other = tmp_path / "ds"
    shutil.copytree(FIXTURE, other)
    m = json.loads((other / "manifest.json").read_text())
    (other / "manifest.json").write_text(json.dumps(m | {"coverage_end": "2026-11-04T22:00:00Z"}))
    with pytest.raises(TruthMismatch):
        score_and_write(run, dataset=other)
    with pytest.raises(ScoreError, match="run_manifest"):
        score_and_write(tmp_path)


def test_the_null_control_line_says_what_the_false_passes_are() -> None:
    """5f: a pending null target is a false pass, but it has no number; the report says which."""
    from harness.eval.full_tier import _by_status

    nul = {
        "false_pass_targets": [
            {"status": "pending"},
            {"status": "estimated"},
            {"status": "pending"},
        ]
    }
    assert _by_status(nul) == "2 pending, 1 with a number"
    assert _by_status({"false_pass_targets": []}) == "none"
