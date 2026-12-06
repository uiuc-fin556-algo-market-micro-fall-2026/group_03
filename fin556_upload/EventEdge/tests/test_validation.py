"""Basic validation of the framework.

    python tests/test_validation.py --data-root /path/to/3_fin556     (or: pytest tests/)

1. Data sanity        timestamps UTC, probabilities in [0,1], D and R legs agree, CME daily halt is NaN.
2. Label alignment    the label equals log(close[t+h] / close[t]) computed by hand.
3. No look-ahead      features computed on data cut off at time t equal the full-data features at t
                      (all feature groups); the clock block depends only on the config schedule.
4. Embargo            no training label overlaps the test window.
5. Synthetic signal   a planted Kalshi -> ES effect is found; the CME-only model does not find it.
6. Synthetic null     with no planted effect, AUC stays near 0.5 (fixed split and walk-forward).
   Walk-forward       finds a planted effect; never scores a row before its first refit.
Order book (Backtest B), skipped if no book-feature files are found:
7. Book sanity        bid < ask, depth >= 0, buy + sell = total volume, OFI moves with the mid (Cont et al.).
8. Book no look-ahead book features computed on data cut off at t equal the full-data ones.
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ebt import metrics as M                                  # noqa: E402
from ebt.backtest import run_one, split_masks                 # noqa: E402
from ebt.data import build_panel, load_config                 # noqa: E402
from ebt.features import make_features, make_label            # noqa: E402

CFG = Path(__file__).resolve().parents[1] / "configs" / "midterms_2026.yaml"
DATA_ROOT = os.environ.get("EBT_DATA_ROOT")
_panel_cache = {}


def real():
    if "p" not in _panel_cache:
        cfg = load_config(CFG, DATA_ROOT)
        _panel_cache["cfg"], _panel_cache["p"] = cfg, build_panel(cfg)
    return _panel_cache["cfg"], _panel_cache["p"]


# ---------- 1. data sanity ----------
def test_data_sanity():
    cfg, p = real()
    assert str(p.index.tz) == "UTC"
    assert p.index.is_monotonic_increasing and p.index.is_unique
    for c in [c for c in p if c.endswith("_p")]:
        v = p[c].dropna()
        assert v.between(0, 1).all(), c
    # both legs of the Senate market should agree (YES_D ~= 1 - YES_R)
    from ebt.data import load_kalshi_signals
    import polars as pl
    t = pl.read_csv(cfg["_data_root"] / cfg["data"]["kalshi_trades"], try_parse_dates=True).to_pandas()
    d = t[t.ticker == "CONTROLS-2026-D"].set_index("ts_utc").yes_price.resample("1min").last()
    r = t[t.ticker == "CONTROLS-2026-R"].set_index("ts_utc").yes_price.resample("1min").last()
    gap = (d - (1 - r)).dropna().abs().median()
    assert gap < 0.02, f"Senate D and R legs disagree by {gap:.3f}"
    # CME daily halt 22:00-23:00 UTC (17:00-18:00 ET) must be NaN, not forward-filled
    halt = p.loc["2026-11-03 22:10":"2026-11-03 22:50", "ESZ6_close"]
    assert halt.isna().all(), "halt minutes were forward-filled"
    assert p.loc["2026-11-03 23:05", "ESZ6_close"] > 0


# ---------- 2. label alignment ----------
def test_label_alignment():
    _, p = real()
    for h in (1, 5, 15):
        y = make_label(p, "ESZ6", h)
        t = pd.Timestamp("2026-11-04 01:00", tz="UTC")
        manual = np.log(p.loc[t + pd.Timedelta(minutes=h), "ESZ6_close"] / p.loc[t, "ESZ6_close"])
        assert abs(y.loc[t] - manual) < 1e-12
    # labels that cross the halt must be NaN
    assert np.isnan(make_label(p, "ESZ6", 15).loc[pd.Timestamp("2026-11-03 21:50", tz="UTC")])


# ---------- 3. no look-ahead (prefix invariance) ----------
ALL = ("cme", "time", "pm_dp", "pm_act", "sp", "generic")


def test_no_lookahead():
    cfg, p = real()
    full = make_features(p, "ESZ6", [1, 5, 15], ALL, cfg)
    rng = np.random.default_rng(1)
    idx = np.flatnonzero(full.drop(columns=[c for c in full if c.startswith(("dsp_", "sp_gap"))]).notna().all(axis=1).values)
    for i in rng.choice(idx, 25, replace=False):
        cut = make_features(p.iloc[: i + 1], "ESZ6", [1, 5, 15], ALL, cfg).iloc[-1]
        pd.testing.assert_series_equal(cut, full.iloc[i], check_names=False, rtol=1e-9)
    # the check must catch a leaky feature
    leaky = full.assign(leak=make_label(p, "ESZ6", 1))
    i = idx[len(idx) // 2]
    cut = make_features(p.iloc[: i + 1], "ESZ6", [1, 5, 15], ALL, cfg).assign(leak=make_label(p.iloc[: i + 1], "ESZ6", 1))
    assert not np.isclose(cut.iloc[-1]["leak"], leaky.iloc[i]["leak"], equal_nan=False)


def test_time_features_scheduled():
    """The clock block must depend only on the schedule in the config, never on market data."""
    cfg, p = real()
    a = make_features(p, "ESZ6", [1], ("time",), cfg)
    noisy = p.copy()
    for c in noisy:
        noisy[c] = np.random.default_rng(0).permutation(noisy[c].values)
    b = make_features(noisy, "ESZ6", [1], ("time",), cfg)
    pd.testing.assert_frame_equal(a, b)
    assert a.loc[pd.Timestamp(cfg["event"]["t0"]), "tau_min"] == 0


def _synthetic_wf(effect, seed=0):
    rng = np.random.default_rng(seed)
    n = 2400
    idx = pd.date_range("2030-01-01", periods=n, freq="1min", tz="UTC")
    dp = rng.normal(0, 0.01, n) * (rng.random(n) < 0.4)
    prob = np.clip(0.5 + np.cumsum(dp), 0.02, 0.98)
    dprob = np.r_[0, np.diff(prob)]
    r = rng.normal(0, 1e-4, n) + effect * np.r_[0, dprob[:-1]]
    close = 5000 * np.exp(np.cumsum(r))
    p = pd.DataFrame({"ESZ6_close": close, "ESZ6_high": close * 1.0001, "ESZ6_low": close * 0.9999,
                      "ESZ6_volume": rng.integers(100, 1000, n).astype(float), "sig_p": prob,
                      "sig_n": (dp != 0).astype(float), "sig_vol": np.abs(dp) * 1e4, "sig_tflow": np.sign(dp)},
                     index=idx)
    cfg = {"event": {"t0": str(idx[1500]), "markers": {"a": str(idx[1500])}},
           "window": {"start": str(idx[0]), "end": str(idx[-1])},
           "instruments": {"ESZ6": {"tick": 0.25, "tick_value": 12.5}},
           "backtest": {"lags_min": [1, 5, 15], "cost_ticks_round_trip": 1.0,
                        "walkforward": {"night": [str(idx[1400]), str(idx[-20])], "first_test_after_min": 60,
                                        "step_min": 120}}}
    return cfg, p


def test_walkforward_finds_planted_signal():
    from ebt.backtest_wf import walk_forward, BASE_SET, KALSHI_SET
    cfg, p = _synthetic_wf(0.02)
    res = walk_forward(p, cfg, "ESZ6", 1, ["logit"], "direction")
    a, b = M.auc(res["truth"], res["pred"][("logit", BASE_SET)]), M.auc(res["truth"], res["pred"][("logit", KALSHI_SET)])
    assert b > 0.6 and b - a > 0.08, (a, b)
    # walk-forward never predicts a row from a model trained on that row's own future
    assert pd.DatetimeIndex(res["times"]).min() >= pd.Timestamp(cfg["backtest"]["walkforward"]["night"][0]) + pd.Timedelta(minutes=60)


def test_walkforward_null():
    from ebt.backtest_wf import walk_forward, KALSHI_SET
    aucs = []
    for seed in range(3):
        cfg, p = _synthetic_wf(0.0, seed)
        res = walk_forward(p, cfg, "ESZ6", 1, ["logit"], "direction")
        aucs.append(M.auc(res["truth"], res["pred"][("logit", KALSHI_SET)]))
    assert abs(np.mean(aucs) - 0.5) < 0.05, aucs


# ---------- 4. embargo ----------
def test_embargo():
    cfg, p = real()
    for name, sp in cfg["backtest"]["splits"].items():
        for h in cfg["backtest"]["horizons_min"]:
            tr, te = split_masks(p.index, sp, h, cfg["backtest"]["embargo_min"])
            last_train_label_end = p.index[tr].max() + pd.Timedelta(minutes=h)
            assert last_train_label_end < p.index[te].min(), (name, h)
            assert not (tr & te).any()


# ---------- 5/6. synthetic signal and null ----------
def synthetic_panel(effect: float, n: int = 3000, seed: int = 0) -> tuple[dict, pd.DataFrame]:
    rng = np.random.default_rng(seed)
    idx = pd.date_range("2030-01-01", periods=n, freq="1min", tz="UTC")
    dp = rng.normal(0, 0.01, n) * (rng.random(n) < 0.3)             # Kalshi moves in 30% of minutes
    prob = np.clip(0.5 + np.cumsum(dp), 0.01, 0.99)
    noise = rng.normal(0, 1e-4, n)
    # ES return in minute t+1 responds to the probability change in minute t
    dprob = np.r_[0, np.diff(prob)]
    r = noise + effect * np.r_[0, dprob[:-1]]
    close = 5000 * np.exp(np.cumsum(r))
    p = pd.DataFrame({"ESZ6_close": close, "ESZ6_volume": rng.integers(100, 1000, n).astype(float),
                      "senate_D_p": prob, "senate_D_n": (dp != 0).astype(float)}, index=idx)
    cfg = {"instruments": {"ESZ6": {"tick": 0.25, "tick_value": 12.5}},
           "backtest": {"lags_min": [1, 5, 15], "embargo_min": 15, "cost_ticks_round_trip": 1.0,
                        "splits": {"s": {"train": [str(idx[0]), str(idx[2000])],
                                         "test": [str(idx[2000]), str(idx[-1])]}}}}
    return cfg, p


def _auc(rows, label):
    return next(r["auc"] for r in rows if r["model"] == label)


def test_synthetic_signal_is_found():
    cfg, p = synthetic_panel(effect=0.02)
    rows, _ = run_one(p, cfg, "ESZ6", 1, "s")
    with_k, without = _auc(rows, "logistic, CME + Kalshi"), _auc(rows, "logistic, CME only")
    # only ~30% of minutes carry a Kalshi move, so the ceiling is well below 1
    assert with_k > 0.60 and with_k - without > 0.08, (with_k, without)
    assert without < 0.56, without


def test_synthetic_null():
    aucs = []
    for seed in range(5):
        cfg, p = synthetic_panel(effect=0.0, seed=seed)
        rows, _ = run_one(p, cfg, "ESZ6", 1, "s")
        aucs.append(_auc(rows, "logistic, CME + Kalshi"))
    assert abs(np.mean(aucs) - 0.5) < 0.04, aucs


# ---------- strategies engine ----------
def test_engine_costs_and_timing():
    """Flat price: every round trip loses exactly 1 tick + fee. Entry is at the bar after the signal."""
    from ebt.strat.engine import SPECS, simulate
    spec = SPECS["ES"]
    mid = np.full(200, 5000.0)
    tr = simulate(mid, np.full(200, spec.tick / 2), np.array([10, 50]), np.array([1, -1]), 5, spec)
    assert list(tr.entry_i) == [11, 51] and list(tr.exit_i) == [16, 56]
    assert np.allclose(tr.net_usd, -(spec.tick_value + spec.fee))


def test_engine_no_lookahead():
    """On a random walk, a rule using only past prices loses about the cost; peeking at the future would win."""
    from ebt.strat.engine import SPECS, simulate
    spec = SPECS["ES"]
    rng = np.random.default_rng(0)
    mid = 5000 + np.cumsum(rng.choice([-0.25, 0.25], 20000))
    idx = np.arange(5, 19900, 20)
    past = np.sign(mid[idx] - mid[idx - 5]).astype(int)
    fut = np.sign(mid[idx + 11] - mid[idx + 1]).astype(int)
    hs = np.full(len(mid), spec.tick / 2)
    a = simulate(mid, hs, idx, past, 10, spec).net_usd.mean()
    b = simulate(mid, hs, idx, fut, 10, spec).net_usd.mean()
    cost = spec.tick_value + spec.fee
    assert abs(a + cost) < 0.35 * cost * 3, a      # about -cost (noise allowed)
    assert b > 0, b


def test_news_reaction_timing():
    """Decision after k bars of reaction; entry one bar later; nothing uses bars after the decision."""
    from ebt.strat.engine import SPECS
    from ebt.strat.strategies import news_reaction
    idx = pd.date_range("2030-01-01", periods=300, freq="1min", tz="UTC")
    rng = np.random.default_rng(1)
    close = pd.Series(5000 + np.cumsum(rng.normal(0, 0.25, 300)), index=idx)
    close.iloc[150:] += 20                                 # news at minute 150: jump
    tr = news_reaction(close, SPECS["ES"], [idx[150]], k=3, c=0.5, H=5, mode=1)
    assert len(tr) == 1 and tr.entry_i.iloc[0] == 153 and tr.dir.iloc[0] == 1


def test_follow_then_fade_timing():
    """S5: decide after k bars, follow leg starts at m+k for H1 bars, fade leg starts right after, opposite sign."""
    from ebt.strat.engine import SPECS
    from ebt.strat.event_rules import follow_then_fade
    idx = pd.date_range("2030-01-01", periods=300, freq="1min", tz="UTC")
    rng = np.random.default_rng(2)
    close = pd.Series(5000 + np.cumsum(rng.normal(0, 0.25, 300)), index=idx)
    close.iloc[150:] += 20
    tr = follow_then_fade(close, SPECS["ES"], [idx[150]], k=2, c=0.5, H1=5, H2=10)
    f, d = tr[tr.leg == "follow"].iloc[0], tr[tr.leg == "fade"].iloc[0]
    assert (f.entry_i, f.exit_i, f.dir) == (152, 157, 1)
    assert (d.entry_i, d.exit_i, d.dir) == (157, 167, -1)


# ---------- 7/8. order book ----------
BOOK_DIR = os.environ.get("EBT_BOOK_DIR")


def _book_files():
    d = Path(BOOK_DIR) if BOOK_DIR else Path(__file__).resolve().parents[3] / "2_ie421_processing/data.nosync/book_features"
    return sorted(d.glob("ES_*.parquet"))


def test_book_sanity():
    files = _book_files()
    if not files:
        print("   (skipped: no book feature files)"); return
    for f in files:
        d = pd.read_parquet(f).iloc[300:]
        assert (d.bid_px < d.ask_px).all(), f"{f.name}: crossed or locked book"
        assert (d[["bid_q1", "ask_q1", "bid_q5", "ask_q5"]] >= 0).all().all()
        assert (d.bid_q5 >= d.bid_q1).all() and (d.ask_q10 >= d.ask_q5).all()
        assert np.allclose(d.buy_vol + d.sell_vol, d.trade_vol), f"{f.name}: aggressor split != volume"
        dm = ((d.bid_px + d.ask_px) / 2).diff()
        c = d.ofi.corr(dm)
        assert c > 0.2, f"{f.name}: corr(OFI, mid change) = {c:.2f}, expected clearly positive"


def test_book_no_lookahead():
    files = _book_files()
    if not files:
        print("   (skipped: no book feature files)"); return
    from ebt.backtest_book import FEATURES, make_features as mf
    d = pd.read_parquet(files[0])
    full = mf(d)[FEATURES]
    rng = np.random.default_rng(2)
    for i in rng.integers(400, len(d) - 1, 20):
        cut = mf(d.iloc[: i + 1])[FEATURES].iloc[-1]
        pd.testing.assert_series_equal(cut, full.iloc[i], check_names=False, rtol=1e-9)


def test_corr_atlas_lead_lag_and_intervals():
    """Atlas: a return that LEADS the probability by 2 minutes peaks at L = -2 (CME first); a probability that
    leads returns by 3 minutes peaks at L = +3; contemporaneous intervals never overlap."""
    from ebt.corr_atlas import contemporaneous, lead_lag_curve, sample_grid, summarize_lead_lag
    rng = np.random.default_rng(5)
    n = 6000
    idx = pd.date_range("2030-01-01", periods=n, freq="1min", tz="UTC")
    e = rng.normal(0, 1e-4, n)
    for shift, want in ((2, -2), (-3, 3)):
        # shift > 0: dp(t) = return(t - shift) -> CME first; shift < 0: dp leads
        r = rng.normal(0, 1e-4, n)
        dp = np.roll(r, shift) * 50 + rng.normal(0, 2e-3, n)
        w = pd.DataFrame({"X_close": np.exp(np.cumsum(r)), "s_p": 0.5 + np.cumsum(dp)}, index=idx)
        s = summarize_lead_lag(lead_lag_curve(w, "s", "X", 1, 10))
        assert s["peak_lag_min"] == want, s
    g = sample_grid(w, 15)
    assert ((g.index.hour * 60 + g.index.minute) % 15 == 0).all() and g.index.to_series().diff().dropna().min() >= pd.Timedelta(minutes=15)
    c = contemporaneous(w, "s", "X", 15)
    assert c["n"] <= n // 15


def test_corr_atlas_fdr_and_stale_prices():
    """Benjamini-Hochberg q-values are monotone in p and >= p; a market's price is not carried past its last trade."""
    from ebt.corr_atlas import bh_qvalues
    p = pd.Series([0.001, 0.04, 0.03, 0.5, np.nan])
    q = bh_qvalues(p)
    assert np.isnan(q.iloc[4]) and (q.dropna() >= p.dropna() - 1e-12).all()
    assert q.iloc[0] <= q.iloc[2] <= q.iloc[1] <= q.iloc[3]
    import ebt.data as D
    idx = pd.date_range("2030-01-01", periods=60, freq="1min", tz="UTC")
    cme = pd.DataFrame({"X_close": 100.0, "X_high": 100.0, "X_low": 100.0, "X_volume": 1.0}, index=idx)
    k = pd.DataFrame({"s_p": [0.4, 0.6], "s_n": [1, 1], "s_vol": [1, 1], "s_tflow": [1, 1]},
                     index=idx[[5, 20]])
    saved = (D.load_cme_bars, D.load_kalshi_signals, D.load_sp_implied)
    try:
        D.load_cme_bars, D.load_kalshi_signals, D.load_sp_implied = (lambda c: cme), (lambda c: k), (lambda c, g: None)
        cfg = {"window": {"start": str(idx[0]), "end": str(idx[-1] + pd.Timedelta(minutes=1))}, "data": {"bar": "1m", "stop_after_last_trade": True}}
        pan = D.build_panel(cfg)
    finally:
        D.load_cme_bars, D.load_kalshi_signals, D.load_sp_implied = saved
    assert pan["s_p"].iloc[10] == 0.4 and pan["s_p"].iloc[20] == 0.6 and pan["s_p"].iloc[21:].isna().all()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", default=None)
    ap.add_argument("--book-dir", default=None)
    a = ap.parse_args()
    if a.data_root:
        DATA_ROOT = a.data_root
    if a.book_dir:
        BOOK_DIR = a.book_dir
    failed = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn(); print(f"PASS  {name}")
            except Exception as e:  # noqa: BLE001
                failed += 1; print(f"FAIL  {name}: {e!r}")
    sys.exit(1 if failed else 0)
