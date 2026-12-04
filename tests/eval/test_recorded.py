"""Recorded-data evaluation (phase 7c): small made-up inputs, no network, no real LLM."""

from __future__ import annotations

import json
import shutil
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "runtime"))

from test_replay import replay  # noqa: E402

from harness.eval.recorded import (  # noqa: E402
    SHORT_CLAIM_ID,
    ClearTime,
    Realized,
    RecordedEvalError,
    TargetRole,
    TargetRow,
    _numbers_changed,
    clear_time,
    evaluate,
    evaluate_run,
    realized_abnormal,
    realized_moves,
    render_markdown,
    summarize,
)

T0 = datetime(2026, 11, 3, 23, tzinfo=UTC)


def _t(minutes: int) -> datetime:
    return T0 + timedelta(minutes=minutes)


# ------------------------------------------------------------------ stubs


class _Markets:
    def __init__(self, contracts: list[Any], quotes: dict[str, list[tuple[datetime, float]]]):
        self.contracts, self.quotes = contracts, quotes

    def list_contracts(self, *, as_of: datetime) -> list[Any]:
        return self.contracts

    def get_history(self, cid: str, start: datetime, *, as_of: datetime, venue: str) -> Any:
        rows = [(ts, p) for ts, p in self.quotes[cid] if start <= ts <= as_of]
        return pd.DataFrame(rows, columns=["ts", "last"])


def _contract(cid: str, resolution: str | None, resolved: datetime | None) -> Any:
    return SimpleNamespace(
        contract_id=cid,
        venue="v",
        opens_at=T0 - timedelta(days=1),
        resolution=resolution,
        resolved_at=resolved,
    )


def _data(markets: Any = None, prices: Any = None) -> Any:
    return SimpleNamespace(
        markets=markets, prices=prices, manifest=SimpleNamespace(coverage_end=_t(10_000))
    )


# ------------------------------------------------------------------ clear time


def test_clear_time_is_the_first_time_both_contracts_are_past_the_level_together() -> None:
    contracts = [_contract("A", "yes", _t(300)), _contract("B", "no", _t(320))]
    quotes = {
        # A crosses 0.95 at 10, dips at 30, is back at 60
        "A": [(_t(0), 0.90), (_t(10), 0.96), (_t(30), 0.94), (_t(60), 0.97)],
        # B resolved no: its realized side is 1 - last; 0.04 at 40 means 0.96
        "B": [(_t(0), 0.20), (_t(40), 0.04), (_t(400), 0.0)],
    }
    c = clear_time(_data(_Markets(contracts, quotes)), {"A": "v", "B": "v"})
    assert c.at == _t(60)  # at 40 A was back at 0.94
    assert c.how == "trades"
    assert c.realized == {"A": True, "B": False}


def test_clear_time_falls_back_to_the_latest_resolution() -> None:
    contracts = [_contract("A", "yes", _t(300)), _contract("B", "yes", _t(320))]
    quotes = {"A": [(_t(0), 0.99)], "B": [(_t(0), 0.80), (_t(500), 0.99)]}  # after resolution
    c = clear_time(_data(_Markets(contracts, quotes)), {"A": "v", "B": "v"})
    assert (c.at, c.how) == (_t(320), "resolved_at")


def test_clear_time_refuses_an_unresolved_driver() -> None:
    contracts = [_contract("A", "yes", _t(300)), _contract("B", None, None)]
    with pytest.raises(RecordedEvalError, match="not resolved"):
        clear_time(_data(_Markets(contracts, {})), {"A": "v", "B": "v"})


# ------------------------------------------------------------------ abnormal returns


class _Prices:
    def __init__(self, ts: pd.DatetimeIndex, ret: np.ndarray, mkt: np.ndarray) -> None:
        self.ts, self.ret, self.mkt = ts, ret, mkt

    def get_returns(self, ticker: str, start: datetime, *, as_of: datetime, freq: str) -> Any:
        keep = (self.ts >= start) & (self.ts <= as_of)
        return pd.DataFrame({"ts": self.ts[keep], "ret": self.ret[keep]})

    def get_factor_returns(self, ids: list[str], start: datetime, *, as_of: datetime) -> Any:
        keep = (self.ts >= start) & (self.ts <= as_of)
        return pd.DataFrame(
            {"ts": self.ts[keep], "factor_id": "MKT", "value_return": self.mkt[keep]}
        )


