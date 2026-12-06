"""Evaluation metrics.

hit_rate  share of up/down calls that were right (bars with zero return are skipped). 0.50 = coin flip.
auc       does a higher P(up) go with more ups? 0.50 = no information, 1.00 = perfect ranking.
r2_oos    share of return variance explained out of sample, vs predicting the training mean. <=0 = useless.
pnl       trade the sign of the prediction once every `horizon` bars (no overlap), pay costs, report in ticks.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.metrics import roc_auc_score


def hit_rate(ret: np.ndarray, p_up: np.ndarray) -> float:
    m = ret != 0
    if m.sum() == 0:
        return np.nan
    return float(np.mean((p_up[m] > 0.5) == (ret[m] > 0)))


def auc(ret: np.ndarray, p_up: np.ndarray) -> float:
    m = ret != 0
    y = ret[m] > 0
    if y.all() or (~y).all():
        return np.nan
    return float(roc_auc_score(y, p_up[m]))


def r2_oos(ret: np.ndarray, pred: np.ndarray, train_mean: float) -> float:
    sse = np.sum((ret - pred) ** 2)
    sst = np.sum((ret - train_mean) ** 2)
    return float(1 - sse / sst) if sst > 0 else np.nan


def pnl(ret_log: np.ndarray, price: np.ndarray, p_up: np.ndarray, horizon: int, tick: float,
        tick_value: float, cost_ticks_rt: float, band: float = 0.02) -> dict:
    """Non-overlapping strategy: at every `horizon`-th bar go long if P(up) > 0.5+band, short if < 0.5-band."""
    idx = np.arange(0, len(ret_log), horizon)
    r, px, p = ret_log[idx], price[idx], p_up[idx]
    pos = np.where(p > 0.5 + band, 1.0, np.where(p < 0.5 - band, -1.0, 0.0))
    move_ticks = (np.exp(r) - 1) * px / tick
    gross = pos * move_ticks
    net = gross - np.abs(pos) * cost_ticks_rt
    n = int(np.abs(pos).sum())
    return {"n_trades": n,
            "gross_ticks": float(gross.sum()),
            "net_ticks": float(net.sum()),
            "net_usd_per_contract": float(net.sum() * tick_value),
            "net_ticks_per_trade": float(net.sum() / n) if n else np.nan}
