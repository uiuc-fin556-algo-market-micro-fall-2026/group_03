"""Generated worlds for the attributor's coverage test (imported by bare name).

A test-only generator config (never a ``truth/`` folder): two months of bars, ``SYN_ENRG`` with
a planted beta of -0.08 on ``SENATE_D`` (return per 1.00 change in probability, the generator's
"return per unit dp"), ``SYN_NUL1`` with none, one debate jump and one macro shock.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pandas as pd

from harness.data.filestore import FileStoreAdapter
from harness.quant.align import align_driver_to_bars, probability_series
from harness.synthetic.config import JumpDay, ShockDay, SyntheticConfig
from harness.synthetic.configs import MINI, _drivers
from harness.synthetic.generator import generate

PLANTED = {"SYN_ENRG": -0.08, "SYN_NUL1": 0.0}
FACTORS = ["MKT", "SECTOR_ENERGY", "SECTOR_UTIL", "RATES"]
START = datetime(2026, 6, 2, tzinfo=UTC)
END = datetime(2026, 7, 31, 21, tzinfo=UTC)


def u(*a: int) -> datetime:
    return datetime(*a, tzinfo=UTC)  # type: ignore[misc]


def planted_config(seed: int) -> SyntheticConfig:
    targets = [
        t.model_copy(
            update={
                "beta": {"SENATE_D": PLANTED[t.ticker]} if PLANTED[t.ticker] else {},
                "noise_sd": 0.002,
            }
        )
        if t.ticker in PLANTED
        else t
        for t in MINI.targets
    ]
    drivers = [
        d.model_copy(update={"sigma": 0.02})
        for d in _drivers(gov_b_opens=u(2026, 6, 10), gov_lag=timedelta(days=2))
    ]
    update: dict[str, Any] = {
        "name": f"coverage_{seed}",
        "seed": seed,
        "start": u(2026, 6, 1),
        "end": END,
        "resolution_published_at": u(2026, 7, 31, 6),
        "election_day": date(2026, 7, 30),
        "drivers": drivers,
        "targets": targets,
        "jump_days": [JumpDay(at=u(2026, 6, 24, 1), kind="debate", jump_sd={"SENATE_D": 1.0})],
        "shock_days": [
            ShockDay(
                at=u(2026, 7, 15, 15),
                factor_size={"MKT": 0.03, "RATES": 0.02},
                driver_size={"SENATE_D": 1.2},
            )
        ],
    }
    return SyntheticConfig.model_validate(MINI.model_copy(update=update).model_dump())


@dataclass(frozen=True)
class Series:
    returns: pd.Series
    dp: pd.Series
    factors: pd.DataFrame


def dataset(root: Path, seed: int) -> Path:
    """The generated dataset of ``seed`` under ``root`` (generated on first use)."""
    ds = root / f"cov_{seed}"
    if not ds.exists():
        generate(planted_config(seed), ds)
    return ds


def load(root: Path, seed: int, as_of: datetime = END) -> dict[str, Series]:
    data = FileStoreAdapter(dataset(root, seed))
    quotes = data.markets.get_history(
        "SENATE_D", START - timedelta(days=7), as_of=as_of, venue="VENUE_A"
    )
    prob = probability_series(quotes, venue="VENUE_A")
    f = data.prices.get_factor_returns(FACTORS, START, as_of=as_of)
    wide = f.pivot_table(index="ts", columns="factor_id", values="value_return")
    wide.index = pd.DatetimeIndex(wide.index)
    out = {}
    for ticker in PLANTED:
        bars = data.prices.get_bars(ticker, START, as_of=as_of)
        rets = data.prices.get_returns(ticker, START, as_of=as_of)
        al = align_driver_to_bars(prob, pd.DatetimeIndex(bars["ts"]))
        out[ticker] = Series(
            pd.Series(rets["ret"].to_numpy(), index=pd.DatetimeIndex(rets["ts"])),
            pd.Series(al["dp"].to_numpy(), index=pd.DatetimeIndex(al["ts"])),
            wide[FACTORS],
        )
    return out
