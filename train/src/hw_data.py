"""
hw_data.py
----------
Turns a weekly file from the detect service into training data for the
question:  "will week t+h contain at least one heatwave day?"

Input columns (processed/{region}_weekly.csv):
    date (week ending Sunday), anomaly (NOAA anom), sst, heatwave_days (0-7),
    above_days (0-7), n_days, provisional_days

Every feature for week t uses only weeks <= t. The label is the state of week
t+h. Only complete weeks (n_days == 7) are used, so the partial first and last
weeks are dropped.
"""

import numpy as np
import pandas as pd

LAGS_ANOM = [0, 1, 2, 4, 8]
LAGS_HW = [0, 1, 2, 4]
LAGS_ABOVE = [0, 1, 2]
SEQ_LEN = 12
SEQ_FEATURES = ["anom", "hw_days", "above_days", "woy_sin", "woy_cos"]


def load_weekly(path: str) -> pd.DataFrame:
    df = pd.read_csv(path, parse_dates=["date"])
    df = df[df["n_days"] == 7].set_index("date").sort_index()
    full = pd.date_range(df.index.min(), df.index.max(), freq="W-SUN")
    df = df.reindex(full)          # a missing week becomes an explicit NaN row
    df.index.name = "date"
    return df


def _heatwave_flag(df: pd.DataFrame) -> pd.Series:
    return (df["heatwave_days"] >= 1).astype(float).where(df["heatwave_days"].notna())


def _run_length(flag: pd.Series) -> pd.Series:
    """Consecutive heatwave weeks ending at each week (0 when not in one)."""
    f = flag.fillna(0)
    group = (f != f.shift()).cumsum()
    return (f.groupby(group).cumsum() * f).where(flag.notna())


def _weeks_since(flag: pd.Series, cap: int = 52) -> pd.Series:
    pos = np.arange(len(flag))
    last = pd.Series(np.where(flag.fillna(0).values == 1, pos, np.nan), index=flag.index).ffill()
    return (pos - last).clip(upper=cap).fillna(cap).where(flag.notna())


def _season(index: pd.DatetimeIndex):
    woy = index.isocalendar().week.values.astype(float)
    return np.sin(2 * np.pi * woy / 52), np.cos(2 * np.pi * woy / 52)


def _feature_frame(df: pd.DataFrame, extra: pd.DataFrame | None = None) -> pd.DataFrame:
    """The feature table for every week. Row t uses only weeks <= t."""
    flag = _heatwave_flag(df)
    f = pd.DataFrame(index=df.index)
    for k in LAGS_ANOM:
        f[f"anom_l{k}"] = df["anomaly"].shift(k)
    for k in LAGS_HW:
        f[f"hwdays_l{k}"] = df["heatwave_days"].shift(k)
    for k in LAGS_ABOVE:
        f[f"above_l{k}"] = df["above_days"].shift(k)
    f["anom_mean4"] = df["anomaly"].rolling(4).mean()
    f["anom_mean8"] = df["anomaly"].rolling(8).mean()
    f["anom_std8"] = df["anomaly"].rolling(8).std()
    f["anom_change2"] = f["anom_l0"] - f["anom_l2"]
    f["hw_run_weeks"] = _run_length(flag)
    f["weeks_since_hw"] = _weeks_since(flag)
    f["woy_sin"], f["woy_cos"] = _season(df.index)
    if extra is not None:
        f = f.join(extra.reindex(f.index))
    return f


def build_tabular(df: pd.DataFrame, horizon: int = 1, extra: pd.DataFrame | None = None):
    """Returns X (features), y (heatwave week at t+h), cur (heatwave week at t),
    target_dates (the week being predicted). All aligned, NaN rows removed.
    `extra` (optional): more feature columns indexed by the same weeks, from hw_features."""
    flag = _heatwave_flag(df)
    f = _feature_frame(df, extra)
    y = flag.shift(-horizon)
    valid = f.notna().all(axis=1) & y.notna() & flag.notna()
    X = f[valid]
    return X, y[valid].astype(int), flag[valid].astype(int), X.index + pd.Timedelta(weeks=horizon)


def build_latest(df: pd.DataFrame):
    """The features of the LAST week in the file, for forecasting the weeks after it.
    Returns (X with one row, that week's date, 1 if that week was a heatwave week else 0).
    Raises ValueError when the last week cannot be used (a gap in the recent weeks)."""
    f = _feature_frame(df)
    flag = _heatwave_flag(df)
    last = df.index[-1]
    row = f.iloc[[-1]]
    if row.isna().any(axis=1).iloc[0] or pd.isna(flag.iloc[-1]):
        raise ValueError(f"The latest week ({last.date()}) has missing inputs, so no forecast can be made from it")
    return row, last, int(flag.iloc[-1])


def build_sequences(df: pd.DataFrame, horizon: int = 1, seq_len: int = SEQ_LEN):
    """Windows of the last `seq_len` weeks for the LSTM and GRU.
    Returns X (n, seq_len, 5), y, cur, target_dates."""
    flag = _heatwave_flag(df)
    s, c = _season(df.index)
    per_week = np.column_stack([
        df["anomaly"].values, df["heatwave_days"].values, df["above_days"].values, s, c])
    n, n_feat = per_week.shape
    windows = np.full((n, seq_len, n_feat), np.nan)
    for i in range(seq_len - 1, n):
        windows[i] = per_week[i - seq_len + 1:i + 1]

    y = flag.shift(-horizon)
    ok = ~np.isnan(windows).any(axis=(1, 2)) & y.notna().values & flag.notna().values
    idx = df.index[ok]
    return windows[ok], y[ok].astype(int), flag[ok].astype(int), idx + pd.Timedelta(weeks=horizon)


def split_by_target(target_dates: pd.DatetimeIndex, test_start: str):
    """Train rows are those whose TARGET week is before test_start, so no
    training label comes from the test period. Test rows are the rest."""
    train = np.asarray(target_dates < pd.Timestamp(test_start))
    return train, ~train
