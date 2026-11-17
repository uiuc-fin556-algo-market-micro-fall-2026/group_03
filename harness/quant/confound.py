"""Confounded-window detector (phase-4.md §4a; design §14 "event-level confounding").

The system cannot see which hours were macro shocks, so it flags them from data: a bar is
**confounded** when the driver moved by at least ``min_move_pts`` points (``|dp| * 100``) **and**
some factor's return that bar is more than ``confound_factor_sd`` robust sds from its median. The
robust sd is ``1.4826 * MAD`` over the history given (up to ``as_of``), so a shock does not inflate
its own yardstick. Flagged bars are excluded from attribution and listed in its output.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

MAD_TO_SD = 1.4826


def robust_sd(x: pd.Series) -> float:
    v = x.dropna().to_numpy(dtype=float)
    if len(v) == 0:
        return 0.0
    mad = float(np.median(np.abs(v - np.median(v))))
    return MAD_TO_SD * mad if mad > 0 else float(np.std(v, ddof=1)) if len(v) > 1 else 0.0


@dataclass(frozen=True)
class ConfoundFlag:
    ts: pd.Timestamp
    dp: float
    factor_id: str
    factor_return: float
    z: float

    def summary(self) -> dict[str, Any]:
        return {
            "ts": self.ts.isoformat(),
            "dp": self.dp,
            "factor_id": self.factor_id,
            "factor_return": self.factor_return,
            "z": self.z,
        }


@dataclass(frozen=True)
class ConfoundResult:
    flags: list[ConfoundFlag]
    mask: pd.Series  # True on confounded bars, indexed like dp


def flag_confounded(
    dp: pd.Series,
    factors: pd.DataFrame,
    *,
    min_move_pts: float,
    confound_factor_sd: float,
) -> ConfoundResult:
    data = pd.concat([dp.rename("__dp"), factors], axis=1, join="inner")
    stats = {}
    for col in factors.columns:
        sd = robust_sd(data[col])
        if sd > 0:
            stats[col] = (float(data[col].median()), sd)
    moved = data["__dp"].abs() * 100.0 >= min_move_pts - 1e-9
    flags: list[ConfoundFlag] = []
    rows = data[moved]
    for stamp, (_, row) in zip(pd.DatetimeIndex(rows.index), rows.iterrows(), strict=True):
        best: tuple[float, str, float] | None = None
        for col, (med, sd) in stats.items():
            z = (float(row[col]) - med) / sd
            if abs(z) > confound_factor_sd and (best is None or abs(z) > abs(best[0])):
                best = (z, col, float(row[col]))
        if best is not None:
            flags.append(ConfoundFlag(stamp, float(row["__dp"]), best[1], best[2], best[0]))
    flagged = pd.DatetimeIndex([f.ts for f in flags])
    mask = pd.Series(pd.DatetimeIndex(dp.index).isin(flagged), index=dp.index)
    return ConfoundResult(flags=flags, mask=mask)
