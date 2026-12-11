"""
hw_models.py
------------
Six classifiers and two baselines. Every classifier has the same two methods:

    fit(X, y)           X: a feature table (tabular models) or an array of
                        shape (n, weeks, features) (LSTM, GRU); y: 0/1
    predict_proba(X)    1-D array: probability that the target week is a heatwave week

Heatwave weeks are the minority, so each model is told to weight them more
heavily (class weights), which keeps a probability of 0.5 a sensible cut-off.
"""

import warnings

import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestClassifier
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.svm import SVC

SEED = 42


def _need_both_classes(y):
    y = np.asarray(y)
    if len(np.unique(y)) < 2:
        raise ValueError("Training labels contain only one class; cannot fit a classifier.")
    return int((y == 0).sum()), int((y == 1).sum())


class RandomForest:
    def fit(self, X, y):
        _need_both_classes(y)
        self.m = RandomForestClassifier(
            n_estimators=300, max_depth=8, min_samples_leaf=3,
            class_weight="balanced_subsample", random_state=SEED, n_jobs=-1).fit(X, y)
        return self

    def predict_proba(self, X):
        return self.m.predict_proba(X)[:, 1]


class XGBoost:
    def fit(self, X, y):
        import xgboost as xgb
        neg, pos = _need_both_classes(y)
        self.m = xgb.XGBClassifier(
            n_estimators=300, max_depth=3, learning_rate=0.05, subsample=0.8,
            colsample_bytree=0.8, scale_pos_weight=neg / pos, eval_metric="logloss",
            random_state=SEED, n_jobs=1).fit(X, y)
        return self

    def predict_proba(self, X):
        return self.m.predict_proba(X)[:, 1]


class LightGBM:
    def fit(self, X, y):
        import lightgbm as lgb
        neg, pos = _need_both_classes(y)
        self.m = lgb.LGBMClassifier(
            n_estimators=300, num_leaves=8, max_depth=3, learning_rate=0.05, subsample=0.8,
            subsample_freq=1, colsample_bytree=0.8, min_child_samples=10,
            scale_pos_weight=neg / pos, random_state=SEED, verbose=-1, n_jobs=1).fit(X, y)
        return self

    def predict_proba(self, X):
        return self.m.predict_proba(X)[:, 1]


class SVM:
    def fit(self, X, y):
        _need_both_classes(y)
        # scikit-learn 1.9 announces that SVC(probability=True) will go away in 1.11;
        # the version is pinned in requirements.txt, so it is safe until then.
        with warnings.catch_warnings():
            warnings.filterwarnings("ignore", category=FutureWarning, message=".*probability.*")
            self.m = make_pipeline(
                StandardScaler(),
                SVC(kernel="rbf", C=1.0, class_weight="balanced", probability=True, random_state=SEED),
            ).fit(X, y)
        return self

    def predict_proba(self, X):
        return self.m.predict_proba(X)[:, 1]


class _Recurrent:
    layer = "lstm"

    def __init__(self, epochs: int = 40):
        self.epochs = epochs

    def fit(self, X, y):
        import logging

        import tensorflow as tf
        from tensorflow.keras import layers, models

        logging.getLogger("tensorflow").setLevel(logging.ERROR)   # silence harmless retracing warnings

        neg, pos = _need_both_classes(y)
        tf.keras.utils.set_random_seed(SEED)
        X = np.asarray(X, dtype="float32")
        self.mean = X.reshape(-1, X.shape[-1]).mean(axis=0)
        self.std = X.reshape(-1, X.shape[-1]).std(axis=0) + 1e-6
        rnn = layers.LSTM if self.layer == "lstm" else layers.GRU
        self.m = models.Sequential([
            layers.Input(shape=X.shape[1:]),
            rnn(32),
            layers.Dropout(0.2),
            layers.Dense(16, activation="relu"),
            layers.Dense(1, activation="sigmoid"),
        ])
        self.m.compile(optimizer="adam", loss="binary_crossentropy")
        self.m.fit((X - self.mean) / self.std, np.asarray(y), epochs=self.epochs, batch_size=32,
                   class_weight={0: 1.0, 1: neg / pos}, verbose=0)
        return self

    def predict_proba(self, X):
        X = (np.asarray(X, dtype="float32") - self.mean) / self.std
        return self.m.predict(X, verbose=0).ravel()


class LSTM(_Recurrent):
    layer = "lstm"


class GRU(_Recurrent):
    layer = "gru"


TABULAR_MODELS = {"random_forest": RandomForest, "xgboost": XGBoost,
                  "lightgbm": LightGBM, "svm": SVM}
SEQUENCE_MODELS = {"lstm": LSTM, "gru": GRU}
ALL_MODELS = list(TABULAR_MODELS) + list(SEQUENCE_MODELS)


# ---------- baselines (no learning of the model kind) ----------

def persistence_proba(cur) -> np.ndarray:
    """'Next week will be like this week.' Probability is simply 0 or 1."""
    return np.asarray(cur, dtype=float)


def seasonal_proba(train_target_dates, y_train, test_target_dates) -> np.ndarray:
    """Share of training weeks that were heatwave weeks at the same time of
    year (the same week of the year and its two neighbours)."""
    def woy(idx):
        return np.minimum(pd.DatetimeIndex(idx).isocalendar().week.values.astype(int), 52) - 1

    w_train, y = woy(train_target_dates), np.asarray(y_train, dtype=float)
    rate = np.zeros(52)
    for w in range(52):
        near = [(w - 1) % 52, w, (w + 1) % 52]
        mask = np.isin(w_train, near)
        rate[w] = y[mask].mean() if mask.any() else y.mean()
    return rate[woy(test_target_dates)]
