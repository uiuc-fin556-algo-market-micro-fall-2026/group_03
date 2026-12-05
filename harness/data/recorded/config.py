"""The YAML files that drive a recorded build: build config, contract mapping, actors.

All three are validated strictly (unknown keys rejected). Timestamps must be quoted ISO strings with
an explicit UTC offset, so YAML can't turn them into naive datetimes.
"""

from __future__ import annotations

import re
from datetime import datetime, time
from pathlib import Path
from typing import Any, Literal, Self
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from harness.core.timeutils import ensure_utc


class _Strict(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


def _utc_from_text(value: Any) -> datetime:
    if not isinstance(value, str):
        raise ValueError("timestamps must be quoted ISO-8601 strings with a UTC offset")
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise ValueError(f"naive timestamp not allowed: {value!r}")
    return ensure_utc(parsed)


def _hhmm(value: Any) -> time:
    if not isinstance(value, str) or re.fullmatch(r"\d{2}:\d{2}", value) is None:
        raise ValueError(f"expected a quoted 'HH:MM' time, got {value!r}")
    return time.fromisoformat(value)


def _zone(value: str) -> str:
    try:
        ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError(f"unknown time zone {value!r}") from exc
    return value


# ------------------------------------------------------------------ contracts


class ContractSpec(_Strict):
    contract_id: str = Field(min_length=1)
    role: Literal["driver", "reference"]
    ticker: str = Field(min_length=1)
    event_ticker: str = Field(min_length=1)
    title: str = Field(min_length=1)
    outcome_label: str = Field(min_length=1)
    rules_primary: str = Field(min_length=1)
    opens_at: datetime
    close_time: datetime
    # null: the export carries no result (it is kept out of the dataset; scoring reads it elsewhere)
    resolution: Literal["yes", "no"] | None

    _times = field_validator("opens_at", "close_time", mode="before")(_utc_from_text)

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        if self.opens_at >= self.close_time:
            raise ValueError(f"{self.contract_id}: opens_at must be before close_time")
        return self


class ContractsConfig(_Strict):
    venue: str = Field(min_length=1)
    raw_archive: str = Field(min_length=1)  # relative to the working directory
    trades_member: str = Field(min_length=1)  # file name inside the archive
    markets_member: str = Field(min_length=1)
    contracts: list[ContractSpec] = Field(min_length=1)

    @model_validator(mode="after")
    def _unique(self) -> Self:
        for key in ("contract_id", "ticker"):
            values = [getattr(c, key) for c in self.contracts]
            if len(set(values)) != len(values):
                raise ValueError(f"duplicate {key} in contracts")
        return self


# ------------------------------------------------------------------ actors


class TagSource(_Strict):
    file: str = Field(min_length=1)  # inside the news folder
    url_column: str = Field(min_length=1)
    names_column: str = Field(min_length=1)
    # "error": every name in the column must be an actor; "ignore": names that are not actors are
    # skipped (a column that also names people and groups who are not actors)
    unknown_names: Literal["error", "ignore"] = "error"


class ActorSpec(_Strict):
    actor_id: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_]*$")
    name: str = Field(min_length=1)
    attributes: dict[str, Any]
    match: list[str] = Field(default_factory=list)  # empty: [name]
    implies: list[str] = Field(default_factory=list)

    @field_validator("match")
    @classmethod
    def _not_blank(cls, value: list[str]) -> list[str]:
        if any(not m.strip() for m in value):
            raise ValueError("match strings must not be blank")
        return value

    @property
    def match_strings(self) -> list[str]:
        return self.match or [self.name]


class ActorsConfig(_Strict):
    tag_sources: list[TagSource] = Field(default_factory=list)
    actors: list[ActorSpec]

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        ids = [a.actor_id for a in self.actors]
        names = [a.name for a in self.actors]
        if len(set(ids)) != len(ids) or len(set(names)) != len(names):
            raise ValueError("actor ids and names must be unique")
        unknown = sorted({i for a in self.actors for i in a.implies} - set(ids))
        if unknown:
            raise ValueError(f"implies names unknown actors: {unknown}")
        return self


# ------------------------------------------------------------------ build config


class EquityConfig(_Strict):
    archive: str = Field(min_length=1)
    bars_member: str = Field(
        min_length=1
    )  # regular-session 1-minute bars, stamped at the minute's start
    manifest_member: str = Field(min_length=1)
    exchange_tz: str = "America/New_York"
    session_open: time = time(9, 30)
    close_time: time = time(16, 0)  # daily bars are stamped here, exchange time
    entity_attributes: list[str] = Field(
        default_factory=list
    )  # manifest columns copied to entities

    _tz = field_validator("exchange_tz")(_zone)
    _times = field_validator("session_open", "close_time", mode="before")(_hhmm)


class FactorSpec(_Strict):
    factor_id: str = Field(min_length=1)
    symbol: str = Field(min_length=1)
    file: str = Field(min_length=1)  # inside the benchmarks folder
    stamp_time: time  # exchange time of the series' official close

    _time = field_validator("stamp_time", mode="before")(_hhmm)


