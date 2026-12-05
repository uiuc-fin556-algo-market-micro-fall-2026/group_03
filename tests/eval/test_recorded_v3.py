"""7c v3 evaluation: sealed outcomes for drivers the dataset leaves unresolved, and the split of
each forecast by driver group. Synthetic inputs only (the mini fixture with a scoped GOV_XX)."""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "agents"))
sys.path.insert(0, str(ROOT / "tests" / "runtime"))

from test_replay import START  # noqa: E402
from test_replay_scoped import DECOY, EXPOSED  # noqa: E402
from test_replay_scoped import run as scoped_run  # noqa: E402, F401

from harness.core.models import DriverMarket  # noqa: E402
from harness.eval.recorded import (  # noqa: E402
    ClearTime,
    RecordedEvalError,
    driver_split,
    evaluate,
    realized_drivers,
    render_markdown,
    sealed_outcomes,
)

ROLES = {
    "SYN_ENRG": ("exposure", True),
    "SYN_XXUT": ("exposure", False),
    "SYN_WEAK": ("exposure", True),
    "SYN_NUL1": ("negative_control", False),
}


@pytest.fixture
def at_root(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(ROOT)  # the manifest's scenario and dataset paths are repo-relative


def _contracts(path: Path) -> Path:
    def spec(cid: str, ticker: str) -> dict[str, object]:
        return {
            "contract_id": cid,
            "role": "driver",
            "ticker": ticker,
            "event_ticker": ticker.rsplit("-", 1)[0],
            "title": "Who wins?",
            "outcome_label": "A",
            "rules_primary": "If A wins, then Yes.",
            "opens_at": "2026-08-17T00:00:00Z",
            "close_time": "2026-11-04T04:20:15Z",
            "resolution": None,
        }

    path.write_text(
        yaml.safe_dump(
            {
                "venue": "v",
                "raw_archive": "a.zip",
                "trades_member": "t",
                "markets_member": "m",
                "contracts": [spec("GOV_XX", "GOVXX-26-D"), spec("GOV_YY", "GOVYY-26-D")],
            }
        )
    )
    return path


def _sealed(root: Path, content: object) -> None:
    folder = root / "data" / "eval_only"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "r.json").write_text(json.dumps(content))


def test_sealed_outcomes_map_tickers_to_contract_ids(tmp_path: Path) -> None:
    contracts = _contracts(tmp_path / "c.contracts.yaml")
    _sealed(
        tmp_path,
        {
            "GOVXX-26-D": {"event": "E", "outcome": "A", "result": "yes"},
            "GOVYY-26-D": {"event": "E", "outcome": "A", "result": "no"},
            "OTHER-26-D": {"event": "E", "outcome": "A", "result": "yes"},  # not mapped: skipped
        },
    )
    assert sealed_outcomes("r.json", contracts, root=tmp_path) == {
        "GOV_XX": True,
        "GOV_YY": False,
    }
    _sealed(tmp_path, {"GOVXX-26-D": {"result": "void"}})
    with pytest.raises(RecordedEvalError, match="not yes/no"):
        sealed_outcomes("r.json", contracts, root=tmp_path)
    with pytest.raises(RecordedEvalError, match="no such file"):
        sealed_outcomes("missing.json", contracts, root=tmp_path)


def _market(cid: str) -> DriverMarket:
    return SimpleNamespace(contract_id=cid)  # type: ignore[return-value]


def test_realized_drivers_need_a_sealed_result_only_when_sealed_results_are_given() -> None:
    clear = ClearTime(datetime(2026, 11, 4, tzinfo=UTC), "trades", {"HOUSE_D": True}, {})
    markets = [_market("HOUSE_D"), _market("GOV_XX")]
    assert realized_drivers(markets, clear, None) == {"HOUSE_D": True}  # as before: odds kept
    assert realized_drivers(markets, clear, {"GOV_XX": False, "HOUSE_D": False}) == {
        "HOUSE_D": True,  # the dataset's resolution comes first
        "GOV_XX": False,
    }
    with pytest.raises(RecordedEvalError, match="GOV_XX .* no sealed result"):
        realized_drivers(markets, clear, {})