def _prices(shock_at: int, shock: float) -> tuple[Any, pd.DatetimeIndex]:
    rng = np.random.default_rng(3)
    ts = pd.date_range("2026-08-01 21:00", periods=80, freq="D", tz="UTC")
    mkt = rng.normal(0, 0.01, len(ts))
    ret = 0.0005 + 1.5 * mkt + rng.normal(0, 0.002, len(ts))
    ret[shock_at] += shock
    return _Prices(ts, ret, mkt), ts


def test_abnormal_return_starts_at_the_first_bar_after_the_clear_time() -> None:
    prices, ts = _prices(shock_at=61, shock=0.05)
    data = _data(prices=prices)
    # cleared exactly at bar 60's stamp: that bar closed before anyone could react
    one = realized_abnormal(
        data,
        "X",
        ts[60].to_pydatetime(),
        factor_ids=["MKT"],
        estimation_bars=40,
        bars=1,
        as_of=ts[-1].to_pydatetime(),
    )
    assert one is not None
    assert one.event_start == ts[61].to_pydatetime() and one.n_estimation == 40
    assert one.car == pytest.approx(0.05, abs=0.01) and one.p_value < 0.001
    five = realized_abnormal(
        data,
        "X",
        ts[60].to_pydatetime(),
        factor_ids=["MKT"],
        estimation_bars=40,
        bars=5,
        as_of=ts[-1].to_pydatetime(),
    )
    assert five is not None and five.event_end == ts[65].to_pydatetime()


def test_abnormal_return_is_none_without_enough_history() -> None:
    prices, ts = _prices(shock_at=11, shock=0.05)
    got = realized_abnormal(
        _data(prices=prices),
        "X",
        ts[10].to_pydatetime(),
        factor_ids=["MKT"],
        estimation_bars=40,
        bars=1,
        as_of=ts[-1].to_pydatetime(),
    )
    assert got is None


# ------------------------------------------------------------------ summaries


def _row(
    ticker: str,
    mean: float | None,
    iv80: tuple[float, float] | None,
    car: float,
    *,
    primary: bool = True,
    role: str = "exposure",
    p: float = 0.5,
) -> TargetRow:
    real = Realized(car, 0.01, p, T0, T0, 40)
    return TargetRow(
        ticker=ticker,
        target_id=f"tgt_{ticker}",
        role=role,
        primary=primary,
        status="estimated" if mean is not None else "no_detectable_effect",
        method=None,
        mean=mean,
        intervals={} if iv80 is None else {"0.8": iv80, "0.95": (iv80[0] - 1, iv80[1] + 1)},
        held={},
        stored_forecast=None,
        stored_status=None,
        final_status=None,
        realized={"1": real, "5": None},
    )


def test_coverage_counts_only_targets_with_a_number() -> None:
    rows = [
        _row("A", 0.01, (0.0, 0.02), 0.015),  # inside 80%
        _row("B", 0.01, (0.0, 0.02), 0.05),  # outside 80%, inside 95%
        _row("C", None, None, 0.30),  # null: not a miss, counted apart
    ]
    s = summarize(rows)
    assert s["targets"] == 3 and s["scored"] == 2
    assert s["status"] == {"estimated": 2, "no_detectable_effect": 1}
    assert (s["coverage_80"]["hits"], s["coverage_80"]["n"]) == (1, 2)
    assert (s["coverage_95"]["hits"], s["coverage_95"]["n"]) == (2, 2)
    assert s["mean_error"] == pytest.approx((0.005 + 0.04) / 2)
    assert s["mean_abs_error_zero_forecast"] == pytest.approx((0.015 + 0.05) / 2)
    assert s["same_sign"] == {"n": 2, "hits": 2}
    five = summarize(rows, "5")
    assert five["scored"] == 0 and five["coverage_80"]["share"] is None


