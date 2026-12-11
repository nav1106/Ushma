"""
training.py
-----------
Trains the deployed model (Random Forest) for one region and turns it into a forecast.

For each horizon (weeks ahead) it does four things:

 1. WALK-FORWARD PREDICTIONS for the last OOS_YEARS years of target weeks. Each
    12-month fold is predicted by a model trained only on weeks whose TARGET lies
    before that fold, so every probability is genuinely out-of-sample.
 2. THE ALERT CUT-OFF is chosen from those predictions (best onset F1).
      * `cutoff`       uses the whole window. This is the one deployed.
      * `eval_cutoff`  uses only the window up to the last HOLD_WEEKS weeks, so the
                       last HOLD_WEEKS weeks can honestly show how the procedure does
                       (this is the same "choose early, judge later" rule as the
                       experiments).
 3. THE FINAL MODEL is fitted on every labelled week.
 4. THE FORECAST is that model applied to the features of the latest complete week.

Only weeks from TRAIN_START on are used: the experiments showed the 1980s data
did not help.
"""

import datetime as dt

import numpy as np
import pandas as pd

from hw_data import build_latest, build_tabular
from hw_metrics import evaluate
from hw_models import RandomForest
from hw_threshold import choose_threshold, sweep

MODEL_NAME = "random_forest"
TRAIN_START = "1991-01-01"
HORIZONS = (1, 2, 4)
OOS_YEARS = 4          # out-of-sample window used to pick and judge the cut-off
HOLD_WEEKS = 52        # the newest weeks used to judge the procedure honestly
FOLD_MONTHS = 12
MIN_TRAIN_WEEKS = 500  # below this the model is not worth fitting


def restrict(df: pd.DataFrame, train_start: str = TRAIN_START) -> pd.DataFrame:
    return df[df.index >= pd.Timestamp(train_start)]


def oos_predictions(X, y, dates, start, months: int = FOLD_MONTHS, model_factory=RandomForest):
    """Out-of-sample probability for every target week from `start` on (NaN before it)."""
    dates = pd.DatetimeIndex(dates)
    yv = np.asarray(y)
    prob = np.full(len(dates), np.nan)
    fold_start, last = pd.Timestamp(start), dates.max()
    while fold_start <= last:
        fold_end = fold_start + pd.DateOffset(months=months)
        train = np.asarray(dates < fold_start)
        test = np.asarray((dates >= fold_start) & (dates < fold_end))
        if test.any():
            if len(np.unique(yv[train])) < 2:
                raise ValueError("Training weeks before the first fold contain only one outcome")
            prob[test] = model_factory().fit(X[train], yv[train]).predict_proba(X[test])
        fold_start = fold_end
    return prob


def _scores(y, p, cur, cutoff):
    m = evaluate(y, p, cur, cutoff)
    free = m["onset_weeks"] - m["onsets"]
    return {
        "weeks": m["n_test"], "onset_weeks": m["onset_weeks"], "onsets": m["onsets"],
        "onsets_caught": m["onsets_caught"], "onset_false_alarms": m["onset_false_alarms"],
        "always_alarm_false_alarms": free,
        "roc_auc": m["roc_auc"], "onset_roc_auc": m["onset_roc_auc"], "brier": m["brier"],
    }


def train_horizon(df: pd.DataFrame, horizon: int, oos_years: int = OOS_YEARS,
                  hold_weeks: int = HOLD_WEEKS, model_factory=RandomForest) -> dict:
    X, y, cur, dates = build_tabular(df, horizon)
    if len(X) < MIN_TRAIN_WEEKS:
        raise ValueError(f"Only {len(X)} usable weeks for a {horizon}-week forecast; need {MIN_TRAIN_WEEKS}")
    dates = pd.DatetimeIndex(dates)
    last_target = dates.max()
    start = last_target - pd.DateOffset(years=oos_years)
    prob = oos_predictions(X, y, dates, start, model_factory=model_factory)

    window = ~np.isnan(prob)
    yw, pw, cw, dw = y.values[window], prob[window], cur.values[window], dates[window]
    hold = np.asarray(dw > last_target - pd.Timedelta(weeks=hold_weeks))
    calib = ~hold
    if calib.sum() == 0 or hold.sum() == 0:
        raise ValueError("The out-of-sample window is too short to split into calibration and hold-out")

    cutoff, f1_all, calibrated = choose_threshold(sweep(yw, pw, cw))
    eval_cutoff, f1_calib, eval_calibrated = choose_threshold(sweep(yw[calib], pw[calib], cw[calib]))

    model = model_factory().fit(X, y.values)
    x_now, week, heatwave_now = build_latest(df)
    probability = float(model.predict_proba(x_now)[0])

    above = bool(calibrated and probability >= cutoff)
    return {
        "weeks_ahead": horizon,
        "based_on_week_ending": week.date().isoformat(),
        "target_week_ending": (week + pd.Timedelta(weeks=horizon)).date().isoformat(),
        "heatwave_now": bool(heatwave_now),
        "probability": probability,
        "cutoff": cutoff, "cutoff_calibrated": bool(calibrated),
        "above_cutoff": above,
        # an alert says something new only when no heatwave is happening yet
        "onset_alert": bool(above and not heatwave_now),
        "n_train_weeks": int(len(X)),
        "train_start": df.index.min().date().isoformat(),
        "oos_window": {"start": dw.min().date().isoformat(), "end": dw.max().date().isoformat(),
                       "weeks": int(window.sum())},
        "all_window": {**_scores(yw, pw, cw, cutoff), "cutoff": cutoff},
        "hold_out": {**_scores(yw[hold], pw[hold], cw[hold], eval_cutoff),
                     "cutoff": eval_cutoff, "cutoff_calibrated": bool(eval_calibrated),
                     "start": dw[hold].min().date().isoformat(), "end": dw[hold].max().date().isoformat()},
    }


def run_region(region: str, df: pd.DataFrame, horizons=HORIZONS, now: dt.datetime | None = None,
               train_start: str = TRAIN_START, model_factory=RandomForest) -> dict:
    """Everything the service publishes for one region."""
    now = now or dt.datetime.now(dt.timezone.utc)
    df = restrict(df, train_start)
    if df.empty:
        raise ValueError(f"{region}: no weeks on or after {train_start}")
    results = [train_horizon(df, h, model_factory=model_factory) for h in horizons]
    provisional = int(df["provisional_days"].iloc[-1]) if "provisional_days" in df and \
        pd.notna(df["provisional_days"].iloc[-1]) else None
    return {
        "region": region,
        "generated_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "model": MODEL_NAME,
        "based_on_week_ending": results[0]["based_on_week_ending"],
        "provisional_days_in_that_week": provisional,
        "horizons": results,
        "note": ("`probability` is the model's score for a heatwave in the target week. It ranks risk but is NOT a "
                 "calibrated chance (the model is trained with balanced classes). onset_alert is true only when "
                 "the probability is at or above the cut-off AND no heatwave is happening now. "
                 "hold_out shows how the cut-off procedure did on the newest weeks it did not choose "
                 "the cut-off from."),
    }