T0 = START.replace(hour=12)


def test_driver_split_adds_up_and_keeps_scoped_terms_to_their_targets(
    scoped_run,  # type: ignore[no-untyped-def]  # noqa: F811
    at_root: None,
) -> None:
    cfg, out, result, prompts = scoped_run
    from test_replay import END

    real = {"HOUSE_D": True, "SENATE_D": False, "GOV_XX": True}
    sp = driver_split(out, T0, END, real)
    assert sp["groups"] == {"unscoped": ["HOUSE_D", "SENATE_D"], "scoped": ["GOV_XX"]}
    rows = {r["target_id"]: r for r in sp["rows"]}
    decoy, exposed = rows[DECOY], rows[EXPOSED]
    assert decoy["drivers"]["scoped"] == [] and exposed["drivers"]["scoped"] == ["GOV_XX"]
    for k in ("realized_scoped_research", "realized_scoped_market", "term_scoped"):
        assert decoy[k] == 0.0
    assert decoy["change_odds_scoped"] == 0.0
    for r in sp["rows"]:
        parts = [
            r[f"realized_{g}_{s}"] for g in ("unscoped", "scoped") for s in ("research", "market")
        ]
        if None not in parts:
            assert r["realized_total"] == pytest.approx(sum(parts))
        if r["change"] is not None:
            assert r["change"] == pytest.approx(
                r["change_research"] + r["change_odds_unscoped"] + r["change_odds_scoped"]
            )
        if r["term_total"] is not None and r["mc_mean_t1"] is not None:
            assert r["term_total"] == pytest.approx(r["mc_mean_t1"], abs=0.005)
    # the exposed target's scoped term is its GOV_XX yes research estimate (-0.04)
    assert exposed["realized_scoped_research"] + exposed["realized_scoped_market"] == (
        pytest.approx(-0.04, abs=0.01)
    )
    flipped = driver_split(out, T0, END, real | {"GOV_XX": False})
    frows = {r["target_id"]: r for r in flipped["rows"]}
    assert frows[DECOY]["realized_total"] == decoy["realized_total"]
    assert frows[EXPOSED]["realized_total"] != exposed["realized_total"]
    assert sp["summary"]["with_scoped"]["n"] == 1


def test_evaluate_scores_with_sealed_outcomes_and_renders_the_split(
    scoped_run,  # type: ignore[no-untyped-def]  # noqa: F811
    at_root: None,
    tmp_path: Path,
) -> None:
    cfg, out, result, prompts = scoped_run
    targets = tmp_path / "t.targets.yaml"
    targets.write_text(
        "targets:\n"
        + "".join(
            f"  - {{ticker: {k}, role: {role}, primary: {str(p).lower()}}}\n"
            for k, (role, p) in ROLES.items()
        )
    )
    with pytest.raises(RecordedEvalError, match="GOV_XX is not resolved in the dataset"):
        evaluate(out, out, targets, outcomes={})  # sealed results given, but not for GOV_XX
    r = evaluate(out, out, targets, outcomes={"GOV_XX": True}, split_from=T0)
    assert r["runs"]["llm"]["extra"]["realized_drivers"]["GOV_XX"] is True
    assert r["runs"]["llm"]["extra"]["scoped_targets"] == [EXPOSED]
    assert r["comparison_scoped"]["all_1d"]["llm"]["targets"] == 1
    assert r["driver_split"]["realized"]["GOV_XX"] is True
    md = render_markdown(r)
    assert "GOV_XX yes" in md and "sealed results" in md
    assert "Targets with scoped-driver terms (1)" in md
    assert "by driver group" in md and "| SYN_XXUT |" in md
    # without sealed results the scoped sections are absent where nothing is scoped
    plain = evaluate(out, out, targets, outcomes={"GOV_XX": False})
    assert plain["driver_split"] is None
