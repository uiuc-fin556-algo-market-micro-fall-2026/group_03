"""Train/test backtest for one (target, horizon, split), comparing models with and without prediction-market features."""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import metrics as M
from .features import make_features, make_label
from .models import GBM, Logit, Prior, RidgeReg


def _ts(x):
    return pd.Timestamp(x).tz_convert("UTC")


def split_masks(index: pd.DatetimeIndex, split: dict, horizon: int, embargo: int, bar=pd.Timedelta("1min")):
    """Train rows stop early enough that their labels end `embargo` bars before the test window starts."""
    a, b = map(_ts, split["train"])
    c, d = map(_ts, split["test"])
    assert b <= c, "train window must end before test window"
    train = (index >= a) & (index + (horizon + embargo) * bar <= min(b, c))
    test = (index >= c) & (index + horizon * bar <= d)
    return train, test


VARIANTS = [
    ("prior", "baseline: always predict train up-share", False),
    ("logit", "logistic, CME only", False),
    ("logit", "logistic, CME + Kalshi", True),
    ("logit", "logistic, CME + Kalshi prob changes only", "dp"),
    ("logit", "logistic, CME + Kalshi activity only", "act"),
    ("gbm", "LightGBM, CME only", False),
    ("gbm", "LightGBM, CME + Kalshi", True),
]


def run_one(panel: pd.DataFrame, cfg: dict, target: str, horizon: int, split_name: str,
            permutations: int = 0, seed: int = 0) -> tuple[list[dict], dict]:
    bt = cfg["backtest"]
    lags = bt["lags_min"]
    inst = cfg["instruments"][target]
    split = bt["splits"][split_name]
    y = make_label(panel, target, horizon)
    tr_mask, te_mask = split_masks(panel.index, split, horizon, bt["embargo_min"])

    rows, extras = [], {}
    feats = {pm: make_features(panel, target, lags, pm) for pm in (False, True, "dp", "act")}
    # common sample: rows valid for the full (CME + Kalshi) feature set, so all variants see the same rows
    ok = feats[True].notna().all(axis=1) & y.notna()
    tr, te = tr_mask & ok.values, te_mask & ok.values
    ytr, yte = y[tr].values, y[te].values
    price_te = panel.loc[te, f"{target}_close"].values
    base = dict(target=target, horizon_min=horizon, split=split_name,
                n_train=int(tr.sum()), n_test=int(te.sum()))
    if tr.sum() < 100 or te.sum() < 30:
        return [dict(base, model="SKIPPED (too few rows)")], extras

    for kind, label, pm in VARIANTS:
        X = feats[pm]
        Xtr, Xte = X[tr].values, X[te].values
        try:
            m = {"prior": Prior, "logit": Logit, "gbm": lambda: GBM(seed)}[kind]()
        except ImportError:
            continue                                           # lightgbm not installed
        m.fit(Xtr, (ytr > 0).astype(int))
        p = m.predict_proba_up(Xte)
        row = dict(base, model=label, uses_kalshi=str(pm),
                   hit_rate=M.hit_rate(yte, p), auc=M.auc(yte, p))
        row.update(M.pnl(yte, price_te, p, horizon, inst["tick"], inst["tick_value"],
                         bt["cost_ticks_round_trip"]))
        if kind == "logit":
            r = RidgeReg().fit(Xtr, ytr)
            row["r2_oos"] = M.r2_oos(yte, r.predict(Xte), float(ytr.mean()))
        if kind == "gbm" and pm is True:
            extras["importance"] = m.importance(list(X.columns))
        if kind == "logit" and pm is True:
            extras["p_test"] = pd.Series(p, index=panel.index[te])
            if permutations:
                rng = np.random.default_rng(seed)
                null = []
                for _ in range(permutations):
                    mm = Logit().fit(Xtr, rng.permutation((ytr > 0).astype(int)))
                    null.append(M.auc(yte, mm.predict_proba_up(Xte)))
                null = np.array(null)
                row["auc_perm_p"] = float((1 + np.sum(null >= row["auc"])) / (1 + len(null)))
        rows.append(row)
    return rows, extras


def run_all(panel: pd.DataFrame, cfg: dict, permutations: int | None = None) -> tuple[pd.DataFrame, dict]:
    bt = cfg["backtest"]
    perms = bt.get("permutations", 0) if permutations is None else permutations
    rows, extras = [], {}
    for split_name in bt["splits"]:
        for target in bt["targets"]:
            for h in bt["horizons_min"]:
                r, e = run_one(panel, cfg, target, h, split_name, perms)
                rows += r
                extras[(split_name, target, h)] = e
    return pd.DataFrame(rows), extras
