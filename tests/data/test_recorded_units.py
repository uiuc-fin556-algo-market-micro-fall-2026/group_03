"""Unit checks for the recorded-data builder's pieces (phase 7b)."""

from __future__ import annotations

from datetime import UTC, datetime, time

import pandas as pd
import pytest
from pydantic import ValidationError

from harness.data.recorded.config import ContractSpec, EquityConfig, NewsConfig, TimeShift
from harness.data.recorded.equity import daily_bars, stamp
from harness.data.recorded.kalshi import RecordedDataError
from harness.data.recorded.news import parse_time

NY = "America/New_York"


def test_close_stamp_follows_the_clock_change() -> None:
    # Daylight time ends on 2026-11-01: 16:00 New York is 20:00 UTC before, 21:00 UTC after.
    assert stamp(pd.Timestamp("2026-10-30"), time(16), NY) == pd.Timestamp(
        "2026-10-30 20:00", tz="UTC"
    )
    assert stamp(pd.Timestamp("2026-11-02"), time(16), NY) == pd.Timestamp(
        "2026-11-02 21:00", tz="UTC"
    )


def test_session_window_uses_exchange_time_across_the_clock_change() -> None:
    rows = [
        # 2026-10-30 (UTC-4): 09:30 ET = 13:30Z, 15:59 ET = 19:59Z, 16:00 ET = 20:00Z (outside)
        ("AAA", "2026-10-30T13:30:00Z", 10.0),
        ("AAA", "2026-10-30T19:59:00Z", 11.0),
        ("AAA", "2026-10-30T20:00:00Z", 99.0),
        # 2026-11-02 (UTC-5): 13:30Z is 08:30 ET (outside), 14:30Z is 09:30 ET
        ("AAA", "2026-11-02T13:30:00Z", 99.0),
        ("AAA", "2026-11-02T14:30:00Z", 12.0),
        ("AAA", "2026-11-02T20:59:00Z", 13.0),
    ]
    df = pd.DataFrame(rows, columns=["symbol", "timestamp_utc", "close"])
    df["timestamp_utc"] = pd.to_datetime(df["timestamp_utc"], utc=True)
    for col in ("open", "high", "low"):
        df[col] = df["close"]
    df["volume"] = 1.0
    bars, stats = daily_bars(df, EquityConfig(archive="x", bars_member="x", manifest_member="x"))
    assert [t.isoformat() for t in bars["ts"]] == [
        "2026-10-30T20:00:00+00:00",
        "2026-11-02T21:00:00+00:00",
    ]
    assert bars["open"].tolist() == [10.0, 12.0] and bars["close"].tolist() == [11.0, 13.0]
    assert bars["high"].max() < 99 and stats.minutes_outside_session == 2


def test_parse_time_rules() -> None:
    t, date_only = parse_time("2026-11-03", "Pacific/Honolulu")
    assert date_only and t == datetime(2026, 11, 4, 9, 59, 59, 999999, tzinfo=UTC)
    t, date_only = parse_time("2026-11-03T10:00:00-05:00", "Pacific/Honolulu")
    assert not date_only and t == datetime(2026, 11, 3, 15, tzinfo=UTC)
    assert parse_time("2026-11-03T15:00:00Z", "UTC")[0] == datetime(2026, 11, 3, 15, tzinfo=UTC)
    with pytest.raises(RecordedDataError, match="naive"):
        parse_time("2026-11-03T10:00:00", "UTC")


def _contract(**over: object) -> dict[str, object]:
    base: dict[str, object] = dict(
        contract_id="C",
        role="driver",
        ticker="T-1",
        event_ticker="T",
        title="t",
        outcome_label="o",
        rules_primary="r",
        opens_at="2026-11-02T00:00:00Z",
        close_time="2026-11-04T00:00:00Z",
        resolution="yes",
    )
    return base | over


def test_contract_times_must_be_quoted_with_an_offset() -> None:
    assert ContractSpec.model_validate(_contract()).opens_at.tzinfo is not None
    with pytest.raises(ValidationError, match="naive"):
        ContractSpec.model_validate(_contract(opens_at="2026-11-02T00:00:00"))
    with pytest.raises(ValidationError, match="quoted"):
        ContractSpec.model_validate(_contract(opens_at=datetime(2026, 11, 2, tzinfo=UTC)))
    with pytest.raises(ValidationError, match="before"):
        ContractSpec.model_validate(_contract(close_time="2026-11-01T00:00:00Z"))


def test_time_shifts_may_only_move_later() -> None:
    with pytest.raises(ValidationError):
        TimeShift(file="f", url_column="u", column="c", note_contains="n", hours=-1)
    with pytest.raises(ValidationError):
        TimeShift(file="f", url_column="u", column="c", note_contains="n", hours=0)


def test_unknown_time_zone_refused() -> None:
    with pytest.raises(ValidationError):
        NewsConfig(folder="n", documents_file="d", date_only_tz="Mars/Olympus")
