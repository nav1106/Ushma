"""
models.py
---------
One function per model to TRAIN it, and one shared way to get predictions
out of it. Every model is handed either:
  - tabular data (X: feature table, y: target column)   -- RF/XGB/LGBM/SVR
  - sequence data (X: 3D array of windows, y: target)    -- LSTM/GRU

Keeping a consistent interface means train.py doesn't need any special-case
logic per model -- it just calls train_<model>(X, y) and predict(model, X).
"""

import numpy as np
from sklearn.ensemble import RandomForestRegressor
from sklearn.svm import SVR
from sklearn.preprocessing import StandardScaler
import xgboost as xgb
import lightgbm as lgb


# ---------- Tabular models (RF, XGBoost, LightGBM, SVR) ----------

def train_random_forest(X_train, y_train):
    model = RandomForestRegressor(
        n_estimators=300,
        max_depth=8,
        random_state=42,
        n_jobs=-1,
    )
    model.fit(X_train, y_train)
    return {"model": model, "scaler": None}


def train_xgboost(X_train, y_train):
    model = xgb.XGBRegressor(
        n_estimators=300,
        max_depth=4,
        learning_rate=0.05,
        subsample=0.8,
        random_state=42,
    )
    model.fit(X_train, y_train)
    return {"model": model, "scaler": None}


def train_lightgbm(X_train, y_train):
    model = lgb.LGBMRegressor(
        n_estimators=300,
        max_depth=4,
        learning_rate=0.05,
        subsample=0.8,
        random_state=42,
        verbose=-1,
    )
    model.fit(X_train, y_train)
    return {"model": model, "scaler": None}


def train_svr(X_train, y_train):
    # SVR is sensitive to feature scale, unlike the tree models above,
    # so we standardize the inputs first and keep the scaler for later.
    scaler = StandardScaler()
    X_scaled = scaler.fit_transform(X_train)
    model = SVR(kernel="rbf", C=10, epsilon=0.05)
    model.fit(X_scaled, y_train)
    return {"model": model, "scaler": scaler}


def predict_tabular(bundle, X):
    model = bundle["model"]
    scaler = bundle["scaler"]
    X_in = scaler.transform(X) if scaler is not None else X
    return model.predict(X_in)


# ---------- Sequence models (LSTM, GRU) ----------
# Imported lazily so the tabular-only models don't pay TensorFlow's
# import cost / need it installed if someone trims the image later.

def _build_rnn(layer_type: str, seq_len: int):
    import tensorflow as tf
    from tensorflow.keras import layers, models

    rnn_layer = layers.LSTM if layer_type == "lstm" else layers.GRU

    model = models.Sequential([
        layers.Input(shape=(seq_len, 1)),
        rnn_layer(32, activation="tanh"),
        layers.Dense(16, activation="relu"),
        layers.Dense(1),
    ])
    model.compile(optimizer="adam", loss="mse")
    return model


def train_lstm(X_train, y_train, seq_len=12, epochs=30):
    model = _build_rnn("lstm", seq_len)
    model.fit(X_train, y_train, epochs=epochs, batch_size=16, verbose=0)
    return {"model": model, "scaler": None}


def train_gru(X_train, y_train, seq_len=12, epochs=30):
    model = _build_rnn("gru", seq_len)
    model.fit(X_train, y_train, epochs=epochs, batch_size=16, verbose=0)
    return {"model": model, "scaler": None}


def predict_sequence(bundle, X):
    return bundle["model"].predict(X, verbose=0).flatten()


# ---------- Registry: maps a model name (string) to its functions ----------
# train.py looks up the right functions here based on the --model argument,
# so adding a 7th model later means adding one line here, not editing
# train.py's logic.

TABULAR_MODELS = {
    "random_forest": train_random_forest,
    "xgboost": train_xgboost,
    "lightgbm": train_lightgbm,
    "svr": train_svr,
}

SEQUENCE_MODELS = {
    "lstm": train_lstm,
    "gru": train_gru,
}

ALL_MODELS = list(TABULAR_MODELS.keys()) + list(SEQUENCE_MODELS.keys())