def test_a_labelled_market_prior_number_passes_the_negative_control() -> None:
    """7c v2.1: the number keeps the label "no detectable effect"; a control with it passes."""
    from dataclasses import replace

    from harness.eval.recorded import controls

    labelled = replace(_row("N", 0.004, (-0.1, 0.1), 0.0, role="negative_control"),
                       no_detectable_label=True)  # fmt: skip
    plain = _row("M", 0.004, (-0.1, 0.1), 0.0, role="negative_control")
    out = {c["ticker"]: c for c in controls([labelled, plain])}
    assert out["N"]["passed"] and out["N"]["no_detectable_label"]
    assert out["N"]["mean"] == 0.004 and out["N"]["interval_80"] == (-0.1, 0.1)  # actual number
    assert not out["M"]["passed"]
    assert summarize([labelled, plain])["no_detectable_label"] == 1


def test_realized_moves_counts_significant_returns_per_set() -> None:
    rows = [
        _row("A", None, None, 0.05, p=0.001),
        _row("B", None, None, 0.01, p=0.04, primary=False),
        _row("K", None, None, 0.0, p=0.9, primary=False, role="negative_control"),
    ]
    m = realized_moves(rows)
    assert m["primary_1d"]["significant"] == ["A"] and m["primary_1d"]["n"] == 1
    assert m["all_1d"]["significant"] == ["A", "B"]
    assert m["all_1d"]["holm_significant"] == ["A"]  # 0.04 * 2 > 0.05
    assert m["controls_1d"]["significant"] == [] and m["all_5d"]["n"] == 0


def test_short_claim_id_pattern_is_the_gate_wording_only() -> None:
    gate = "verifier: rationale mentions clm_017, which does not exist at 2026-10-30T20:00:00+00:00"
    assert SHORT_CLAIM_ID.search(gate)
    assert not SHORT_CLAIM_ID.search("Scope mismatch: clm_020 and clm_022 are about Congress")
    assert not SHORT_CLAIM_ID.search(
        "rationale mentions clm_stance_researcher-1_004 but the estimate does not cite it"
    )


def test_a_change_counts_only_when_status_or_numbers_move() -> None:
    old = {"version": 1, "status": "no_detectable_effect", "mean": None}
    assert not _numbers_changed(old, {**old, "version": 2})
    assert _numbers_changed(old, {**old, "version": 2, "status": "estimated", "mean": 0.1})
    assert _numbers_changed(None, old)


# ------------------------------------------------------------------ on a replay


