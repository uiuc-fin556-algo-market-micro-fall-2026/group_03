"""Replay runner (phase-3.md §3e and its "Tests" list), on the committed mini fixture.

Roles answer from the phase-2 FakeLLM script (tests/fixtures/scripts/mini_synthetic.yaml), keyed
by agent id and step, so it is stateless and survives a resume. The replay never reads truth/.
"""

from __future__ import annotations

import sys
from collections import Counter
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "agents"))
sys.path.insert(0, str(ROOT / "tests" / "tools"))

from scripted import ScriptedLLM  # noqa: E402

from harness.core.models import Budget  # noqa: E402
from harness.core.scenario_config import ScenarioConfig, load_scenario  # noqa: E402
from harness.data.filestore import FileStoreAdapter  # noqa: E402
from harness.llm.client import (  # noqa: E402
    FakeLLM,
    LLMRequest,
    LLMResponse,
    ToolCall,
    Usage,
)
from harness.runtime.replay import (  # noqa: E402
    ReplayBudgetReached,
    ReplayError,
    ReplayInterrupted,
    ReplayResult,
    ReplayRunner,
    ReplaySettings,
)
from harness.store import RunStore  # noqa: E402

START = datetime(2026, 11, 2, tzinfo=UTC)
END = datetime(2026, 11, 4, 21, tzinfo=UTC)
RUN = "replay_test"
EDITS = """\
- at: "2026-11-03T06:30:00Z"
  edit: {description: also look at the governor race, changes: {}}
"""


def config(**budget: int) -> ScenarioConfig:
    cfg = load_scenario(ROOT / "tests/fixtures/scenarios/mini_synthetic.yaml", created_at=START)
    b = cfg.scenario.budget.model_copy(update=budget) if budget else cfg.scenario.budget
    Budget.model_validate(b.model_dump())  # still a valid budget
    return replace(cfg, scenario=cfg.scenario.model_copy(update={"budget": b}))


def scripted(orchestrator: Callable[[LLMRequest], LLMResponse] | None = None) -> FakeLLM:
    roles = ScriptedLLM("mini_synthetic.yaml")

    def answer(req: LLMRequest) -> LLMResponse:
        if req.metadata.get("role") == "orchestrator":
            assert orchestrator is not None, "the rule replay must not call the orchestrator LLM"
            return orchestrator(req)
        return roles(req)

    return FakeLLM(answer)


def noop_orchestrator(req: LLMRequest) -> LLMResponse:
    return LLMResponse(
        tool_calls=[
            ToolCall(
                id="o",
                name="submit_directives",
                arguments={"directives": [{"kind": "noop", "reason": "watching"}]},
            )
        ],
        model="fake",
        usage=Usage(input_tokens=30, output_tokens=5),
    )


def replay(
    run_dir: Path,
    *,
    cfg: ScenarioConfig | None = None,
    orchestrator: str = "rule",
    llm: FakeLLM | None = None,
    stop_after: datetime | None = None,
    resume: bool = False,
    edits: bool = True,
    end: datetime = END,
    stop_on_budget: bool = False,
) -> ReplayResult:
    cfg = cfg or config()
    edits_path = None
    if edits:
        edits_path = run_dir.parent / f"{run_dir.name}_edits.yaml"
        edits_path.write_text(EDITS, encoding="utf-8")
    runner = ReplayRunner(
        cfg,
        data=FileStoreAdapter(ROOT / cfg.dataset),
        llm=llm or scripted(noop_orchestrator if orchestrator == "llm" else None),
        run_dir=run_dir,
        run_id=RUN,
        settings=ReplaySettings(
            start=START,
            end=end,
            orchestrator=orchestrator,
            edits=edits_path,  # type: ignore[arg-type]
            stop_on_budget=stop_on_budget,
        ),
        git_commit="0" * 40,
        stop_after=stop_after,
    )
    return runner.run(resume=resume)


@pytest.fixture(scope="module")
def baseline(tmp_path_factory: pytest.TempPathFactory) -> ReplayResult:
    return replay(tmp_path_factory.mktemp("base") / "run")


def open_store(result: ReplayResult) -> RunStore:
    return RunStore.open(result.run_dir / "store.sqlite", scenario_id="scn_mini_synthetic")


