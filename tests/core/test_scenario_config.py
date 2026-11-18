"""Scenario YAML files load into a validated ``Scenario`` (phase-2.md §2a)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path

import pytest

from harness.core.scenario_config import ScenarioConfigError, load_scenario
from harness.synthetic.configs import MIDTERMS_V1

REPO_ROOT = Path(__file__).resolve().parents[2]
SYNTHETIC = REPO_ROOT / "scenarios" / "midterms_2026_synthetic.yaml"
DISCOVERY = REPO_ROOT / "scenarios" / "midterms_2026_discovery.yaml"
T0 = datetime(2026, 10, 15, tzinfo=UTC)

MINIMAL = """\
id: scn_example
question: If X happens, what happens to Y?
dataset: data/example
drivers: [C1, C2]
targets: [AAA]
"""


def write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "scenario.yaml"
    path.write_text(text)
    return path


# ------------------------------------------------------------------ the committed scenarios


def test_synthetic_scenario_loads() -> None:
    cfg = load_scenario(SYNTHETIC, created_at=T0)
    sc = cfg.scenario
    assert sc.id == "scn_midterms_2026_synthetic"
    assert sc.version == 1 and sc.created_at == T0
    assert "the XX governorship" in sc.question
    assert cfg.dataset == Path("data/synthetic/midterms_v1")
    assert cfg.driver_contract_ids == ("HOUSE_D", "SENATE_D", "GOV_XX")
    assert sc.driver_market_ids == ["mkt_HOUSE_D", "mkt_SENATE_D", "mkt_GOV_XX"]
    assert len(cfg.target_tickers) == 8
    assert sc.target_ids == [f"tgt_{t}" for t in cfg.target_tickers]


def test_synthetic_scenario_matches_the_generator_config() -> None:
    """The scenario names exactly the drivers and tickers that `make synth` generates."""
    cfg = load_scenario(SYNTHETIC, created_at=T0)
    assert list(cfg.driver_contract_ids) == [d.contract_id for d in MIDTERMS_V1.drivers]
    assert list(cfg.target_tickers) == [t.ticker for t in MIDTERMS_V1.targets]


def test_synthetic_scenario_budget_and_trigger_rules() -> None:
    sc = load_scenario(SYNTHETIC, created_at=T0).scenario
    assert sc.budget.max_llm_calls_per_run > 0
    assert sc.budget.max_tokens_per_run > 0
    assert sc.budget.max_steps_per_role > 0
    assert sc.trigger_rules.window == timedelta(hours=1)
    assert sc.trigger_rules.debounce == timedelta(minutes=30)


def test_discovery_scenario_has_same_drivers_and_no_targets() -> None:
    synth = load_scenario(SYNTHETIC, created_at=T0)
    disc = load_scenario(DISCOVERY, created_at=T0)
    assert disc.scenario.id == "scn_midterms_2026_discovery"
    assert disc.driver_contract_ids == synth.driver_contract_ids
    assert disc.scenario.driver_market_ids == synth.scenario.driver_market_ids
    assert disc.target_tickers == ()
    assert disc.scenario.target_ids == []
    assert disc.dataset == synth.dataset


def test_config_hash_is_sha256_of_the_file() -> None:
    cfg = load_scenario(SYNTHETIC, created_at=T0)
    assert cfg.source_path == SYNTHETIC
    assert cfg.config_hash == sha256(SYNTHETIC.read_bytes()).hexdigest()


# ------------------------------------------------------------------ loader rules


def test_minimal_file_uses_model_defaults(tmp_path: Path) -> None:
    cfg = load_scenario(write(tmp_path, MINIMAL), created_at=T0)
    assert cfg.scenario.budget.per_event == 50_000
    assert cfg.scenario.trigger_rules.min_move_pts == 5.0
    assert cfg.scenario.domain_tags == []


def test_same_file_gives_same_scenario(tmp_path: Path) -> None:
    path = write(tmp_path, MINIMAL)
    assert load_scenario(path, created_at=T0) == load_scenario(path, created_at=T0)


def test_created_at_must_be_aware(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="naive"):
        load_scenario(write(tmp_path, MINIMAL), created_at=datetime(2026, 10, 15))


@pytest.mark.parametrize(
    ("text", "match"),
    [
        (MINIMAL + "surprise: 1\n", "surprise"),
        (MINIMAL.replace("question: If X happens, what happens to Y?\n", ""), "question"),
        (MINIMAL.replace("question: If X happens, what happens to Y?", "question: '  '"), "empty"),
        (MINIMAL.replace("drivers: [C1, C2]", "drivers: []"), "drivers"),
        (MINIMAL.replace("drivers: [C1, C2]", "drivers: [C1, C1]"), "duplicate"),
        (MINIMAL.replace("targets: [AAA]", "targets: [AAA, AAA]"), "duplicate"),
        (MINIMAL.replace("targets: [AAA]", "targets: ['A B']"), "whitespace"),
        (MINIMAL.replace("id: scn_example", "id: example"), "prefix"),
        (MINIMAL + "budget: {per_event: 0}\n", "per_event"),
        (MINIMAL + "budget: {max_steps_per_role: '5'}\n", "max_steps_per_role"),
        (MINIMAL + "budget: {surprise: 5}\n", "surprise"),
        (MINIMAL + "trigger_rules: {window: 1:00:00}\n", "window"),  # YAML reads 3600
        (MINIMAL + "trigger_rules: {window: PT0S}\n", "window"),
        (MINIMAL + "starts: 2026-10-01T12:00:00\n", "timestamp"),  # unquoted -> naive datetime
        (MINIMAL + "id: scn_again\n", "duplicate key"),
        ("- just\n- a list\n", "mapping"),
        ("", "mapping"),
        ("id: [unclosed\n", "YAML"),
    ],
)
def test_bad_files_are_rejected(tmp_path: Path, text: str, match: str) -> None:
    with pytest.raises(ScenarioConfigError, match=match):
        load_scenario(write(tmp_path, text), created_at=T0)


def test_error_names_the_file(tmp_path: Path) -> None:
    path = write(tmp_path, MINIMAL + "surprise: 1\n")
    with pytest.raises(ScenarioConfigError, match="scenario.yaml"):
        load_scenario(path, created_at=T0)


def test_iso_duration_strings_are_accepted(tmp_path: Path) -> None:
    text = MINIMAL + "trigger_rules: {window: PT2H, debounce: PT15M, min_move_pts: 3}\n"
    rules = load_scenario(write(tmp_path, text), created_at=T0).scenario.trigger_rules
    assert rules.window == timedelta(hours=2)
    assert rules.debounce == timedelta(minutes=15)
    assert rules.min_move_pts == 3.0


# ------------------------------------------------------------------ research settings


def test_research_settings_defaults(tmp_path: Path) -> None:
    research = load_scenario(write(tmp_path, MINIMAL), created_at=T0).research
    assert research.analyst_group_size == 4
    assert research.min_target_score == 0.5
    assert research.horizon_days == 1.0
    assert research.venue_of_record is None


def test_research_settings_from_file(tmp_path: Path) -> None:
    text = MINIMAL + (
        "research:\n  analyst_group_size: 2\n  min_target_score: 0.7\n"
        "  horizon_days: 5\n  venue_of_record: VENUE_B\n"
    )
    research = load_scenario(write(tmp_path, text), created_at=T0).research
    assert (research.analyst_group_size, research.min_target_score) == (2, 0.7)
    assert (research.horizon_days, research.venue_of_record) == (5.0, "VENUE_B")


@pytest.mark.parametrize(
    "body",
    [
        "{analyst_group_size: 0}",
        "{min_target_score: 1.5}",
        "{horizon_days: 0}",
        "{venue_of_record: ' '}",
        "{surprise: 1}",
    ],
)
def test_bad_research_settings_are_rejected(tmp_path: Path, body: str) -> None:
    with pytest.raises(ScenarioConfigError):
        load_scenario(write(tmp_path, MINIMAL + f"research: {body}\n"), created_at=T0)


def test_committed_scenarios_spell_out_research_settings() -> None:
    for path in (SYNTHETIC, DISCOVERY):
        assert "research:" in path.read_text()
        assert load_scenario(path, created_at=T0).research.analyst_group_size == 4


def test_research_settings_for_token_growth(tmp_path: Path) -> None:
    research = load_scenario(write(tmp_path, MINIMAL), created_at=T0).research
    assert research.keep_recent_results == 3
    shares = research.role_token_shares
    assert (shares.planner, shares.stance_researcher, shares.impact_analyst, shares.reporter) == (
        0.05,
        0.35,
        0.40,  # 0.50 until phase 4d moved 0.10 to the verifier roles
        0.05,
    )


@pytest.mark.parametrize(
    "body",
    [
        "{keep_recent_results: 0}",
        "{role_token_shares: {planner: 0.5, stance_researcher: 0.5, impact_analyst: 0.5}}",
        "{role_token_shares: {planner: 0}}",
    ],
)
def test_bad_token_growth_settings_are_rejected(tmp_path: Path, body: str) -> None:
    with pytest.raises(ScenarioConfigError):
        load_scenario(write(tmp_path, MINIMAL + f"research: {body}\n"), created_at=T0)


# ------------------------------------------------------------------ analysis settings (phase 4a)


def test_analysis_settings_defaults(tmp_path: Path) -> None:
    from harness.core.scenario_config import AnalysisSettings

    cfg = load_scenario(write(tmp_path, MINIMAL), created_at=T0)
    assert cfg.analysis == AnalysisSettings()
    a = cfg.analysis
    assert a.factor_ids == [] and a.confound_factor_sd == 3.0 and a.placebo_windows == 1000
    assert a.bootstrap_draws == 1000 and a.event_estimation_bars == 70
    assert a.event_window_bars == 3 and a.hac_lags is None


def test_analysis_settings_from_file(tmp_path: Path) -> None:
    body = "analysis:\n  factor_ids: [MKT, RATES]\n  confound_factor_sd: 4.0\n  hac_lags: 2\n"
    cfg = load_scenario(write(tmp_path, MINIMAL + body), created_at=T0)
    assert cfg.analysis.factor_ids == ["MKT", "RATES"]
    assert cfg.analysis.confound_factor_sd == 4.0 and cfg.analysis.hac_lags == 2


@pytest.mark.parametrize(
    "body",
    ["{surprise: 1}", "{confound_factor_sd: 0}", "{placebo_windows: 5}", "{factor_ids: ['']}"],
)
def test_bad_analysis_settings_are_rejected(tmp_path: Path, body: str) -> None:
    with pytest.raises(ScenarioConfigError):
        load_scenario(write(tmp_path, MINIMAL + f"analysis: {body}\n"), created_at=T0)


def test_aggregation_settings_defaults_and_file(tmp_path: Path) -> None:
    from harness.core.scenario_config import AnalysisSettings

    a = AnalysisSettings()
    assert a.aggregation == "simple" and a.mc_draws == 20_000
    assert a.band_fallback_spread == 0.10 and a.neutral_prior_sd == 0.10
    assert a.min_prior_sd == 0.02 and a.copula_lookback_days == 60 and a.copula_min_obs == 48
    body = "analysis:\n  aggregation: bayesian\n  min_prior_sd: null\n  mc_draws: 5000\n"
    cfg = load_scenario(write(tmp_path, MINIMAL + body), created_at=T0)
    assert cfg.analysis.aggregation == "bayesian" and cfg.analysis.min_prior_sd is None
    assert cfg.analysis.mc_draws == 5000


@pytest.mark.parametrize(
    "body",
    [
        "{aggregation: fancy}",
        "{mc_draws: 10}",
        "{neutral_prior_sd: 0}",
        "{band_fallback_spread: 2}",
    ],
)
def test_bad_aggregation_settings_are_rejected(tmp_path: Path, body: str) -> None:
    with pytest.raises(ScenarioConfigError):
        load_scenario(write(tmp_path, MINIMAL + f"analysis: {body}\n"), created_at=T0)


def test_the_committed_midterms_scenarios_use_bayesian_aggregation() -> None:
    for path in (SYNTHETIC, DISCOVERY):
        assert load_scenario(path, created_at=T0).analysis.aggregation == "bayesian", path


def test_committed_scenarios_name_their_factor_controls() -> None:
    for path in (SYNTHETIC, DISCOVERY):
        cfg = load_scenario(path, created_at=T0)
        assert cfg.analysis.factor_ids, path
    fixtures = REPO_ROOT / "tests" / "fixtures" / "scenarios"
    for path in sorted(fixtures.glob("*.yaml")):
        assert load_scenario(path, created_at=T0).analysis.factor_ids == [
            "MKT",
            "SECTOR_ENERGY",
            "SECTOR_UTIL",
            "RATES",
        ], path


# ------------------------------------------------------------------ verify settings (phase 4d)


def test_verify_settings_defaults_and_file(tmp_path: Path) -> None:
    from harness.core.scenario_config import VerifySettings

    v = VerifySettings()
    assert v.enabled is False and v.verify_threshold == 0.25
    assert v.double_estimate_min_change == 1.0 and v.double_estimate_sample_rate == 0.2
    assert v.double_estimate_threshold == 2.0 and v.min_independent_sources == 2
    assert v.max_revisions == 2 and v.escalate_change == 3.0 and v.high_confidence == 0.8
    assert v.same_gate_failures == 3
    cfg = load_scenario(write(tmp_path, MINIMAL), created_at=T0)
    assert cfg.verify == VerifySettings()
    body = "verify:\n  enabled: true\n  max_revisions: 1\n  double_estimate_sample_rate: 0.5\n"
    cfg = load_scenario(write(tmp_path, MINIMAL + body), created_at=T0)
    assert cfg.verify.enabled and cfg.verify.max_revisions == 1
    assert cfg.verify.double_estimate_sample_rate == 0.5


@pytest.mark.parametrize(
    "body",
    [
        "{surprise: 1}",
        "{double_estimate_sample_rate: 1.5}",
        "{same_gate_failures: 1}",
        "{max_revisions: -1}",
    ],
)
def test_bad_verify_settings_are_rejected(tmp_path: Path, body: str) -> None:
    with pytest.raises(ScenarioConfigError):
        load_scenario(write(tmp_path, MINIMAL + f"verify: {body}\n"), created_at=T0)


def test_the_committed_midterms_scenarios_turn_verification_on() -> None:
    for path in (SYNTHETIC, DISCOVERY):
        cfg = load_scenario(path, created_at=T0)
        assert cfg.verify.enabled, path
        assert cfg.research.role_token_shares.verifier == 0.10


def test_driver_labels_must_name_drivers_and_both_outcomes(tmp_path: Path) -> None:
    base = "id: scn_x\nquestion: q?\ndataset: data/x\ndrivers: [A, B]\n"
    at = datetime(2026, 1, 1, tzinfo=UTC)
    ok = load_scenario(
        write(tmp_path, base + "driver_labels:\n  A: {yes_label: A wins, no_label: A loses}\n"),
        created_at=at,
    )
    assert ok.driver_labels["A"].yes_label == "A wins" and "B" not in ok.driver_labels
    assert load_scenario(write(tmp_path, base), created_at=at).driver_labels == {}
    for bad in (
        "driver_labels:\n  C: {yes_label: c, no_label: d}\n",  # not a driver
        "driver_labels:\n  A: {yes_label: a}\n",  # both outcomes
        "driver_labels:\n  A: {yes_label: a, no_label: ''}\n",
    ):
        with pytest.raises(ScenarioConfigError):
            load_scenario(write(tmp_path, base + bad), created_at=at)
