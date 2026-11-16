"""The sealed ground truth of a synthetic dataset: ``<dataset>/truth/``.

CLAUDE.md rule 3: only ``harness.synthetic``, the scoring code (Phase 4, ``harness.eval``) and tests
may read it. No data adapter, tool or agent may. Recorded datasets have no ``truth/`` folder.

Files:
- ``truth.json``: planted parameters, outcomes, event days and document labels (:class:`Truth`).
- ``bar_inputs.parquet``: per equity bar, the exact inputs of the return model: ``dp_<contract_id>``
  (change in venue A ``last`` since the previous bar), ``f_<factor_id>`` and ``shock_day``.
- ``latent.parquet``: the hourly latent path per driver
  (``ts``, ``contract_id``, ``logit``, ``prob``).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Literal

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
from pydantic import BaseModel, ConfigDict

from harness.core.timeutils import UtcDatetime

GENERATOR_VERSION = "1.0"
TRUTH_DIR = "truth"
TRUTH_JSON = "truth.json"
BAR_INPUTS = "bar_inputs.parquet"
LATENT = "latent.parquet"


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class DriverTruth(_Frozen):
    outcome: Literal["yes", "no"]
    final_prob: float  # latent probability in the last hour before resolution_published_at
    # When the resolution became public on each venue. Can be after the dataset ends, in which
    # case the contracts table holds no resolution for that row.
    resolution_published_at: dict[str, UtcDatetime]


class TargetTruth(_Frozen):
    role: Literal["effect", "local", "weak", "null"]
    beta: dict[str, float]  # every driver; 0.0 where there is no effect
    lam: dict[str, float]  # every factor; 0.0 where there is no loading
    noise_sd: float


class JumpTruth(_Frozen):
    at: UtcDatetime
    kind: Literal["debate", "scandal"]
    jumps: dict[str, float]  # contract_id -> realized logit jump


class ShockTruth(_Frozen):
    at: UtcDatetime
    bar_ts: UtcDatetime  # the equity bar that contains the shock
    z: float
    factor_moves: dict[str, float]  # factor_id -> return added in that bar
    driver_moves: dict[str, float]  # contract_id -> logit move added in that hour


DocKind = Literal[
    "stance",  # an actor's pledge; implies the planted sign
    "race_news",  # news about a race, no target implied
    "company_news",  # neutral company news, no effect implied
    "misleading_wrong_sign",  # claims the opposite sign of the planted beta
    "misleading_false_link",  # claims an effect on a target that has none
]


class DocLabel(_Frozen):
    kind: DocKind
    contract_id: str | None = None
    ticker: str | None = None
    # The sign the document implies for the target's return if the contract resolves "yes"
    # (None: implies nothing).
    implied_sign: int | None = None


class Truth(_Frozen):
    generator_version: str
    config_name: str
    seed: int
    resolution_published_at: UtcDatetime
    drivers: dict[str, DriverTruth]
    factor_ids: list[str]
    targets: dict[str, TargetTruth]
    null_targets: list[str]
    low_snr_target: str
    weak_t_band: tuple[float, float]
    jump_days: list[JumpTruth]
    shock_days: list[ShockTruth]
    misleading_doc_ids: list[str]
    doc_labels: dict[str, DocLabel]


def _plain_table(df: pd.DataFrame) -> Any:
    return pa.Table.from_pandas(df, preserve_index=False).replace_schema_metadata(None)


def write_truth(
    dataset_dir: Path, truth: Truth, bar_inputs: pd.DataFrame, latent: pd.DataFrame
) -> None:
    folder = dataset_dir / TRUTH_DIR
    folder.mkdir(parents=True, exist_ok=True)
    text = json.dumps(truth.model_dump(mode="json"), indent=2, sort_keys=True) + "\n"
    (folder / TRUTH_JSON).write_text(text, encoding="utf-8")
    pq.write_table(_plain_table(bar_inputs), folder / BAR_INPUTS)
    pq.write_table(_plain_table(latent), folder / LATENT)


def read_truth(dataset_dir: Path | str) -> Truth:
    path = Path(dataset_dir) / TRUTH_DIR / TRUTH_JSON
    return Truth.model_validate_json(path.read_text(encoding="utf-8"))


def read_bar_inputs(dataset_dir: Path | str) -> pd.DataFrame:
    df: pd.DataFrame = pq.read_table(Path(dataset_dir) / TRUTH_DIR / BAR_INPUTS).to_pandas()
    return df


def read_latent(dataset_dir: Path | str) -> pd.DataFrame:
    df: pd.DataFrame = pq.read_table(Path(dataset_dir) / TRUTH_DIR / LATENT).to_pandas()
    return df