# ------------------------------------------------------------------ the full replay


def test_a_full_replay_finishes_with_every_event_kind(baseline: ReplayResult) -> None:
    assert [d.day for d in baseline.days] == ["2026-11-02", "2026-11-03", "2026-11-04"]
    assert baseline.days[-1].clock_time == END and baseline.degraded_days == []
    with open_store(baseline) as s:
        kinds = Counter(r.kind for r in s.logs.routes(run_id=RUN))
        assert set(kinds) == {"market_move", "new_source", "heartbeat", "user_edit", "resolution"}
        adopted = [r for r in s.logs.directives(run_id=RUN) if r.source == "setup"]
        assert len(adopted) == 1 + 2 + 6  # planner, two researchers, six analysts
        forecasts = s.db.read("SELECT id, MAX(version) FROM forecasts GROUP BY id")
        assert len(forecasts) == 4 and all(v >= 2 for _, v in forecasts)
        assert s.logs.changelog(run_id=RUN)
    assert (baseline.run_dir / "changelog.md").read_text(encoding="utf-8").startswith("## ")


def test_two_runs_give_identical_stores(baseline: ReplayResult, tmp_path: Path) -> None:
    again = replay(tmp_path / "run")
    assert again.digest == baseline.digest
    assert (tmp_path / "run" / "changelog.md").read_text() == (
        baseline.run_dir / "changelog.md"
    ).read_text()


def test_no_tool_call_reads_past_the_clock(baseline: ReplayResult) -> None:
    with open_store(baseline) as s:
        calls = s.logs.tool_calls(run_id=RUN)
        steps = {r.created_at for r in s.logs.routes(run_id=RUN)} | {START}
    assert calls
    for c in calls:
        assert c.as_of <= c.created_at <= END, c
        assert c.created_at in steps  # every call ran inside the initial pass or an event
        assert c.as_of_requested is None or c.as_of_requested > c.as_of  # clipped, never obeyed


def test_budgets_are_never_exceeded(baseline: ReplayResult) -> None:
    b = config().scenario.budget
    with open_store(baseline) as s:
        calls = s.logs.llm_calls(run_id=RUN)
    per_day = Counter(c.created_at.date() for c in calls)
    assert max(per_day.values()) <= b.max_llm_calls_per_day
    assert len(calls) <= b.max_llm_calls_per_run
    assert sum(d.llm_calls for d in baseline.days) == len(calls)


def test_every_llm_call_names_its_event_and_the_opening_pass_none(baseline: ReplayResult) -> None:
    with open_store(baseline) as s:
        calls = s.logs.llm_calls(run_id=RUN)
        handled = {r.event_id: r.created_at for r in s.logs.routes(run_id=RUN, status="handled")}
    opening = [c for c in calls if c.event_id is None]
    in_events = [c for c in calls if c.event_id is not None]
    assert opening and in_events
    assert all(c.created_at == START for c in opening)  # the research pass at START
    for c in in_events:
        assert c.event_id in handled and handled[c.event_id] == c.created_at


def test_market_moves_wake_only_the_attributor_and_resolutions_nothing(
    baseline: ReplayResult,
) -> None:
    with open_store(baseline) as s:
        routes = s.logs.routes(run_id=RUN, status="handled")
        moves = {r.event_id for r in routes if r.kind == "market_move"}
        resolutions = {r.event_id for r in routes if r.kind == "resolution"}
        recs = s.logs.directives(run_id=RUN)
        on_moves = [r for r in recs if r.event_id in moves and r.kind in ("spawn", "rerun")]
        assert (
            moves
            and on_moves
            and all(
                r.instance_id and r.instance_id.startswith("market_attributor#") for r in on_moves
            )
        )
        assert {r.source for r in recs if r.event_id in moves} == {"rule"}
        assert {r.kind for r in recs if r.event_id in resolutions} == {"noop"}
        evidence = s.db.read("SELECT COUNT(*) FROM market_evidence")[0][0]
    assert evidence > 0  # the code step ran


