"""
features.py
-----------
Turns a single column of weekly SST anomaly values into training data.

Input expected: a CSV with two columns:
    date       (weekly timestamps, sorted ascending)
    anomaly    (SST anomaly in degrees C for that week)

This is the OUTPUT of the preprocessing stage, not the raw OISST file.
The raw NOAA files are a 4D grid (time x zlev x lat x lon) with 4
variables (sst, anom, err, ice) and a fill value marking missing cells.
Preprocessing is responsible for collapsing all of that down to this
simple two-column series per region. See preprocess/ for that step.

However, the raw record does have real gaps -- e.g. a multi-week sea-ice
related gap in Dec 1987-Jan 1988 -- and after spatial averaging those can
surface as missing WEEKS in this series, not just missing grid cells.
load_series() below explicitly detects and fills those, rather than
silently assuming every row is exactly one week after the previous one
(which is what pandas .shift()/.rolling() assume by position, not by date).

Produces two different representations, because the 6 models split into
two families that consume data differently:

  1. TABULAR  -> used by RandomForest, XGBoost, LightGBM, SVR
     Each row = one week. Columns = lag values, rolling stats, calendar
     signals. Target = next week's anomaly.

  2. SEQUENCE -> used by LSTM, GRU
     Each sample = a fixed-length window of consecutive raw anomaly
     values (e.g. the last 12 weeks), shaped as (samples, timesteps, 1).
     Target = the anomaly value right after that window.
"""

import numpy as np
import pandas as pd

LAGS = [1, 2, 4, 8]          # weeks back to look for the tabular models
ROLLING_WINDOWS = [4, 8]     # weeks, for rolling mean/std
SEQ_LEN = 12                 # weeks of history fed to LSTM/GRU per sample
MAX_INTERP_WEEKS = 4         # longer gaps than this still get filled, but a
                             # warning is printed so it's a visible, documented
                             # decision rather than a silent one


def _max_consecutive_gap(is_missing: pd.Series) -> int:
    """Length of the longest run of consecutive missing weeks."""
    if not is_missing.any():
        return 0
    groups = (~is_missing).cumsum()
    run_lengths = is_missing.groupby(groups).sum()
    return int(run_lengths.max())


def load_series(csv_path: str, max_interp_weeks: int = MAX_INTERP_WEEKS) -> pd.DataFrame:
    """
    Read the weekly anomaly series, and make it genuinely regular:
    reindex to a strict weekly calendar so a missing week becomes an
    explicit NaN at its correct date, rather than disappearing and
    silently shifting every later lag/rolling calculation.

    Missing weeks are then filled by time-aware linear interpolation, and
    flagged in a `was_interpolated` column so it's always visible which
    rows are reconstructed rather than observed. A long run of missing
    weeks (longer than max_interp_weeks) still gets filled, but prints a
    warning, since interpolating across e.g. a 5-week gap is a real
    methodological choice that belongs in a report, not something to bury.
    """
    df = pd.read_csv(csv_path, parse_dates=["date"])
    df = df.sort_values("date").reset_index(drop=True)
    df["anomaly"] = df["anomaly"].astype(float)

    full_index = pd.date_range(df["date"].min(), df["date"].max(), freq="W")
    df = df.set_index("date").reindex(full_index)
    df.index.name = "date"

    was_missing = df["anomaly"].isna()
    df["was_interpolated"] = was_missing

    if was_missing.any():
        n_missing = int(was_missing.sum())
        max_gap = _max_consecutive_gap(was_missing)
        print(f"load_series: {n_missing} missing week(s) found, "
              f"longest consecutive gap = {max_gap} week(s)")
        if max_gap > max_interp_weeks:
            print(f"  WARNING: longest gap ({max_gap} weeks) exceeds "
                  f"max_interp_weeks={max_interp_weeks}. Filling it anyway "
                  f"via linear interpolation, but treat this stretch of "
                  f"the series with caution (e.g. exclude it from test "
                  f"windows used to report accuracy).")
        df["anomaly"] = df["anomaly"].interpolate(method="time", limit_direction="both")

    return df.reset_index()


