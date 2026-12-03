"""Validation of the generator config (phase-1.md §1c)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from pydantic import ValidationError

from harness.synthetic.config import SyntheticConfig, with_seed
from harness.synthetic.configs import CONFIGS, MIDTERMS_V1, MINI


def _with(config: SyntheticConfig, **changes: Any) -> SyntheticConfig:
    return SyntheticConfig.model_validate({**dict(config), **changes})


def test_named_configs() -> None:
    assert set(CONFIGS) == {"midterms_v1", "mini", "midterms_v1_decoy"}  # decoy: 7c v2 A/B
    assert CONFIGS["midterms_v1"] is MIDTERMS_V1 and CONFIGS["mini"] is MINI


def test_default_config_matches_the_spec() -> None:
    c = MIDTERMS_V1
    assert c.start == datetime(2026, 6, 1, tzinfo=UTC)
    assert c.end.date().isoformat() == "2026-11-04"
    assert c.election_day.isoformat() == "2026-11-03"
    assert c.resolution_published_at == datetime(2026, 11, 4, 6, tzinfo=UTC)
    assert [d.contract_id for d in c.drivers] == ["HOUSE_D", "SENATE_D", "GOV_XX"]
    assert [f.factor_id for f in c.factors] == [
        "MKT",
        "SECTOR_ENERGY",
        "SECTOR_DEFENSE",
        "SECTOR_UTIL",
        "RATES",
        "VOL",
    ]
    roles = {t.ticker: t.role for t in c.targets}
    assert roles == {
        "SYN_ENRG": "effect",
        "SYN_DEFN": "effect",
        "SYN_HLTH": "effect",
        "SYN_XXUT": "local",
        "SYN_WEAK": "weak",
        "SYN_NUL1": "null",
        "SYN_NUL2": "null",
        "SYN_NUL3": "null",
    }
    kinds = sorted(j.kind for j in c.jump_days)
    assert kinds == ["debate"] * 3 + ["scandal"] * 2
    assert len(c.shock_days) == 4
    assert c.n_background_docs + c.n_cluster_docs * len(c.jump_days) + c.n_misleading_docs >= 150
    assert c.n_misleading_docs == 10


def test_planted_signs() -> None:
    beta = {t.ticker: t.beta for t in MIDTERMS_V1.targets}
    assert beta["SYN_ENRG"]["SENATE_D"] < 0 and beta["SYN_ENRG"]["HOUSE_D"] < 0
    assert beta["SYN_DEFN"]["HOUSE_D"] < 0
    assert beta["SYN_HLTH"]["SENATE_D"] > 0
    assert set(beta["SYN_XXUT"]) == {"GOV_XX"} and beta["SYN_XXUT"]["GOV_XX"] != 0
    assert 0 < abs(beta["SYN_WEAK"]["HOUSE_D"]) < min(abs(beta["SYN_DEFN"]["HOUSE_D"]), 0.06)
    for t in ("SYN_NUL1", "SYN_NUL2", "SYN_NUL3"):
        assert not any(beta[t].values())


def test_house_and_senate_correlated_governor_independent() -> None:
    corr = MIDTERMS_V1.driver_corr
    assert corr[0][1] == pytest.approx(0.6)
    assert corr[0][2] == corr[1][2] == 0.0


def test_with_seed() -> None:
    other = with_seed(MINI, 99)
    assert other.seed == 99 and MINI.seed != 99
    assert other.model_dump(exclude={"seed"}) == MINI.model_dump(exclude={"seed"})
    with pytest.raises(ValueError, match="seed"):
        with_seed(MINI, -1)


def test_unknown_beta_key_rejected() -> None:
    bad = MINI.targets[0].model_copy(update={"beta": {"NOPE": 0.1}})
    with pytest.raises(ValidationError, match="unknown ids"):
        _with(MINI, targets=[bad, *MINI.targets[1:]])


def test_null_target_with_beta_rejected() -> None:
    null = next(t for t in MINI.targets if t.role == "null")
    bad = null.model_copy(update={"beta": {"HOUSE_D": 0.01}})
    with pytest.raises(ValidationError, match="null target"):
        _with(MINI, targets=[bad])


def test_bad_correlation_rejected() -> None:
    with pytest.raises(ValidationError, match="positive definite"):
        _with(MINI, driver_corr=[[1.0, 0.99, 0.99], [0.99, 1.0, -0.99], [0.99, -0.99, 1.0]])
    with pytest.raises(ValidationError, match="3x3"):
        _with(MINI, driver_corr=[[1.0]])


def test_shock_outside_equity_hours_rejected() -> None:
    shock = MINI.shock_days[0].model_copy(update={"at": datetime(2026, 11, 3, 2, tzinfo=UTC)})
    with pytest.raises(ValidationError, match="equity hours"):
        _with(MINI, shock_days=[shock])


def test_jump_outside_timeline_rejected() -> None:
    jump = MINI.jump_days[0].model_copy(update={"at": MINI.end + timedelta(hours=1)})
    with pytest.raises(ValidationError, match="outside the timeline"):
        _with(MINI, jump_days=[jump])


def test_naive_datetime_rejected() -> None:
    with pytest.raises(ValidationError, match="naive"):
        _with(MINI, start=datetime(2026, 11, 2))


def test_actor_race_must_exist() -> None:
    bad = MINI.actors[0].model_copy(update={"race": "NOPE"})
    with pytest.raises(ValidationError, match="unknown race"):
        _with(MINI, actors=[bad])
