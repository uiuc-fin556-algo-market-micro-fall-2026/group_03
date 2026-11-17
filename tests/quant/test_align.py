"""Clock alignment (phase-4.md §4a): hourly 24/7 probabilities onto market-hours bars.

Bars are stamped at their close (docs/decisions.md "Equity bars"): 14:30, 15:30, ..., 19:30 and
20:00 UTC, weekdays only. A bar's Δp is p at its close minus p at the previous bar's close, so
the first bar after a night or a weekend carries everything that moved while the market was shut.
Δp is in probability units: 1.00 = 100 points.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import numpy as np
import pandas as pd
import pytest

from harness.quant.align import DP_UNITS, align_driver_to_bars, probability_series

FRI = datetime(2026, 9, 11, tzinfo=UTC)  # a Friday


def bar_times(days: list[datetime]) -> list[datetime]:
    out = []
    for d in days:
        out += [d + timedelta(hours=14, minutes=30) + timedelta(hours=i) for i in range(6)]
        out.append(d + timedelta(hours=20))
    return out


def hourly(start: datetime, hours: int, f: object) -> pd.Series:
    ts = [start + timedelta(hours=h) for h in range(hours)]
    return pd.Series([f(h) for h in range(hours)], index=pd.DatetimeIndex(ts), name="p")  # type: ignore[operator]


def test_the_first_bar_after_a_weekend_gets_the_whole_weekend_move() -> None:
    p = hourly(FRI, 24 * 4, lambda h: 0.30 + 0.001 * h)  # Fri 00:00 .. Mon 23:00
    mon = FRI + timedelta(days=3)
    out = align_driver_to_bars(p, bar_times([FRI, mon]))
    first_mon = out[out["ts"] == mon + timedelta(hours=14, minutes=30)].iloc[0]
    # p at Mon 14:30 = latest hourly point at or before it (Mon 14:00 -> h = 86)
    # p at Fri 20:00 (h = 20)
    assert first_mon["p_prev"] == pytest.approx(0.30 + 0.001 * 20)
    assert first_mon["p_close"] == pytest.approx(0.30 + 0.001 * 86)
    assert first_mon["dp"] == pytest.approx(0.066)
    assert first_mon["gap_hours"] == pytest.approx(66.5)


def test_each_day_first_bar_gets_the_overnight_move() -> None:
    mon = FRI + timedelta(days=3)
    tue = mon + timedelta(days=1)
    p = hourly(mon, 48, lambda h: 0.5 + (0.1 if h >= 22 else 0.0))  # a jump at Mon 22:00
    out = align_driver_to_bars(p, bar_times([mon, tue]))
    tue_first = out[out["ts"] == tue + timedelta(hours=14, minutes=30)].iloc[0]
    assert tue_first["dp"] == pytest.approx(0.1) and tue_first["gap_hours"] == pytest.approx(18.5)
    assert (out[out["ts"] != tue_first["ts"]]["dp"].abs() < 1e-12).all()


def test_a_quote_exactly_at_the_close_counts_and_a_later_one_does_not() -> None:
    mon = FRI + timedelta(days=3)
    close = mon + timedelta(hours=15, minutes=30)
    idx = pd.DatetimeIndex([mon, close, close + timedelta(minutes=1)])
    p = pd.Series([0.4, 0.5, 0.9], index=idx)
    out = align_driver_to_bars(p, [mon + timedelta(hours=14, minutes=30), close])
    [row] = out.to_dict("records")  # the first bar has no previous close: dropped
    assert (row["p_prev"], row["p_close"], row["dp"]) == pytest.approx((0.4, 0.5, 0.1))


def test_gaps_carry_the_last_quote_and_dp_telescopes() -> None:
    rng = np.random.default_rng(1)
    mon = FRI + timedelta(days=3)
    p = hourly(FRI, 24 * 6, lambda h: float(np.clip(0.5 + 0.01 * np.sin(h / 5), 0, 1)))
    p = p.iloc[rng.permutation(len(p))[: len(p) // 2]].sort_index()  # drop half the hours
    bars = bar_times([FRI, mon, mon + timedelta(days=1)])
    out = align_driver_to_bars(p, bars)
    assert out["dp"].sum() == pytest.approx(out["p_close"].iloc[-1] - out["p_prev"].iloc[0])
    assert (out["p_prev"].iloc[1:].to_numpy() == out["p_close"].iloc[:-1].to_numpy()).all()


def test_bars_before_the_first_quote_are_dropped_not_zero() -> None:
    mon = FRI + timedelta(days=3)
    p = pd.Series(
        [0.4, 0.5], index=pd.DatetimeIndex([mon + timedelta(hours=16), mon + timedelta(hours=18)])
    )
    out = align_driver_to_bars(p, bar_times([mon]))
    assert out["ts"].min() > mon + timedelta(hours=16)  # needs a p at the previous close too
    assert not out["dp"].isna().any()
    assert out.attrs["dropped_bars"] == 3  # 14:30 and 15:30 have no p; 16:30 has no previous p


def test_units_are_explicit() -> None:
    out = align_driver_to_bars(hourly(FRI, 30, lambda h: 0.5), bar_times([FRI]))
    assert out.attrs["dp_units"] == DP_UNITS
    assert "1.00" in DP_UNITS and "100 points" in DP_UNITS


def test_probability_series_uses_mid_then_last_on_the_venue_of_record() -> None:
    t = pd.date_range(FRI, periods=4, freq="h", tz="UTC")
    quotes = pd.DataFrame(
        {
            "ts": list(t) + [t[0]],
            "venue": ["A", "A", "A", "A", "B"],
            "contract_id": ["C"] * 5,
            "bid": [0.40, None, 0.50, None, 0.90],
            "ask": [0.42, 0.46, 0.52, None, 0.92],
            "last": [0.41, 0.44, 0.51, None, 0.91],
            "volume": [1.0] * 5,
        }
    )
    s = probability_series(quotes, venue="A")
    assert s.tolist() == pytest.approx([0.41, 0.44, 0.51])  # mid, last, mid; no price -> dropped
    assert s.index.tz is not None


def test_naive_times_are_an_error() -> None:
    p = pd.Series([0.5], index=pd.DatetimeIndex([datetime(2026, 9, 11, 15)]))
    with pytest.raises(ValueError, match="time zone"):
        align_driver_to_bars(p, [datetime(2026, 9, 11, 16, tzinfo=UTC)])