def test_the_manifest(baseline: ReplayResult) -> None:
    import json

    m = json.loads((baseline.run_dir / "run_manifest.json").read_text())
    assert m["run_id"] == RUN and m["kind"] == "replay" and m["finished"] is True
    assert m["orchestrator"] == "rule" and m["start"] == "2026-11-02T00:00:00Z"
    assert m["end"] == "2026-11-04T21:00:00Z" and m["step_seconds"] == 3600
    assert m["dataset_manifest"]["dataset_id"] and m["config_hash"] and m["git_commit"]
    assert m["budget"]["max_llm_calls_per_day"] == 300 and m["edits_sha256"]
    assert m["digest"] == baseline.digest and m["days"] == 3 and m["resumes"] == []


def test_checkpoints_are_named_by_the_day_they_close(baseline: ReplayResult) -> None:
    names = sorted(p.name for p in (baseline.run_dir / "checkpoints").iterdir())
    assert names == ["2026-11-02.sqlite", "2026-11-03.sqlite", "final.sqlite"]
    assert [d.checkpoint for d in baseline.days] == [f"checkpoints/{n}" for n in names]


def test_old_checkpoints_are_pruned(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import harness.runtime.replay as replay_module

    monkeypatch.setattr(replay_module, "KEEP_CHECKPOINTS", 1)
    result = replay(tmp_path / "run")
    names = sorted(p.name for p in (result.run_dir / "checkpoints").iterdir())
    assert names == ["2026-11-03.sqlite", "final.sqlite"]


# ------------------------------------------------------------------ degrading and resuming


def test_a_tiny_daily_budget_degrades_to_rules_and_still_finishes(tmp_path: Path) -> None:
    cfg = config(max_llm_calls_per_event=4, max_llm_calls_per_day=6)
    result = replay(tmp_path / "run", cfg=cfg)
    assert result.days[-1].clock_time == END
    assert result.degraded_days == ["2026-11-02", "2026-11-03"]  # day 3 stays under the cap
    assert all(d.llm_calls <= 6 for d in result.days)
    with open_store(result) as s:
        rejected = [
            r
            for r in s.logs.directives(run_id=RUN, status="rejected")
            if r.errors == ["the LLM budget for the day is used up"]
        ]
        assert rejected and {r.kind for r in rejected} <= {"spawn", "rerun"}
        per_day = Counter(c.created_at.date() for c in s.logs.llm_calls(run_id=RUN))
    assert max(per_day.values()) <= 6
    first = result.days[0]
    assert first.degraded_at is not None and first.degraded_at > START


def test_resume_gives_the_same_final_state(baseline: ReplayResult, tmp_path: Path) -> None:
    run_dir = tmp_path / "run"
    with pytest.raises(ReplayInterrupted):
        replay(run_dir, stop_after=datetime(2026, 11, 3, 14, tzinfo=UTC))
    resumed = replay(run_dir, resume=True)
    assert resumed.digest == baseline.digest
    assert (run_dir / "changelog.md").read_text() == (baseline.run_dir / "changelog.md").read_text()
    import json

    m = json.loads((run_dir / "run_manifest.json").read_text())
    assert m["resumes"] == ["2026-11-03T00:00:00Z"] and m["finished"] is True


def test_resume_needs_the_same_settings_and_a_checkpoint(tmp_path: Path) -> None:
    run_dir = tmp_path / "run"
    with pytest.raises(ReplayError, match="no run_manifest"):
        replay(run_dir, resume=True)
    with pytest.raises(ReplayInterrupted):
        replay(run_dir, stop_after=datetime(2026, 11, 2, 3, tzinfo=UTC))
    with pytest.raises(ReplayError, match="no checkpoint"):
        replay(run_dir, resume=True)  # stopped before the first day ended
    with pytest.raises(ReplayError, match="differ"):
        replay(run_dir, resume=True, end=END - timedelta(hours=1))
    with pytest.raises(ReplayError, match="exists"):
        replay(run_dir)  # a fresh run over an existing store


# ------------------------------------------------------------------ the LLM orchestrator


def test_an_llm_replay_runs_deterministically(tmp_path: Path) -> None:
    a = replay(tmp_path / "a", orchestrator="llm")
    b = replay(tmp_path / "b", orchestrator="llm")
    assert a.digest == b.digest
    with open_store(a) as s:
        orch = [c for c in s.logs.llm_calls(run_id=RUN) if c.role == "orchestrator"]
        research = {
            r.event_id
            for r in s.logs.routes(run_id=RUN, status="handled")
            if r.kind in ("new_source", "heartbeat", "user_edit")
        }
    assert len(orch) == len(research)  # one noop decision per research event, none for moves


def test_an_llm_replay_falls_back_on_bad_output(tmp_path: Path) -> None:
    def broken(req: LLMRequest) -> LLMResponse:
        return LLMResponse(text="no tool call", model="fake")

    result = replay(tmp_path / "run", orchestrator="llm", llm=scripted(broken))
    with open_store(result) as s:
        fallbacks = [r for r in s.logs.directives(run_id=RUN) if r.source == "rule_fallback"]
    assert fallbacks and all(
        "fell back" in r.result["fallback_reason"] for r in fallbacks if r.round == 1
    )


def test_an_exhausted_run_cap_degrades_every_remaining_day(tmp_path: Path) -> None:
    """When the run cap runs out (not the day's), no LLM role is launched for nothing."""
    cfg = config(max_llm_calls_per_run=20)
    result = replay(tmp_path / "run", cfg=cfg, orchestrator="llm")
    assert result.llm_calls == 20 and result.days[-1].clock_time == END
    assert result.degraded_days == ["2026-11-02", "2026-11-03", "2026-11-04"]
    with open_store(result) as s:
        after = [r for r in s.logs.directives(run_id=RUN) if r.source != "setup"]
        attributor = [r for r in after if (r.instance_id or "").startswith("market_attributor#")]
        runs = [r for r in after if r.kind in ("spawn", "rerun") and r not in attributor]
        assert runs and all(r.status == "rejected" for r in runs)
        # the attributor's code step still runs on degraded days; its LLM wrapper cannot
        assert attributor and all(r.status == "executed" for r in attributor if r.kind != "noop")
        assert {e for r in runs for e in r.errors} == {"the LLM budget for the run is used up"}
        assert {r.source for r in after} == {"rule"}  # no LLM orchestrator call, no fallback noise
        assert all(r.created_at == START for r in s.logs.llm_calls(run_id=RUN))


# ------------------------------------------------------------------ stop at a cap (7c)


def test_stop_on_budget_stops_at_the_run_cap_and_resumes_with_a_raised_cap(
    baseline: ReplayResult, tmp_path: Path
) -> None:
    """7c: a capped stage stops instead of running on in budget-fallback mode; raising the cap
    and resuming from the last day checkpoint does the same work as an uncapped run (the digest
    differs only because the stored budget remainders name the caps)."""
    run_dir = tmp_path / "run"
    with pytest.raises(ReplayBudgetReached, match="max_llm_calls_per_run") as stop:
        replay(run_dir, cfg=config(max_llm_calls_per_run=50), stop_on_budget=True)
    assert stop.value.reason == "max_llm_calls_per_run" and stop.value.resumable
    import json

    m = json.loads((run_dir / "run_manifest.json").read_text())
    assert m["finished"] is False and m["degraded_days"] == []
    resumed = replay(run_dir, cfg=config(max_llm_calls_per_run=200), resume=True)
    assert resumed.degraded_days == [] and resumed.days[-1].clock_time == END
    assert resumed.llm_calls == baseline.llm_calls
    assert [(d.day, d.events_handled) for d in resumed.days] == [
        (d.day, d.events_handled) for d in baseline.days
    ]


def test_stop_on_budget_stops_at_a_day_cap(tmp_path: Path) -> None:
    with pytest.raises(ReplayBudgetReached, match="max_llm_calls_per_day") as stop:
        replay(
            tmp_path / "run",
            cfg=config(max_llm_calls_per_event=4, max_llm_calls_per_day=6),
            stop_on_budget=True,
        )
    assert not stop.value.resumable  # it stopped on the first day: no checkpoint yet


def test_without_stop_on_budget_a_cap_still_degrades(tmp_path: Path) -> None:
    result = replay(tmp_path / "run", cfg=config(max_llm_calls_per_run=50))
    assert result.days[-1].clock_time == END and result.degraded_days
