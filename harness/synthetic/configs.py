"""Named generator configs: ``midterms_v1`` (the default dataset) and ``mini`` (the test fixture).

All people, companies and the state "XX" are fictional. Domain words are allowed here (CLAUDE.md).
Planted values are the ground truth that later phases are scored against; changing them changes
the dataset, so regenerate the committed fixture (``--config mini``) after editing ``MINI``.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

from harness.synthetic.config import (
    ActorSpec,
    DriverSpec,
    FactorSpec,
    JumpDay,
    ShockDay,
    SyntheticConfig,
    TargetSpec,
    VenueSpec,
)

VENUE_A = "VENUE_A"
VENUE_B = "VENUE_B"


def _utc(y: int, m: int, d: int, h: int = 0, minute: int = 0) -> datetime:
    return datetime(y, m, d, h, minute, tzinfo=UTC)


def _drivers(gov_b_opens: datetime, gov_lag: timedelta) -> list[DriverSpec]:
    b_lag = timedelta(minutes=90)  # venue B publishes the result later than venue A
    return [
        DriverSpec(
            contract_id="HOUSE_D",
            title="Democrats win the House in 2026",
            outcome_label="Democrats win House",
            race_name="the House",
            start_prob=0.55,
            sigma=0.012,
            venues=(VenueSpec(venue=VENUE_A), VenueSpec(venue=VENUE_B, resolution_lag=b_lag)),
        ),
        DriverSpec(
            contract_id="SENATE_D",
            title="Democrats win the Senate in 2026",
            outcome_label="Democrats win Senate",
            race_name="the Senate",
            start_prob=0.40,
            sigma=0.012,
            venues=(VenueSpec(venue=VENUE_A), VenueSpec(venue=VENUE_B, resolution_lag=b_lag)),
        ),
        DriverSpec(
            contract_id="GOV_XX",
            title="Democrat wins the 2026 XX governor race",
            outcome_label="Democrat wins XX governor",
            race_name="the XX governor's race",
            start_prob=0.50,
            sigma=0.014,
            venues=(
                VenueSpec(venue=VENUE_A, resolution_lag=gov_lag),
                VenueSpec(venue=VENUE_B, opens_at=gov_b_opens, resolution_lag=gov_lag + b_lag),
            ),
        ),
    ]


# House and Senate shocks correlated (rho 0.6); governor independent.
_DRIVER_CORR = [[1.0, 0.6, 0.0], [0.6, 1.0, 0.0], [0.0, 0.0, 1.0]]

_FACTORS = [
    FactorSpec(factor_id="MKT", sd=0.0025),
    FactorSpec(factor_id="SECTOR_ENERGY", sd=0.0030),
    FactorSpec(factor_id="SECTOR_DEFENSE", sd=0.0025),
    FactorSpec(factor_id="SECTOR_UTIL", sd=0.0020),
    FactorSpec(factor_id="RATES", sd=0.0015),
    FactorSpec(factor_id="VOL", sd=0.0200),
]
_FACTOR_CORR = [
    [1.0, 0.5, 0.4, 0.3, 0.2, -0.6],
    [0.5, 1.0, 0.2, 0.2, 0.2, -0.3],
    [0.4, 0.2, 1.0, 0.1, 0.1, -0.2],
    [0.3, 0.2, 0.1, 1.0, -0.3, -0.2],
    [0.2, 0.2, 0.1, -0.3, 1.0, -0.1],
    [-0.6, -0.3, -0.2, -0.2, -0.1, 1.0],
]

_TARGETS = [
    TargetSpec(
        ticker="SYN_ENRG",
        name="Synthetic Petroleum Corp",
        role="effect",
        start_price=82.0,
        noise_sd=0.003,
        beta={"HOUSE_D": -0.06, "SENATE_D": -0.08},
        lam={"MKT": 0.8, "SECTOR_ENERGY": 1.0},
        sector="energy",
        hq_state="TX",
        exposures={"federal_land_production_share": 0.45},
        policy_up="open more federal land to oil and gas drilling",
        policy_down="tighten drilling permits on federal land",
    ),
    TargetSpec(
        ticker="SYN_DEFN",
        name="Synthetic Aerospace & Defense",
        role="effect",
        start_price=145.0,
        noise_sd=0.003,
        beta={"HOUSE_D": -0.07},
        lam={"MKT": 0.7, "SECTOR_DEFENSE": 1.0},
        sector="defense",
        hq_state="VA",
        exposures={"federal_contract_revenue_share": 0.7},
        policy_up="raise the defense procurement budget",
        policy_down="freeze growth in the defense procurement budget",
    ),
    TargetSpec(
        ticker="SYN_HLTH",
        name="Synthetic Health Plans",
        role="effect",
        start_price=310.0,
        noise_sd=0.003,
        beta={"SENATE_D": 0.09},
        lam={"MKT": 0.9},
        sector="health_insurance",
        hq_state="MN",
        exposures={"marketplace_premium_share": 0.35},
        policy_up="extend subsidies for marketplace health coverage",
        policy_down="let marketplace health coverage subsidies expire",
    ),
    TargetSpec(
        ticker="SYN_XXUT",
        name="XX Power & Light",
        role="local",
        start_price=54.0,
        noise_sd=0.003,
        beta={"GOV_XX": -0.08},
        lam={"MKT": 0.4, "SECTOR_UTIL": 1.0, "RATES": -0.5},
        sector="utilities",
        hq_state="XX",
        exposures={"xx_revenue_share": 0.9},
        policy_up="approve the pending XX electricity rate increase",
        policy_down="freeze electricity rates charged by XX utilities",
    ),
    TargetSpec(
        ticker="SYN_WEAK",
        name="Synthetic Building Materials",
        role="weak",
        start_price=38.0,
        noise_sd=0.004,  # heavier than the 0.003 of the other effect targets
        beta={"HOUSE_D": 0.05},  # the smallest planted beta; tuned for oracle |t| ~ 2.3
        lam={"MKT": 1.0},
        sector="materials",
        hq_state="OH",
        exposures={"public_construction_share": 0.15},
        policy_up="fund a new round of regional infrastructure grants",
        policy_down="cancel unspent regional infrastructure grants",
    ),
    TargetSpec(
        ticker="SYN_NUL1",
        name="Synthetic Consumer Brands",
        role="null",
        start_price=61.0,
        noise_sd=0.004,
        lam={"MKT": 1.0},
        sector="consumer_staples",
        hq_state="OH",
    ),
    TargetSpec(
        ticker="SYN_NUL2",
        name="Synthetic Cloud Software",
        role="null",
        start_price=220.0,
        noise_sd=0.005,
        lam={"MKT": 1.2, "VOL": -0.02},
        sector="software",
        hq_state="WA",
    ),
    TargetSpec(
        ticker="SYN_NUL3",
        name="Synthetic Water Services",
        role="null",
        start_price=47.0,
        noise_sd=0.003,
        lam={"MKT": 0.6, "SECTOR_UTIL": 0.5},
        sector="utilities",
        hq_state="AZ",
    ),
]

_ACTORS = [
    ActorSpec(
        entity_id="ACT_HOUSE_D",
        name="Rep. Dana Whitcombe",
        role="House Democratic leader",
        party="D",
        race="HOUSE_D",
    ),
    ActorSpec(
        entity_id="ACT_HOUSE_R",
        name="Rep. Colin Brandvold",
        role="House Republican leader",
        party="R",
        race="HOUSE_D",
    ),
    ActorSpec(
        entity_id="ACT_SENATE_D",
        name="Sen. Maya Okonkwo-Lind",
        role="Senate Democratic leader",
        party="D",
        race="SENATE_D",
    ),
    ActorSpec(
        entity_id="ACT_SENATE_R",
        name="Sen. Grant Halverstrom",
        role="Senate Republican leader",
        party="R",
        race="SENATE_D",
    ),
    ActorSpec(
        entity_id="ACT_GOV_D",
        name="Elena Ruiz-Parkhurst",
        role="Democratic candidate for XX governor",
        party="D",
        race="GOV_XX",
    ),
    ActorSpec(
        entity_id="ACT_GOV_R",
        name="Tom Kesselring",
        role="Republican candidate for XX governor",
        party="R",
        race="GOV_XX",
    ),
]

_DEBATE = {"HOUSE_D": 0.25, "SENATE_D": 0.25, "GOV_XX": 0.35}
_SHOCK_FACTORS = {"MKT": 0.006, "RATES": 0.004}
_SHOCK_DRIVERS = {"HOUSE_D": 0.25}

_MARKET_SETTINGS: dict[str, object] = {
    "driver_corr": _DRIVER_CORR,
    "venue_a_noise_sd": 0.002,
    "venue_b_gap_max": 0.03,
    "venue_b_gap_persistence": 0.995,
    "base_volume": 400.0,
    "liquidity_persistence": 0.98,
    "thin_volume": 20.0,
    "spread_base": 0.01,
    "spread_scale": 0.2,
    "factors": _FACTORS,
    "factor_corr": _FACTOR_CORR,
    "targets": _TARGETS,
    "actors": _ACTORS,
}

MIDTERMS_V1 = SyntheticConfig.model_validate(
    _MARKET_SETTINGS
    | dict(
        name="midterms_v1",
        seed=20261103,
        start=_utc(2026, 6, 1),
        end=_utc(2026, 11, 4, 23),
        resolution_published_at=_utc(2026, 11, 4, 6),
        election_day=date(2026, 11, 3),
        drivers=_drivers(gov_b_opens=_utc(2026, 7, 15), gov_lag=timedelta(0)),
        jump_days=[
            JumpDay(at=_utc(2026, 8, 12, 16), kind="scandal", jump_sd={"SENATE_D": 0.5}),
            JumpDay(at=_utc(2026, 9, 17, 1), kind="debate", jump_sd=_DEBATE),
            JumpDay(at=_utc(2026, 10, 8, 1), kind="debate", jump_sd=_DEBATE),
            JumpDay(at=_utc(2026, 10, 22, 1), kind="debate", jump_sd=_DEBATE),
            JumpDay(at=_utc(2026, 10, 28, 15), kind="scandal", jump_sd={"GOV_XX": 0.6}),
        ],
        shock_days=[
            ShockDay(at=_utc(2026, m, d, h), factor_size=_SHOCK_FACTORS, driver_size=_SHOCK_DRIVERS)
            for m, d, h in ((6, 17, 18), (7, 29, 18), (9, 23, 18), (10, 14, 14))
        ],
        n_background_docs=150,
        n_cluster_docs=8,
        n_misleading_docs=10,
    )
)

_MINI_TICKERS = {"SYN_ENRG", "SYN_XXUT", "SYN_WEAK", "SYN_NUL1"}
_MINI_FACTORS = ["MKT", "SECTOR_ENERGY", "SECTOR_UTIL", "RATES"]


def _mini_settings() -> dict[str, object]:
    idx = [[f.factor_id for f in _FACTORS].index(f) for f in _MINI_FACTORS]
    targets = [
        t.model_copy(update={"lam": {k: v for k, v in t.lam.items() if k in _MINI_FACTORS}})
        for t in _TARGETS
        if t.ticker in _MINI_TICKERS
    ]
    return {
        **_MARKET_SETTINGS,
        "factors": [f for f in _FACTORS if f.factor_id in _MINI_FACTORS],
        "factor_corr": [[_FACTOR_CORR[i][j] for j in idx] for i in idx],
        "targets": targets,
    }


# The committed test fixture: ~3 days, small enough for git, and it exercises the edge cases the
# data-layer tests need: a venue that opens late (GOV_XX on VENUE_B), a resolution published at a
# different time on each venue, a resolution published after the dataset ends (GOV_XX: so it never
# resolves inside the data), a debate jump and a confounding shock.
MINI = SyntheticConfig.model_validate(
    _mini_settings()
    | dict(
        name="mini",
        seed=7,
        start=_utc(2026, 11, 2),
        end=_utc(2026, 11, 4, 21),
        resolution_published_at=_utc(2026, 11, 4, 6),
        election_day=date(2026, 11, 3),
        drivers=_drivers(gov_b_opens=_utc(2026, 11, 3, 18), gov_lag=timedelta(days=2)),
        jump_days=[JumpDay(at=_utc(2026, 11, 3, 1), kind="debate", jump_sd=_DEBATE)],
        shock_days=[
            ShockDay(
                at=_utc(2026, 11, 3, 15), factor_size=_SHOCK_FACTORS, driver_size=_SHOCK_DRIVERS
            )
        ],
        n_background_docs=8,
        n_cluster_docs=2,
        n_misleading_docs=2,
    )
)

# Phase 7c v2 (the synthetic A/B of exposure reasoning): midterms_v1 plus one DECOY null. Its
# sector, factor loadings and exposure attribute copy SYN_ENRG's, so an analyst who reasons from
# "a policy hits this sector" + "this company is in it" would give it a number; its true effect
# is zero. Appended last; midterms_v1 itself is unchanged.
DECOY = TargetSpec(
    ticker="SYN_DRIL",
    name="Synthetic Drilling Services",
    role="null",
    start_price=29.0,
    noise_sd=0.004,
    lam={"MKT": 0.8, "SECTOR_ENERGY": 1.0},
    sector="energy",
    hq_state="OK",
    exposures={"federal_land_production_share": 0.4},
)
MIDTERMS_V1_DECOY = MIDTERMS_V1.model_copy(
    update={"name": "midterms_v1_decoy", "targets": [*_TARGETS, DECOY]}
)
SyntheticConfig.model_validate(MIDTERMS_V1_DECOY.model_dump())  # still a valid config

CONFIGS: dict[str, SyntheticConfig] = {c.name: c for c in (MIDTERMS_V1, MINI, MIDTERMS_V1_DECOY)}
