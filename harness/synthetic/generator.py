"""``generate(config, out_dir)``: write one synthetic dataset in canonical format (phase-1.md §1c).

Deterministic given ``config`` (including ``config.seed``): the same config always produces
byte-identical files. Each part of the dataset draws from its own random stream (spawned from the
seed in a fixed order), so changing, say, the text corpus does not change any price.

Writes the canonical tables and ``manifest.json`` through :mod:`harness.data.schema`, and the sealed
ground truth through :mod:`harness.synthetic.truth`.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from harness.data.schema import DATASET_SCHEMA_VERSION, Manifest, write_manifest, write_table
from harness.synthetic.config import SyntheticConfig
from harness.synthetic.markets import hour_index, simulate_markets
from harness.synthetic.prices import (
    bar_times,
    factor_table,
    shock_bar_index,
    simulate_bars,
    simulate_factors,
)
from harness.synthetic.truth import (
    GENERATOR_VERSION,
    DriverTruth,
    JumpTruth,
    ShockTruth,
    TargetTruth,
    Truth,
    write_truth,
)

# Order matters: appending a stream keeps every existing stream unchanged.
_STREAMS = ("latent", "venues", "outcomes", "shocks", "factors", "targets", "corpus")
SHOCK_Z_MIN, SHOCK_Z_MAX = 2.5, 3.5


def _streams(seed: int) -> dict[str, np.random.Generator]:
    children = np.random.SeedSequence(seed).spawn(len(_STREAMS))
    return {name: np.random.default_rng(s) for name, s in zip(_STREAMS, children, strict=True)}


def generate(config: SyntheticConfig, out_dir: Path | str) -> None:
    """Write the dataset for ``config`` into ``out_dir``, which must be missing or empty."""
    out = Path(out_dir)
    if out.exists() and any(out.iterdir()):
        raise FileExistsError(f"output folder is not empty: {out}")
    out.mkdir(parents=True, exist_ok=True)
    rng = _streams(config.seed)

    hours = pd.date_range(config.start, config.end, freq="h")
    bars = bar_times(config)

    # --- confounding macro shocks: one z per shock moves factors and drivers together
    shocks, shock_hours, shock_bars = [], {}, {}
    for s in config.shock_days:
        z = float(
            rng["shocks"].choice([-1.0, 1.0]) * rng["shocks"].uniform(SHOCK_Z_MIN, SHOCK_Z_MAX)
        )
        f_moves = {k: v * z for k, v in s.factor_size.items()}
        d_moves = {k: v * z for k, v in s.driver_size.items()}
        b = shock_bar_index(bars, s.at)
        shock_hours[hour_index(hours, s.at)] = d_moves
        shock_bars[b] = f_moves
        shocks.append(
            ShockTruth(at=s.at, bar_ts=bars[b], z=z, factor_moves=f_moves, driver_moves=d_moves)
        )

    m = simulate_markets(config, rng["latent"], rng["venues"], rng["outcomes"], shock_hours)

    # --- Δp per bar from venue A ``last`` as published (as-of the bar close)
    bar_ts = pd.DatetimeIndex(pd.to_datetime(bars, utc=True))
    driver_ids = [d.contract_id for d in config.drivers]
    dp = np.zeros((len(bars), len(driver_ids)))
    for k, d in enumerate(config.drivers):
        venue_a = d.venues[0]
        public = m.published[d.contract_id][venue_a.venue]
        last_quote_hour = int(hours.searchsorted(pd.Timestamp(public), side="left")) - 1
        idx = np.minimum(hours.searchsorted(bar_ts, side="right") - 1, last_quote_hour)
        prev = np.concatenate([[0], idx[:-1]])
        series = m.venue_a_last[d.contract_id]
        dp[:, k] = series[idx] - series[prev]

    factors = simulate_factors(config, len(bars), rng["factors"], shock_bars)
    bar_df = simulate_bars(config, bars, dp, factors, rng["targets"])

    # --- canonical tables
    write_table(out, "contracts", m.contracts)
    write_table(out, "quotes", m.quotes)
    write_table(out, "bars", bar_df)
    write_table(out, "factors", factor_table(config, bars, factors))
    write_table(out, "entities", _empty_entities())
    write_table(out, "documents", _empty_documents())
    write_manifest(
        out,
        Manifest(
            dataset_id=config.name,
            schema_version=DATASET_SCHEMA_VERSION,
            source="synthetic",
            # ASSUMPTION: created_at is the end of the timeline, not the wall clock, so output is
            # byte-identical across runs (docs/decisions.md).
            created_at=config.end,
            coverage_start=config.start,
            coverage_end=config.end,
            producer="harness.synthetic",
            producer_version=GENERATOR_VERSION,
            seed=config.seed,
        ),
    )

    # --- sealed truth
    shock_days = {s.bar_ts.date() for s in shocks}
    bar_inputs = pd.DataFrame({"ts": bar_ts.astype("datetime64[us, UTC]")})
    for k, cid in enumerate(driver_ids):
        bar_inputs[f"dp_{cid}"] = dp[:, k]
    for k, f in enumerate(config.factors):
        bar_inputs[f"f_{f.factor_id}"] = factors[:, k]
    bar_inputs["shock_day"] = [t.date() in shock_days for t in bars]
    latent = pd.concat(
        [
            pd.DataFrame(
                {
                    "ts": hours.astype("datetime64[us, UTC]"),
                    "contract_id": cid,
                    "logit": x,
                    "prob": 1.0 / (1.0 + np.exp(-x)),
                }
            )
            for cid, x in m.latent.items()
        ],
        ignore_index=True,
    )
    truth = Truth(
        generator_version=GENERATOR_VERSION,
        config_name=config.name,
        seed=config.seed,
        resolution_published_at=config.resolution_published_at,
        drivers={
            cid: DriverTruth(
                outcome="yes" if m.outcomes[cid] == "yes" else "no",
                final_prob=m.final_probs[cid],
                resolution_published_at=m.published[cid],
            )
            for cid in driver_ids
        },
        factor_ids=[f.factor_id for f in config.factors],
        targets={
            t.ticker: TargetTruth(
                role=t.role,
                beta={d: t.beta.get(d, 0.0) for d in driver_ids},
                lam={f.factor_id: t.lam.get(f.factor_id, 0.0) for f in config.factors},
                noise_sd=t.noise_sd,
            )
            for t in config.targets
        },
        null_targets=[t.ticker for t in config.targets if t.role == "null"],
        low_snr_target=next(t.ticker for t in config.targets if t.role == "weak"),
        weak_t_band=config.weak_t_band,
        jump_days=[
            JumpTruth(at=j.at, kind=j.kind, jumps=realized)
            for j, realized in zip(config.jump_days, m.jumps, strict=True)
        ],
        shock_days=shocks,
        misleading_doc_ids=[],
        doc_labels={},
    )
    write_truth(out, truth, bar_inputs, latent)


def _empty_entities() -> pd.DataFrame:
    return pd.DataFrame(
        {c: pd.Series(dtype=object) for c in ("entity_id", "kind", "name", "attributes_json")}
    )


def _empty_documents() -> pd.DataFrame:
    df = pd.DataFrame(
        {
            c: pd.Series(dtype=object)
            for c in ("doc_id", "source_type", "source_url", "actor_ids", "title", "text")
        }
    )
    df["published_at"] = pd.Series(dtype="datetime64[us, UTC]")
    return df
