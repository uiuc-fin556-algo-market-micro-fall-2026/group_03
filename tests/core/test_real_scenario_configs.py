"""The recorded 2026 midterm scenario and its companion files agree with each other (phase 7b).

Pure config checks: no dataset and no raw data is read (the real data is never in git).
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from harness.core.scenario_config import load_scenario

ROOT = Path(__file__).resolve().parents[2]
SCENARIOS = ROOT / "scenarios"
SCENARIO = SCENARIOS / "midterms_2026_real.yaml"
CONTRACTS = SCENARIOS / "midterms_2026_real.contracts.yaml"
ACTORS = SCENARIOS / "midterms_2026_real.actors.yaml"
TARGETS = SCENARIOS / "midterms_2026_real.targets.yaml"
T0 = datetime(2026, 12, 2, tzinfo=UTC)
UTC_Z = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,6})?Z")


def _yaml(path: Path) -> Any:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _utc(text: str) -> datetime:
    assert isinstance(text, str) and UTC_Z.fullmatch(text), f"not a quoted UTC 'Z' time: {text!r}"
    return datetime.fromisoformat(text)


# ------------------------------------------------------------------ the scenario


def test_real_scenario_loads() -> None:
    cfg = load_scenario(SCENARIO, created_at=T0)
    assert cfg.scenario.id == "scn_midterms_2026_real"
    assert cfg.dataset == Path("data/recorded/midterms_2026_real_v1")
    assert cfg.driver_contract_ids == ("HOUSE_D", "SENATE_D")
    assert len(cfg.target_tickers) == 47


def test_scenario_does_not_reveal_roles() -> None:
    # The planner reads the scenario; which stocks are controls must not be in it.
    # (The setting name placebo_windows is a method setting, not a role.)
    text = SCENARIO.read_text(encoding="utf-8").lower().replace("placebo_windows", "")
    for word in ("negative_control", "negative control", "placebo", "comparison"):
        assert word not in text


# ------------------------------------------------------------------ the 7c freeze (real-replay-v1)


def test_scenario_is_frozen_with_every_setting_written_out() -> None:
    """7c: no code default may change underneath the frozen run, so each section lists every field
    of its model (venue_of_record is unset on purpose: one venue)."""
    from harness.core.models import Budget, TriggerRules
    from harness.core.scenario_config import (
        POST_V1_RESEARCH_FIELDS,
        POST_V2_1_FIELDS,
        POST_V2_FIELDS,
        AnalysisSettings,
        ResearchSettings,
        VerifySettings,
    )

    text = SCENARIO.read_text(encoding="utf-8")
    assert "Status: FROZEN for run real-replay-v1" in text
    raw = _yaml(SCENARIO)
    sections = {
        "trigger_rules": TriggerRules,
        "budget": Budget,
        "research": ResearchSettings,
        "analysis": AnalysisSettings,
        "verify": VerifySettings,
    }
    for name, model in sections.items():
        added_later = (
            POST_V2_FIELDS.get(name, frozenset())
            | POST_V2_1_FIELDS.get(name, frozenset())
            | (POST_V1_RESEARCH_FIELDS if name == "research" else frozenset())
        )
        missing = set(model.model_fields) - set(raw[name]) - {"venue_of_record"} - added_later
        assert not missing, (name, missing)
    # fields added after v1 default to v1's behaviour (off)
    research = ResearchSettings()
    assert not research.exposure_reasoning and not research.opening_market_evidence
    assert not research.commit_to_views and not research.stance_doc_coverage
    assert not research.exposure_widen_sd
    assert not AnalysisSettings().market_prior_from_unpassed


def test_frozen_values_fit_daily_bars_and_the_approved_caps() -> None:
    cfg = load_scenario(SCENARIO, created_at=T0)
    a, b = cfg.analysis, cfg.scenario.budget
    assert a.event_estimation_bars <= 45 and a.event_window_bars == 1
    assert "VOL" not in a.factor_ids and a.factor_ids == ["MKT", "SECTOR_TECH", "RATES"]
    assert a.aggregation == "bayesian" and cfg.verify.enabled
    assert cfg.research.horizon_days == 1.0
    # Stage A's caps (approved 2026-12-02: 3,500 calls / 35M tokens over stages A and B).
    assert (b.max_llm_calls_per_run, b.max_tokens_per_run) == (2000, 20_000_000)
    assert b.max_llm_calls_per_day >= 1000 and b.per_day >= 10_000_000  # the opening pass's day


def test_the_replay_model_is_pinned() -> None:
    from harness.llm.client import DEFAULT_MODEL

    assert DEFAULT_MODEL == "claude-opus-5-5"


# ------------------------------------------------------------------ contracts


def test_contracts_drivers_match_the_scenario() -> None:
    contracts = _yaml(CONTRACTS)["contracts"]
    drivers = tuple(c["contract_id"] for c in contracts if c["role"] == "driver")
    assert drivers == load_scenario(SCENARIO, created_at=T0).driver_contract_ids


def test_contracts_are_well_formed() -> None:
    doc = _yaml(CONTRACTS)
    assert doc["venue"] == "kalshi"
    contracts = doc["contracts"]
    ids = [c["contract_id"] for c in contracts]
    tickers = [c["ticker"] for c in contracts]
    assert len(set(ids)) == len(ids) and len(set(tickers)) == len(tickers)
    for c in contracts:
        assert c["role"] in ("driver", "reference"), c
        assert c["resolution"] in ("yes", "no"), c
        assert c["ticker"].startswith(c["event_ticker"] + "-"), c
        for key in ("title", "outcome_label", "rules_primary"):
            assert isinstance(c[key], str) and c[key].strip(), (c["contract_id"], key)
        assert _utc(c["opens_at"]) < _utc(c["close_time"]), c


def test_each_event_has_exactly_one_yes() -> None:
    by_event: dict[str, list[str]] = {}
    for c in _yaml(CONTRACTS)["contracts"]:
        by_event.setdefault(c["event_ticker"], []).append(c["resolution"])
    for event, results in by_event.items():
        assert results.count("yes") == 1, event


def test_contracts_of_one_event_share_times() -> None:
    by_event: dict[str, set[tuple[str, str]]] = {}
    for c in _yaml(CONTRACTS)["contracts"]:
        by_event.setdefault(c["event_ticker"], set()).add((c["opens_at"], c["close_time"]))
    assert all(len(times) == 1 for times in by_event.values()), by_event


# ------------------------------------------------------------------ targets


def test_targets_match_the_scenario_in_order() -> None:
    targets = [t["ticker"] for t in _yaml(TARGETS)["targets"]]
    assert tuple(targets) == load_scenario(SCENARIO, created_at=T0).target_tickers


def test_targets_have_a_role_and_a_reason() -> None:
    for t in _yaml(TARGETS)["targets"]:
        assert t["group"] in ("thematic", "comparison"), t
        assert isinstance(t["manifest_added"], bool), t
        if t["role"] == "negative_control":
            assert t["reason"].strip() and "mechanism" not in t, t
        else:
            assert t["role"] == "exposure", t
            assert t["mechanism"].strip() and "reason" not in t, t


def test_negative_controls_are_the_users_choice() -> None:
    controls = {t["ticker"] for t in _yaml(TARGETS)["targets"] if t["role"] == "negative_control"}
    assert controls == {"KO", "PEP", "PG", "MCD"}


# ------------------------------------------------------------------ actors


def test_actors_are_well_formed() -> None:
    actors = _yaml(ACTORS)["actors"]
    ids = [a["actor_id"] for a in actors]
    names = [a["name"] for a in actors]
    assert len(set(ids)) == len(ids) and len(set(names)) == len(names)
    assert all(re.fullmatch(r"act_[a-z0-9_]+", i) for i in ids), ids
    for a in actors:
        assert set(a) <= {"actor_id", "name", "attributes", "match", "implies"}, a
        assert isinstance(a["attributes"], dict) and a["attributes"].get("role"), a
        assert set(a.get("implies", [])) <= set(ids), a
        assert all(isinstance(m, str) and m.strip() for m in a.get("match", [])), a


def test_candidates_imply_their_party_and_nobody_else_does() -> None:
    actors = _yaml(ACTORS)["actors"]
    party = {
        a["attributes"]["abbrev"]: a["actor_id"]
        for a in actors
        if a["attributes"]["role"] == "party"
    }
    for a in actors:
        if a["attributes"]["role"] == "candidate":
            assert a["implies"] == [party[a["attributes"]["party"]]], a
        else:
            assert "implies" not in a, a


def test_actor_counts_match_the_sign_off() -> None:
    roles = [a["attributes"]["role"] for a in _yaml(ACTORS)["actors"]]
    assert roles.count("party") == 3
    assert roles.count("candidate") == 27
    assert roles.count("national_leader") + roles.count("donor") == 6


def test_primary_set_is_the_23_original_thematic_stocks() -> None:
    targets = _yaml(TARGETS)["targets"]
    primary = [t for t in targets if t["primary"]]
    assert len(primary) == 23
    assert all(t["group"] == "thematic" and not t["manifest_added"] for t in primary)
    assert all(
        t["primary"] == (t["group"] == "thematic" and not t["manifest_added"]) for t in targets
    )


# ------------------------------------------------------------------ the builder's own loaders


def test_real_build_files_parse_with_the_builders_loaders() -> None:
    from harness.data.recorded.config import load_actors, load_build_config, load_contracts

    build = load_build_config(SCENARIOS / "midterms_2026_real.build.yaml")
    assert build.dataset_id == "midterms_2026_real_v1"
    assert (SCENARIOS / build.contracts_file) == CONTRACTS
    assert (SCENARIOS / build.actors_file) == ACTORS
    contracts = load_contracts(CONTRACTS)
    assert [c.contract_id for c in contracts.contracts if c.role == "driver"] == [
        "HOUSE_D",
        "SENATE_D",
    ]
    actors = load_actors(ACTORS)
    assert len(actors.actors) == 36
    assert {f.factor_id for f in build.benchmarks.factors} >= {"MKT", "SECTOR_TECH", "RATES"}
    shifts = {s.note_contains for s in build.news.time_shifts}
    assert shifts == {"page labels time EST; recorded as EDT"}


def test_v2_build_config_differs_from_v1_only_where_marked() -> None:
    v1 = _yaml(SCENARIOS / "midterms_2026_real.build.yaml")
    v2 = _yaml(SCENARIOS / "midterms_2026_real_v2.build.yaml")
    assert v1["dataset_id"] == "midterms_2026_real_v1"
    assert v2.pop("dataset_id") == "midterms_2026_real_v2"
    kalshi = v2.pop("kalshi")
    assert kalshi["opens_at"] == "first_trade"
    assert [a["archive"] for a in kalshi["archives"]] == [
        "data/raw/kalshi/kalshi_midterms_2026_history_0817_1020.zip",
        _yaml(CONTRACTS)["raw_archive"],
    ]
    assert v2["news"].pop("extra_documents_files") == ["policy_summaries_v2.jsonl"]
    for cfg in (v1, v2):
        cfg.pop("notes")
        cfg["quality"].pop("known_gaps")
        cfg.pop("dataset_id", None)
    assert v1 == v2  # same contracts, actors, equity, factors, news checks and quality checks


def test_the_synthetic_ab_arms_differ_only_in_the_v2_settings() -> None:
    from harness.core.scenario_config import POST_V1_RESEARCH_FIELDS

    a = _yaml(SCENARIOS / "midterms_2026_ab_v1.yaml")
    b = _yaml(SCENARIOS / "midterms_2026_ab_v2.yaml")
    added = {k: b["research"].pop(k) for k in sorted(POST_V1_RESEARCH_FIELDS) if k in b["research"]}
    assert added == {
        "exposure_min_sd_multiple": 2.0,
        "exposure_reasoning": True,
        "opening_market_evidence": True,
    }
    assert a == b
    assert not set(a["research"]) & POST_V1_RESEARCH_FIELDS  # arm A loads with the v1 code
    assert "SYN_DRIL" in a["targets"] and a["dataset"].endswith("midterms_v1_decoy_s101")
    assert (a["budget"]["max_llm_calls_per_run"], a["budget"]["max_tokens_per_run"]) == (
        600,
        6_000_000,
    )
    for name in ("midterms_2026_ab_v1.yaml", "midterms_2026_ab_v2.yaml"):
        load_scenario(SCENARIOS / name, created_at=T0)


# ------------------------------------------------------------------ 7c v2 freeze (real-replay-v2)

V2 = SCENARIOS / "midterms_2026_real_v2.yaml"


def test_v2_scenario_differs_from_v1_only_where_marked() -> None:
    from harness.core.scenario_config import POST_V1_RESEARCH_FIELDS

    assert "Status: FROZEN for run real-replay-v2" in V2.read_text(encoding="utf-8")
    v1, v2 = _yaml(SCENARIO), _yaml(V2)
    assert v2.pop("dataset") == "data/recorded/midterms_2026_real_v2"
    v1.pop("dataset")
    added = {k: v2["research"].pop(k) for k in sorted(POST_V1_RESEARCH_FIELDS)}
    assert added == {
        "exposure_min_sd_multiple": 2.0,
        "exposure_reasoning": True,
        "opening_market_evidence": True,
        "repair_rationale_ids": True,
    }
    assert v1 == v2


def test_v2_scenario_loads_with_every_setting_written_out() -> None:
    from harness.core.models import Budget, TriggerRules
    from harness.core.scenario_config import (
        POST_V2_1_FIELDS,
        POST_V2_FIELDS,
        AnalysisSettings,
        ResearchSettings,
        VerifySettings,
    )

    cfg = load_scenario(V2, created_at=T0)
    assert cfg.dataset == Path("data/recorded/midterms_2026_real_v2")
    assert cfg.target_tickers == load_scenario(SCENARIO, created_at=T0).target_tickers
    raw = _yaml(V2)
    for name, model in {
        "trigger_rules": TriggerRules,
        "budget": Budget,
        "research": ResearchSettings,
        "analysis": AnalysisSettings,
        "verify": VerifySettings,
    }.items():
        later = POST_V2_FIELDS.get(name, frozenset()) | POST_V2_1_FIELDS.get(name, frozenset())
        assert not set(model.model_fields) - set(raw[name]) - {"venue_of_record"} - later, name
    r = cfg.research
    assert r.exposure_reasoning and r.opening_market_evidence and r.repair_rationale_ids
    assert not r.commit_to_views and not cfg.analysis.market_prior_from_unpassed  # v2 as frozen


# ---------------------------------------------------------- 7c v2.1 freeze (real-replay-v2.1)

V21 = SCENARIOS / "midterms_2026_real_v2_1.yaml"


def test_v2_1_scenario_differs_from_v2_only_where_marked() -> None:
    from harness.core.scenario_config import POST_V2_FIELDS

    assert "Status: FROZEN for run real-replay-v2.1" in V21.read_text(encoding="utf-8")
    v2, v21 = _yaml(V2), _yaml(V21)
    added = {
        f"{section}.{k}": v21[section].pop(k)
        for section, keys in POST_V2_FIELDS.items()
        for k in sorted(keys)
    }
    assert added == {
        "research.commit_to_views": True,
        "research.stance_doc_coverage": True,
        "analysis.market_prior_from_unpassed": True,
    }
    assert v2 == v21


def test_v2_1_scenario_loads_with_every_setting_written_out() -> None:
    from harness.core.models import Budget, TriggerRules
    from harness.core.scenario_config import (
        POST_V2_1_FIELDS,
        AnalysisSettings,
        ResearchSettings,
        VerifySettings,
    )

    cfg = load_scenario(V21, created_at=T0)
    assert cfg.dataset == Path("data/recorded/midterms_2026_real_v2")
    assert (
        cfg.scenario.id == load_scenario(V2, created_at=T0).scenario.id
    )  # a fork of v2 is allowed
    raw = _yaml(V21)
    for name, model in {
        "trigger_rules": TriggerRules,
        "budget": Budget,
        "research": ResearchSettings,
        "analysis": AnalysisSettings,
        "verify": VerifySettings,
    }.items():
        later = POST_V2_1_FIELDS.get(name, frozenset())
        assert not set(model.model_fields) - set(raw[name]) - {"venue_of_record"} - later, name
    r = cfg.research
    assert r.commit_to_views and r.stance_doc_coverage and cfg.analysis.market_prior_from_unpassed
    assert not r.exposure_widen_sd  # v2.1 as frozen


# ---------------------------------------------------------- 7c v2.2 freeze (real-replay-v2.2)

V22 = SCENARIOS / "midterms_2026_real_v2_2.yaml"
V22_BUDGET = {
    "per_day": 20_000_000,
    "max_llm_calls_per_day": 2000,
    "max_llm_calls_per_run": 1600,
    "max_tokens_per_run": 26_000_000,
}


def test_v2_2_scenario_differs_from_v2_1_only_where_marked() -> None:
    from harness.core.scenario_config import POST_V2_1_FIELDS

    assert "Status: FROZEN for run real-replay-v2.2" in V22.read_text(encoding="utf-8")
    v21, v22 = _yaml(V21), _yaml(V22)
    added = {
        f"{section}.{k}": v22[section].pop(k)
        for section, keys in POST_V2_1_FIELDS.items()
        for k in sorted(keys)
    }
    assert added == {"research.exposure_widen_sd": True}
    raised = {k: v22["budget"].pop(k) for k in V22_BUDGET}
    assert raised == V22_BUDGET
    for k in V22_BUDGET:
        v21["budget"].pop(k)
    assert v21 == v22


def test_v2_2_scenario_loads_with_every_setting_written_out() -> None:
    from harness.core.models import Budget, TriggerRules
    from harness.core.scenario_config import AnalysisSettings, ResearchSettings, VerifySettings

    cfg = load_scenario(V22, created_at=T0)
    assert cfg.dataset == Path("data/recorded/midterms_2026_real_v2")
    assert cfg.scenario.id == load_scenario(V21, created_at=T0).scenario.id
    raw = _yaml(V22)
    for name, model in {
        "trigger_rules": TriggerRules,
        "budget": Budget,
        "research": ResearchSettings,
        "analysis": AnalysisSettings,
        "verify": VerifySettings,
    }.items():
        assert not set(model.model_fields) - set(raw[name]) - {"venue_of_record"}, name
    r, b = cfg.research, cfg.scenario.budget
    assert r.exposure_widen_sd and r.exposure_reasoning and r.commit_to_views
    # the opening pass's day fits: v2.1 used 724 calls / 12.0M before its per-day cap stopped it
    assert b.per_day > 12_004_566 and b.max_llm_calls_per_day > 724
    assert (b.per_event, b.max_llm_calls_per_event) == (400_000, 40)  # unchanged


# ---------------------------------------------------------- 7c v3 freeze (real-replay-v3)

V3 = SCENARIOS / "midterms_2026_real_v3.yaml"
V3_GOVS = ["TX", "OH", "GA", "PA", "AZ", "NV", "IA", "WI", "MI", "FL"]
V3_BUDGET = {
    "per_day": 32_000_000,
    "max_llm_calls_per_day": 2000,
    "max_llm_calls_per_run": 2200,
    "max_tokens_per_run": 42_000_000,
}


def test_v3_scenario_differs_from_v2_2_only_where_marked() -> None:
    assert "Status: FROZEN for run real-replay-v3" in V3.read_text(encoding="utf-8")
    v22, v3 = _yaml(V22), _yaml(V3)
    assert v3.pop("dataset") == "data/recorded/midterms_2026_real_v3"
    v22.pop("dataset")
    assert "ten governor races" in v3.pop("question")
    v22.pop("question")
    govs = [f"GOV_{g}_D" for g in V3_GOVS]
    assert v3.pop("drivers") == ["HOUSE_D", "SENATE_D", *govs]
    v22.pop("drivers")
    labels = v3.pop("driver_labels")
    assert {k: labels.pop(k) for k in ("HOUSE_D", "SENATE_D")} == v22.pop("driver_labels")
    assert sorted(labels) == sorted(govs)
    scopes, evidence = v3.pop("driver_scopes"), v3.pop("evidence_contracts")
    assert sorted(scopes) == sorted(govs)
    assert {k: v3["budget"].pop(k) for k in V3_BUDGET} == V3_BUDGET
    for k in V3_BUDGET:
        v22["budget"].pop(k)
    assert v22 == v3
    # the pair list: 18 pairs, Nevada none, every fact non-empty
    pairs = [(g, t) for g, sc in scopes.items() for t in sc["targets"]]
    assert len(pairs) == 18 and scopes["GOV_NV_D"]["targets"] == {}
    assert all(f.strip() for sc in scopes.values() for f in sc["targets"].values())
    # the evidence contracts are reference contracts of the v3 mapping
    from harness.data.recorded.config import load_contracts

    roles = {
        c.contract_id: c.role
        for c in load_contracts(SCENARIOS / "midterms_2026_real_v3.contracts.yaml").contracts
    }
    assert evidence and all(roles[c] == "reference" for c in evidence)
    assert all(roles[g] == "driver" for g in govs)


def test_v3_scenario_loads_with_every_setting_written_out() -> None:
    from harness.core.models import Budget, TriggerRules
    from harness.core.scenario_config import AnalysisSettings, ResearchSettings, VerifySettings

    cfg = load_scenario(V3, created_at=T0)
    raw = _yaml(V3)
    for name, model in {
        "trigger_rules": TriggerRules,
        "budget": Budget,
        "research": ResearchSettings,
        "analysis": AnalysisSettings,
        "verify": VerifySettings,
    }.items():
        assert not set(model.model_fields) - set(raw[name]) - {"venue_of_record"}, name
    assert cfg.target_tickers == load_scenario(V22, created_at=T0).target_tickers
    r = cfg.research
    assert r.exposure_widen_sd and r.commit_to_views and r.stance_doc_coverage
    assert set(cfg.driver_scopes) == {f"GOV_{g}_D" for g in V3_GOVS}
    # negative controls are in no scope (they have no state-level exposure of this kind)
    for t in ("PG", "KO", "PEP", "MCD"):
        assert not any(t in sc.targets for sc in cfg.driver_scopes.values())
