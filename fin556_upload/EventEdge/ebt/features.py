"""Features (backward-looking only) and labels (forward-looking only), organised in named groups.

Groups
  cme      CME price action: own + cross-asset returns, absolute returns, realized vol, volume, bar range,
           NQ-ES relative strength, rolling stock-bond correlation
  time     scheduled-event clock: minutes since t0, minutes since the last scheduled marker, markers passed.
           Known in advance, so it is not look-ahead; it is the control for "activity = just the time of night"
  pm_dp    prediction-market probability moves: change over each lag, surprise-scaled change
           (dp / sqrt(p(1-p))), level and uncertainty p(1-p)
  pm_act   prediction-market activity: trade count, contracts, taker-flow imbalance
  sp       Kalshi-implied S&P 500 median (only events that have it): change over each lag, gap to ES
  generic  sign-free versions that mean the same thing in every event (for cross-event models):
           |dp| and |surprise| of the main signal, largest |dp| over all signals, total activity

Leakage rule: a feature in row t may use panel rows <= t only (checked by tests/test_validation.py).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

ALL_GROUPS = ("cme", "time", "pm_dp", "pm_act", "sp", "generic")


def instruments(panel: pd.DataFrame) -> list[str]:
    return [c[: -len("_close")] for c in panel if c.endswith("_close")]


def signals(panel: pd.DataFrame) -> list[str]:
    return [c[: -len("_p")] for c in panel if c.endswith("_p")]


def root(sym: str) -> str:
    """ESZ6 -> ES, RTYZ4 -> RTY (contract month dropped so columns match across events)."""
    return sym[:-2]


def _ts(x):
    t = pd.Timestamp(x)
    return t.tz_convert("UTC") if t.tzinfo else t.tz_localize("UTC")


def make_features(panel: pd.DataFrame, target: str, lags: list[int], groups=("cme",),
                  cfg: dict | None = None) -> pd.DataFrame:
    """Feature matrix for predicting `target` from the requested groups.

    Backward compatible: groups=True/False (old API) means cme + pm_dp + pm_act / cme only.
    """
    if groups is True:
        groups = ("cme", "pm_dp", "pm_act")
    elif groups is False:
        groups = ("cme",)
    elif isinstance(groups, str):
        groups = {"dp": ("cme", "pm_dp"), "act": ("cme", "pm_act")}.get(groups, (groups,))
    groups = set(groups)
    X = {}
    inst = instruments(panel)
    logp = {s: np.log(panel[f"{s}_close"]) for s in inst}
    r1 = {s: lp.diff() for s, lp in logp.items()}

    if "cme" in groups:
        for s, lp in logp.items():
            for L in lags:
                X[f"ret_{root(s)}_{L}"] = lp - lp.shift(L)
        for L in lags:
            X[f"absret_tgt_{L}"] = (logp[target] - logp[target].shift(L)).abs()
        X["rv_tgt_15"] = r1[target].rolling(15, min_periods=10).std()
        X["rv_tgt_60"] = r1[target].rolling(60, min_periods=30).std()
        v = np.log1p(panel[f"{target}_volume"])
        X["volz_tgt_60"] = (v - v.rolling(60, min_periods=30).mean()) / v.rolling(60, min_periods=30).std()
        if f"{target}_high" in panel:
            X["range_tgt_1"] = (panel[f"{target}_high"] - panel[f"{target}_low"]) / panel[f"{target}_close"]
        es = next((s for s in inst if s.startswith("ES")), None)
        nq = next((s for s in inst if s.startswith("NQ")), None)
        zn = next((s for s in inst if s.startswith("ZN")), None)
        if es and nq:
            for L in (5, 15):
                X[f"nq_minus_es_{L}"] = (logp[nq] - logp[nq].shift(L)) - (logp[es] - logp[es].shift(L))
        if es and zn:
            X["corr_es_zn_30"] = r1[es].rolling(30, min_periods=20).corr(r1[zn])

    if "time" in groups and cfg is not None:
        t0 = _ts(cfg["event"]["t0"])
        tau = (panel.index - t0).total_seconds() / 60.0
        X["tau_min"] = np.clip(tau, -240, 900)
        marks = sorted(_ts(t) for t in cfg["event"].get("markers", {}).values())
        if marks:
            m = pd.Series(pd.DatetimeIndex(marks), index=pd.DatetimeIndex(marks))
            last = m.reindex(panel.index, method="ffill")
            since = (panel.index - pd.DatetimeIndex(last.values).tz_localize("UTC")).total_seconds() / 60.0
            X["min_since_marker"] = np.clip(np.nan_to_num(np.asarray(since, dtype=float), nan=240.0), 0, 240)
            X["markers_passed"] = np.searchsorted(pd.DatetimeIndex(marks).values,
                                                  panel.index.tz_convert("UTC").tz_localize(None).values, side="right")

    sigs = signals(panel)
    if "pm_dp" in groups:
        for g in sigs:
            p = panel[f"{g}_p"]
            unc = np.sqrt(p * (1 - p) + 1e-4)
            for L in lags:
                X[f"dp_{g}_{L}"] = p - p.shift(L)
                X[f"surprise_{g}_{L}"] = (p - p.shift(L)) / unc.shift(L)
            X[f"level_{g}"] = p
            X[f"unc_{g}"] = p * (1 - p)
    if "pm_act" in groups:
        for g in sigs:
            for w in (5, 15):
                X[f"pmn_{g}_{w}"] = np.log1p(panel[f"{g}_n"].rolling(w, min_periods=1).sum())
            if f"{g}_vol" in panel:
                vol5 = panel[f"{g}_vol"].rolling(5, min_periods=1).sum()
                X[f"pmvol_{g}_5"] = np.log1p(vol5)
                X[f"pmflow_{g}_5"] = panel[f"{g}_tflow"].rolling(5, min_periods=1).sum() / (vol5 + 1)
    if "sp" in groups and "sp_median" in panel:
        sp = panel["sp_median"]
        for L in lags:
            X[f"dsp_{L}"] = ((sp - sp.shift(L)) / sp.shift(L)).fillna(0.0)
        es = next((s for s in inst if s.startswith("ES")), None)
        if es:
            gap = np.log(panel[f"{es}_close"]) - np.log(sp)
            X["sp_gap_vs_60"] = (gap - gap.rolling(60, min_periods=10).mean()).fillna(0.0)
    if "generic" in groups and sigs:
        main = (cfg or {}).get("main_signal", sigs[0])
        p = panel[f"{main}_p"]
        unc = np.sqrt(p * (1 - p) + 1e-4)
        for L in lags:
            X[f"g_absdp_main_{L}"] = (p - p.shift(L)).abs()
            X[f"g_abssurprise_main_{L}"] = (p - p.shift(L)).abs() / unc.shift(L)
            X[f"g_maxabsdp_{L}"] = pd.concat([(panel[f"{g}_p"] - panel[f"{g}_p"].shift(L)).abs() for g in sigs],
                                             axis=1).max(axis=1)
        X["g_unc_main"] = p * (1 - p)
        n_all = sum(panel[f"{g}_n"] for g in sigs)
        for w in (5, 15):
            X[f"g_pmn_total_{w}"] = np.log1p(n_all.rolling(w, min_periods=1).sum())
    return pd.DataFrame(X, index=panel.index)


GENERIC_CME = ("absret", "rv_", "volz_", "range_")


def generic_cme_columns(X: pd.DataFrame) -> list[str]:
    """Sign-free CME columns, comparable across events (used with group 'generic')."""
    return [c for c in X if c.startswith(GENERIC_CME)]


def make_label(panel: pd.DataFrame, target: str, horizon: int) -> pd.Series:
    """Forward log return from the close of bar t to the close of bar t + horizon. NaN across halts."""
    lp = np.log(panel[f"{target}_close"])
    return (lp.shift(-horizon) - lp).rename(f"fwd_{target}_{horizon}")
