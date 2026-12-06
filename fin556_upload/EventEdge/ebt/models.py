"""Models. Every classifier exposes fit(X, y_up) and predict_proba_up(X) -> P(label = 1).

Linear:     Logit (L2), ElasticNet logit (L1 + L2, drops useless features)
Trees:      RandomForest, LightGBM, XGBoost, CatBoost (boosting libraries are optional imports)
Neural net: MLP (two small hidden layers, early stopping)
Baselines:  Prior (train up-share, no information); the AR baseline is Logit on own past returns only
            (chosen in backtest_wf.py by feature set, not a separate class)
All models get the same rows and the same features; only the learning algorithm differs.
"""
from __future__ import annotations

import warnings

import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestClassifier
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression, Ridge
from sklearn.neural_network import MLPClassifier
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler


class _Base:
    def fit(self, X, y):
        y = np.asarray(y)
        self.const = None
        if y.min() == y.max():              # degenerate training window: one class only
            self.const = float(y[0]); return self
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            self.m.fit(X, y)
        return self

    def predict_proba_up(self, X):
        if self.const is not None:
            return np.full(len(X), self.const)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            return self.m.predict_proba(X)[:, 1]


class Prior:
    """Baseline: always predict the up-share seen in training (no information at all)."""
    def fit(self, X, y):
        self.p = float(np.mean(y)); return self
    def predict_proba_up(self, X):
        return np.full(len(X), self.p)


class Logit(_Base):
    def __init__(self, C: float = 0.1):
        self.m = make_pipeline(SimpleImputer(), StandardScaler(), LogisticRegression(C=C, max_iter=3000))


class ElasticNet(_Base):
    def __init__(self, C: float = 0.1, l1_ratio: float = 0.5):
        self.m = make_pipeline(SimpleImputer(), StandardScaler(),
                               LogisticRegression(C=C, solver="saga", l1_ratio=l1_ratio,
                                                  penalty="elasticnet", max_iter=5000))


class RandomForest(_Base):
    def __init__(self, seed: int = 0):
        self.m = make_pipeline(SimpleImputer(), RandomForestClassifier(
            n_estimators=200, min_samples_leaf=20, max_features="sqrt", n_jobs=1, random_state=seed))


class GBM(_Base):
    def __init__(self, seed: int = 0):
        import lightgbm as lgb
        self.m = lgb.LGBMClassifier(n_estimators=200, learning_rate=0.03, num_leaves=7,
                                    min_child_samples=20, subsample=0.8, subsample_freq=1,
                                    colsample_bytree=0.8, reg_lambda=1.0, random_state=seed, verbose=-1, n_jobs=1)

    def importance(self, cols) -> pd.Series:
        return pd.Series(self.m.booster_.feature_importance("gain"), index=cols).sort_values(ascending=False)


class XGB(_Base):
    def __init__(self, seed: int = 0):
        import xgboost as xgb
        self.m = xgb.XGBClassifier(n_estimators=200, max_depth=3, learning_rate=0.03, subsample=0.8,
                                   colsample_bytree=0.8, min_child_weight=5, reg_lambda=1.0,
                                   random_state=seed, n_jobs=1, verbosity=0)


class CatBoost(_Base):
    def __init__(self, seed: int = 0):
        from catboost import CatBoostClassifier
        self.m = CatBoostClassifier(iterations=200, depth=4, learning_rate=0.05, l2_leaf_reg=5,
                                    random_seed=seed, verbose=0, thread_count=1,
                                    allow_writing_files=False)


class MLP(_Base):
    def __init__(self, seed: int = 0):
        self.m = make_pipeline(SimpleImputer(), StandardScaler(), MLPClassifier(
            hidden_layer_sizes=(32, 16), alpha=1e-2, early_stopping=True, validation_fraction=0.2,
            max_iter=500, random_state=seed))


class RidgeReg:
    """Regression on the return itself, used for out-of-sample R^2."""
    def __init__(self, alpha: float = 10.0):
        self.m = make_pipeline(SimpleImputer(), StandardScaler(), Ridge(alpha=alpha))
    def fit(self, X, y):
        self.m.fit(X, y); return self
    def predict(self, X):
        return self.m.predict(X)


MODELS = {"prior": Prior, "logit": Logit, "enet": ElasticNet, "rf": RandomForest, "lgbm": GBM,
          "xgb": XGB, "catboost": CatBoost, "mlp": MLP}
MODEL_NAMES = {"prior": "baseline (train up-share)", "logit": "logistic", "enet": "elastic net",
               "rf": "random forest", "lgbm": "LightGBM", "xgb": "XGBoost", "catboost": "CatBoost",
               "mlp": "neural net (MLP)"}


def make_model(name: str, seed: int = 0):
    cls = MODELS[name]
    try:
        try:
            return cls(seed=seed)
        except TypeError:
            return cls()
    except ImportError:
        return None                          # optional library not installed