class DropRow(_Strict):
    symbol: str
    date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    reason: str = Field(min_length=1)


class BenchmarksConfig(_Strict):
    folder: str = Field(min_length=1)
    exchange_tz: str = "America/New_York"
    factors: list[FactorSpec] = Field(min_length=1)
    drop_rows: list[DropRow] = Field(default_factory=list)

    _tz = field_validator("exchange_tz")(_zone)


class TimeShift(_Strict):
    """Move documents later whose row in ``file`` has ``note_contains`` in ``column``."""

    file: str = Field(min_length=1)
    url_column: str = Field(min_length=1)
    column: str = Field(min_length=1)
    note_contains: str = Field(min_length=1)
    hours: float = Field(gt=0)  # later only: a shift may never make a document visible earlier


class TimeCheck(_Strict):
    """Each document must be no earlier than the time in ``column`` of its row in ``file``."""

    file: str = Field(min_length=1)
    url_column: str = Field(min_length=1)
    column: str = Field(min_length=1)


class NewsConfig(_Strict):
    folder: str = Field(min_length=1)
    documents_file: str = Field(min_length=1)
    # More document files in the same format, read after documents_file (doc ids must stay unique).
    extra_documents_files: list[str] = Field(default_factory=list)
    date_only_tz: str  # a date-only time becomes the end of that day in this zone
    time_shifts: list[TimeShift] = Field(default_factory=list)
    time_checks: list[TimeCheck] = Field(default_factory=list)

    _tz = field_validator("date_only_tz")(_zone)


class SumCheck(_Strict):
    """Hourly: the prices of ``sum_of`` should add up to ``equals`` (a contract id, or 1.0)."""

    label: str = Field(min_length=1)
    sum_of: list[str] = Field(min_length=1)
    equals: str | float = 1.0


class DependenceCheck(_Strict):
    """Hourly: a joint contract's price vs the product of its marginals' prices."""

    label: str = Field(min_length=1)
    joint: str = Field(min_length=1)
    marginals: list[str] = Field(min_length=2)


class QualityConfig(_Strict):
    known_gaps: list[str] = Field(default_factory=list)
    sum_checks: list[SumCheck] = Field(default_factory=list)
    dependence_checks: list[DependenceCheck] = Field(default_factory=list)
    jump_pts: float = Field(default=10.0, gt=0)  # a quote-to-quote move this large (points) ...
    revert_pts: float = Field(default=3.0, gt=0)  # ... that comes back within this is flagged
    low_volume_share: float = Field(default=0.1, gt=0, lt=1)  # hour volume < share x median hour
    outlier_mads: float = Field(default=6.0, gt=0)  # daily returns beyond this many robust sds


class KalshiArchive(_Strict):
    archive: str = Field(min_length=1)  # relative to the working directory
    trades_member: str = Field(min_length=1)
    markets_member: str = Field(min_length=1)


class KalshiFolder(_Strict):
    """Trades and markets of further contracts, as plain files in one folder.

    Its tickers must not appear in any other source; its trades may overlap the others in time.
    """

    folder: str = Field(min_length=1)  # relative to the working directory
    trades_file: str = Field(min_length=1)
    markets_file: str = Field(min_length=1)


class KalshiSources(_Strict):
    """Several trade archives joined in time order, instead of the contracts file's one archive.

    ``opens_at: first_trade`` replaces each contract's stand-in ``opens_at`` with the first trade
    of its event in the joined archives (the same rule as the contracts file's stand-in, applied
    to the longer history); the rest of the signed-off mapping is used as written.
    """

    archives: list[KalshiArchive] = Field(min_length=1)  # earliest first; windows must not overlap
    opens_at: Literal["contracts_file", "first_trade"] = "contracts_file"
    folders: list[KalshiFolder] = Field(default_factory=list)  # other tickers, any time window


class BuildConfig(_Strict):
    dataset_id: str = Field(pattern=r"^[A-Za-z0-9_.-]+$")
    contracts_file: str = Field(min_length=1)  # relative to this config file
    actors_file: str = Field(min_length=1)
    equity: EquityConfig
    benchmarks: BenchmarksConfig
    news: NewsConfig
    kalshi: KalshiSources | None = None  # None: the contracts file's raw_archive
    notes: list[str] = Field(default_factory=list)  # copied into manifest.json
    quality: QualityConfig = Field(default_factory=QualityConfig)


# ------------------------------------------------------------------ loading


def _load(path: Path) -> Any:
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ValueError(f"{path}: invalid YAML: {exc}") from exc


def load_contracts(path: Path) -> ContractsConfig:
    return ContractsConfig.model_validate(_load(path))


def load_actors(path: Path) -> ActorsConfig:
    return ActorsConfig.model_validate(_load(path))


def load_build_config(path: Path) -> BuildConfig:
    return BuildConfig.model_validate(_load(path))