@pytest.fixture(scope="module")
def run(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("rec") / "run"
    replay(out)
    return out


@pytest.fixture
def at_root(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(ROOT)  # the manifest's scenario and dataset paths are repo-relative


def _roles() -> dict[str, TargetRole]:
    return {
        "SYN_ENRG": TargetRole("SYN_ENRG", "exposure", True),
        "SYN_XXUT": TargetRole("SYN_XXUT", "exposure", False),
        "SYN_WEAK": TargetRole("SYN_WEAK", "exposure", True),
        "SYN_NUL1": TargetRole("SYN_NUL1", "negative_control", False),
    }


def test_refuses_a_run_whose_drivers_are_not_all_resolved(
    run: Path, tmp_path: Path, at_root: None
) -> None:
    targets = tmp_path / "t.targets.yaml"
    targets.write_text(
        "targets:\n"
        + "".join(
            f"  - {{ticker: {r.ticker}, role: {r.role}, primary: {str(r.primary).lower()}}}\n"
            for r in _roles().values()
        )
    )
    with pytest.raises(RecordedEvalError, match="GOV_XX is not resolved"):
        evaluate(run, run, targets)


def test_reads_the_realized_row_at_the_given_clear_time(run: Path, at_root: None) -> None:
    clear = ClearTime(
        at=datetime(2026, 11, 4, 6, tzinfo=UTC),
        how="trades",
        realized={"HOUSE_D": False, "SENATE_D": False},
        resolved_at={},
    )
    ev, used = evaluate_run(run, _roles(), clear=clear)
    assert used is clear
    assert sorted(r.ticker for r in ev.rows) == sorted(_roles())
    assert {r.role for r in ev.rows if r.ticker == "SYN_NUL1"} == {"negative_control"}
    for r in ev.rows:
        assert r.status in ("estimated", "no_detectable_effect", "pending")
        assert (r.mean is None) == (r.status != "estimated")
        assert r.stored_forecast is not None and r.stored_forecast.startswith("fct_")
        # the mini dataset has 21 hourly bars: too few for the estimation window
        assert r.realized == {"1": None, "5": None}
    assert ev.llm["calls"] > 0 and ev.escalations["matching"] == 0
    assert ev.stability["per_target_before_clear"]["mean"] is not None


def test_the_unknown_target_is_refused(run: Path, at_root: None) -> None:
    roles = _roles()
    del roles["SYN_WEAK"]
    clear = ClearTime(datetime(2026, 11, 4, 6, tzinfo=UTC), "trades", {"HOUSE_D": False}, {})
    with pytest.raises(RecordedEvalError, match="SYN_WEAK"):
        evaluate_run(run, roles, clear=clear)


def test_the_report_renders_from_the_json(run: Path, tmp_path: Path, at_root: None) -> None:
    clear = ClearTime(
        datetime(2026, 11, 4, 6, tzinfo=UTC), "trades", {"HOUSE_D": False, "SENATE_D": False}, {}
    )
    base = tmp_path / "base"
    shutil.copytree(run, base)
    from harness.eval.recorded import _run_dict, compare, controls
    from harness.eval.recorded import realized_moves as moves

    llm, _ = evaluate_run(run, _roles(), clear=clear)
    rule, _ = evaluate_run(base, _roles(), clear=clear)
    result = json.loads(
        json.dumps(
            {
                "clear": {"at": "x", "how": "trades", "realized": {"A": True}, "resolved_at": {}},
                "runs": {"llm": _run_dict(llm), "rule": _run_dict(rule)},
                "comparison": compare(llm, rule),
                "controls": {"llm": controls(llm.rows), "rule": controls(rule.rows)},
                "realized_moves": moves(llm.rows),
                "short_claim_ids": {
                    "baseline_escalations": 0,
                    "baseline_escalations_before_clear": 0,
                    "llm_escalations": 0,
                    "baseline_estimates": 0,
                    "baseline_estimates_before_clear": 0,
                    "baseline_estimates_realized_cells": 0,
                    "targets_affected": [],
                    "targets_affected_realized_cells": [],
                    "held_in_realized_cells_at_clear": {},
                    "comparison_set_aside": compare(llm, rule),
                },
                "synthetic": [],
            },
            default=str,
        )
    )
    md = render_markdown(result, notes="A plain finding.")
    assert "## Primary result" in md and "## Sample size" in md
    assert "One election is one draw" in md
    assert "## Findings\n\nA plain finding." in md
    assert "| SYN_NUL1 |" in md and "| SYN_ENRG |" in md
    assert "| Control | LLM: realized-outcome forecast | LLM: mean | LLM: 80% | LLM: passed" in md
    assert "| Rule: mean | Rule: 80% | Rule: passed |" in md
    assert "# Recorded 2026 midterm replay: evaluation (`real-replay-v1`)" in md
    assert "is read at" not in md

    # 7c v2.1: another LLM run in the second column, the first read before the clear time
    result["labels"] = {
        "title": "v2.1 beside v1",
        "llm": "v2.1 run",
        "rule": "v1 run",
        "llm_col": "v2.1",
        "rule_col": "v1",
        "llm_short": "v2.1",
        "rule_short": "v1",
    }
    result["runs"]["llm"]["state_at"] = "2026-11-02T03:00:00+00:00"
    md = render_markdown(result)
    assert "# v2.1 beside v1" in md and "| | v2.1 | v1 |" in md
    assert "- **v2.1 run is read at 2026-11-02T03:00:00+00:00, not at the clear time:**" in md
    assert "| v2.1: mean | v2.1: 80% | v2.1: passed |" in md and "| v1: mean |" in md
    assert "Rule baseline" not in md and "| Rule:" not in md
    assert "| LLM orchestrator |" not in md
    assert "(v1 run) *" in md  # the escalation section names the second run


def test_a_run_can_be_read_at_an_accepted_state_before_the_clear_time(
    run: Path, at_root: None
) -> None:
    clear = ClearTime(
        datetime(2026, 11, 4, 6, tzinfo=UTC), "trades", {"HOUSE_D": False, "SENATE_D": False}, {}
    )
    at = datetime(2026, 11, 2, 3, tzinfo=UTC)
    early, _ = evaluate_run(run, _roles(), clear=clear, state_at=at)
    late, _ = evaluate_run(run, _roles(), clear=clear)
    assert early.state_at == at.isoformat() and late.state_at is None
    assert sorted(r.ticker for r in early.rows) == sorted(_roles())

    def version(ref: str | None) -> int:
        assert ref is not None
        return int(ref.rsplit("@v", 1)[1])

    for e, x in zip(early.rows, late.rows, strict=True):
        assert version(e.stored_forecast) <= version(x.stored_forecast)
        assert e.final_status == x.final_status  # the run's end is read the same way
    assert sum(version(r.stored_forecast) for r in early.rows) < sum(
        version(r.stored_forecast) for r in late.rows
    )


@pytest.mark.parametrize(
    "at", [datetime(2026, 11, 1, tzinfo=UTC), datetime(2026, 11, 4, 6, tzinfo=UTC)]
)
def test_the_accepted_state_must_lie_between_the_start_and_the_clear_time(
    run: Path, at_root: None, at: datetime
) -> None:
    clear = ClearTime(datetime(2026, 11, 4, 6, tzinfo=UTC), "trades", {"HOUSE_D": False}, {})
    with pytest.raises(RecordedEvalError, match="state_at"):
        evaluate_run(run, _roles(), clear=clear, state_at=at)


def test_an_unfinished_run_is_read_only_at_a_state_it_reached(
    run: Path, tmp_path: Path, at_root: None
) -> None:
    stopped = tmp_path / "stopped"
    shutil.copytree(run, stopped)
    path = stopped / "run_manifest.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), "finished": False}))
    clear = ClearTime(datetime(2026, 11, 4, 6, tzinfo=UTC), "trades", {"HOUSE_D": False}, {})
    with pytest.raises(RecordedEvalError, match="did not finish"):
        evaluate_run(stopped, _roles(), clear=clear)
    ev, _ = evaluate_run(
        stopped, _roles(), clear=clear, state_at=datetime(2026, 11, 2, 3, tzinfo=UTC)
    )
    assert ev.state_at is not None


# ------------------------------------------------------------------ 7c v2.2 evaluation


def test_forecast_changes_split_into_research_and_odds(run: Path, at_root: None) -> None:
    from harness.eval.recorded import forecast_changes

    # the mini run's first number appears on Nov 4
    t0, t1 = datetime(2026, 11, 4, 0, tzinfo=UTC), datetime(2026, 11, 4, 20, tzinfo=UTC)
    ch = forecast_changes(run, t0, t1)
    assert ch["summary"]["targets"] == len(_roles())
    assert ch["summary"]["split"] >= 1  # the mini run has numbers to split
    assert set(ch["odds"]["t0"]) == set(ch["odds"]["t1"]) >= {"HOUSE_D", "SENATE_D"}
    for r in ch["rows"]:
        if r["change"] is None:
            continue
        assert r["change"] == pytest.approx(r["mean_t1"] - r["mean_t0"])
        assert r["research"] + r["odds"] == pytest.approx(r["change"], abs=1e-12)
    with pytest.raises(RecordedEvalError, match="empty"):
        forecast_changes(run, t1, t0)


def test_odds_at_the_same_time_changes_nothing(run: Path, at_root: None) -> None:
    from harness.core.models import ImpactTarget
    from harness.eval.recorded import _open
    from harness.runtime.forecasting import Forecaster
    from harness.store import RunStore

    manifest, cfg, data = _open(run)
    at = datetime(2026, 11, 3, 12, tzinfo=UTC)
    with RunStore.open(run / "store.sqlite", scenario_id=cfg.scenario.id, readonly=True) as s:
        fc = Forecaster(
            s,
            data,
            scenario_id=cfg.scenario.id,
            rules=cfg.scenario.trigger_rules,
            analysis=cfg.analysis,
            verify=cfg.verify,
        )
        ids = [t.id for t in s.objects.as_of(at).query(ImpactTarget)]
        a = fc.compute(ids, at).forecasts
        b = fc.compute(ids, at, odds_at=at).forecasts
        assert a == b


def test_extra_runs_render_as_more_columns(run: Path, tmp_path: Path, at_root: None) -> None:
    from harness.eval.recorded import _changes_section, _run_dict, compare, controls

    clear = ClearTime(
        datetime(2026, 11, 4, 6, tzinfo=UTC), "trades", {"HOUSE_D": False, "SENATE_D": False}, {}
    )
    llm, _ = evaluate_run(run, _roles(), clear=clear)
    early, _ = evaluate_run(
        run, _roles(), clear=clear, state_at=datetime(2026, 11, 2, 3, tzinfo=UTC)
    )
    cmp = compare(llm, llm, extra={"also_1": early})
    assert set(cmp["all_1d"]) == {"llm", "rule", "also_1"}
    order = ["llm", "also_1", "rule"]
    result = json.loads(
        json.dumps(
            {
                "labels": {
                    "title": "T",
                    **{
                        k: v
                        for key, v in (("llm", "v2.2"), ("also_1", "v2.1"), ("rule", "v1"))
                        for k in (key, f"{key}_col", f"{key}_short")
                    },
                },
                "order": order,
                "clear": {"at": "x", "how": "trades", "realized": {"A": True}, "resolved_at": {}},
                "runs": {"llm": _run_dict(llm), "also_1": _run_dict(early), "rule": _run_dict(llm)},
                "comparison": cmp,
                "controls": {
                    k: controls(e.rows) for k, e in (("llm", llm), ("also_1", early), ("rule", llm))
                },
                "changes": None,
                "realized_moves": {},
                "short_claim_ids": {
                    "baseline_escalations": 0,
                    "baseline_escalations_before_clear": 0,
                    "llm_escalations": 0,
                    "baseline_estimates": 0,
                    "baseline_estimates_before_clear": 0,
                    "baseline_estimates_realized_cells": 0,
                    "targets_affected": [],
                    "targets_affected_realized_cells": [],
                    "held_in_realized_cells_at_clear": {},
                    "comparison_set_aside": compare(llm, llm),
                },
                "synthetic": [],
            },
            default=str,
        )
    )
    md = render_markdown(result)
    assert "| | v2.2 | v2.1 | v1 |" in md
    assert "v2.2: passed | v2.1: realized-outcome forecast" in md
    assert "| v2.1: status | v2.1: mean | v2.1: 80% | v1: status |" in md
    assert "is read at 2026-11-02T03:00:00+00:00" in md
    ch = {
        "t0": "a",
        "t1": "b",
        "odds": {"t0": {"X": 0.4}, "t1": {"X": 0.6}},
        "summary": {
            "targets": 1,
            "split": 1,
            "mean_abs_change": 0.01,
            "mean_abs_research": 0.008,
            "mean_abs_odds": 0.002,
            "research_larger": 1,
            "sign_flips": 0,
        },
        "rows": [
            {
                "ticker": "SYN_ENRG",
                "mean_t0": 0.0,
                "mean_t1": 0.01,
                "change": 0.01,
                "research": 0.008,
                "odds": 0.002,
                "stored_mean_t0": 0.0,
                "stored_mean_t1": 0.01,
                "width_80_t0": 0.2,
                "width_80_t1": 0.1,
            }
        ],
    }
    text = "\n".join(_changes_section(ch, "v2.2"))
    assert (
        "X 0.400 → 0.600" in text and "| SYN_ENRG | +0.0000 | +0.0100 | +0.0100 | +0.0080 |" in text
    )