def build_tabular_features(df: pd.DataFrame) -> pd.DataFrame:
    """
    Build the feature table for RandomForest / XGBoost / LightGBM / SVR.

    Each row corresponds to one week t, and contains:
      - lag_k       : the anomaly value k weeks before t
      - rollmean_w  : rolling mean of the anomaly over the past w weeks
      - rollstd_w   : rolling std of the anomaly over the past w weeks
      - weekofyear_sin / weekofyear_cos : encodes "time of year" smoothly
                        so the model knows summer from winter without
                        treating week 52 and week 1 as far apart
      - was_interpolated : 1 if week t's own anomaly value was filled in
                        (missing in the original record), 0 if observed
      - target      : the anomaly value at week t+1 (what we predict)
      - target_was_interpolated : 1 if THAT value (t+1) was filled in --
                        kept alongside target (not as a model input, since
                        a model shouldn't be told in advance whether the
                        answer it's being asked for is real or reconstructed)
                        so evaluation code can choose to exclude those
                        weeks from reported accuracy.
    """
    out = df.copy()

    for lag in LAGS:
        out[f"lag_{lag}"] = out["anomaly"].shift(lag)

    for w in ROLLING_WINDOWS:
        out[f"rollmean_{w}"] = out["anomaly"].shift(1).rolling(w).mean()
        out[f"rollstd_{w}"] = out["anomaly"].shift(1).rolling(w).std()

    week_of_year = out["date"].dt.isocalendar().week.astype(int)
    out["weekofyear_sin"] = np.sin(2 * np.pi * week_of_year / 52)
    out["weekofyear_cos"] = np.cos(2 * np.pi * week_of_year / 52)

    out["was_interpolated"] = out["was_interpolated"].astype(int)

    # target = next week's anomaly (this is what each model learns to predict)
    out["target"] = out["anomaly"].shift(-1)
    out["target_was_interpolated"] = out["was_interpolated"].shift(-1)

    feature_cols = (
        [f"lag_{l}" for l in LAGS]
        + [f"rollmean_{w}" for w in ROLLING_WINDOWS]
        + [f"rollstd_{w}" for w in ROLLING_WINDOWS]
        + ["weekofyear_sin", "weekofyear_cos", "was_interpolated"]
    )

    out = out.dropna(subset=feature_cols + ["target"]).reset_index(drop=True)
    out["target_was_interpolated"] = out["target_was_interpolated"].astype(int)
    return out[["date"] + feature_cols + ["target", "target_was_interpolated"]]


def build_sequences(df: pd.DataFrame, seq_len: int = SEQ_LEN):
    """
    Build overlapping windows for LSTM / GRU.

    Returns:
      X : shape (n_samples, seq_len, 1)  -- seq_len past weeks
      y : shape (n_samples,)             -- the week right after each window
      dates : the date each y corresponds to (for lining up forecasts later)
      y_was_interpolated : 1 if that y value was a filled-in (not observed)
                            week -- same purpose as target_was_interpolated
                            in the tabular path above.
    """
    values = df["anomaly"].values
    dates = df["date"].values
    interp_flags = df["was_interpolated"].astype(int).values

    X, y, y_dates, y_interp = [], [], [], []
    for i in range(len(values) - seq_len):
        X.append(values[i:i + seq_len])
        y.append(values[i + seq_len])
        y_dates.append(dates[i + seq_len])
        y_interp.append(interp_flags[i + seq_len])

    X = np.array(X).reshape(-1, seq_len, 1)
    y = np.array(y)
    return X, y, np.array(y_dates), np.array(y_interp)


def _warn_if_test_targets_interpolated(test_was_interp) -> None:
    n = int(np.asarray(test_was_interp).sum())
    if n > 0:
        print(f"  WARNING: {n} week(s) in the test window have a "
              f"RECONSTRUCTED (interpolated) ground-truth value. Error "
              f"metrics computed over this test window are partly measuring "
              f"how well the model matches an interpolation, not an "
              f"observed value -- worth excluding or reporting separately.")


def tabular_train_test_split(feat_df: pd.DataFrame, test_weeks: int = 26):
    """
    Time-based split: the LAST `test_weeks` weeks are held out for testing.
    We never shuffle time series data -- that would let the model "see the
    future" during training, which is a classic mistake (data leakage).
    """
    train = feat_df.iloc[:-test_weeks]
    test = feat_df.iloc[-test_weeks:]
    feature_cols = [
        c for c in feat_df.columns
        if c not in ("date", "target", "target_was_interpolated")
    ]

    _warn_if_test_targets_interpolated(test["target_was_interpolated"])

    return (
        train[feature_cols], train["target"],
        test[feature_cols], test["target"],
        test["date"],
    )


def sequence_train_test_split(X, y, dates, y_was_interp, test_weeks: int = 26):
    """Same idea as above, but for the 3D sequence arrays."""
    _warn_if_test_targets_interpolated(y_was_interp[-test_weeks:])

    return (
        X[:-test_weeks], y[:-test_weeks],
        X[-test_weeks:], y[-test_weeks:],
        dates[-test_weeks:],
    )
