"""
hw_experiment.py
----------------
Runs the whole comparison on weekly files:

    python src\\hw_experiment.py --data-dir <folder with *_weekly.csv> --out results

WALK-FORWARD RETRAINING (default, --retrain-months 12)
    From --test-start on, the test period is cut into 12-month folds. For each
    fold every model is retrained on ALL weeks whose target lies before the fold,
    then predicts that fold. This is how the deployed system will behave (it
    retrains as new weeks arrive) and it lets models learn from recent years.
    --retrain-months 0 trains once on the weeks before --test-start (the earlier,
    single-split behaviour).

THRESHOLDS
    The cut-off at which an alert is raised is chosen on the target weeks up to
    --calibration-end and judged on the weeks after it, never on the same weeks.

Baselines scored alongside:
    persistence   next week = this week
    seasonal      how often that time of year was a heatwave week in training
    always_alarm  an alert every single week (the cheapest way to "catch" everything)

Writes  <out>/metrics.csv           pooled out-of-sample scores at --threshold
        <out>/threshold_sweep.csv   hit/false-alarm trade-off at every cut-off
        <out>/operating_points.csv  chosen cut-off and its held-out performance
        <out>/predictions/...       date, truth, probability, fold
"""

import argparse
import glob
import os
import sys
import time

os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "2")   # quiet TensorFlow's start-up messages

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(__file__))
from hw_data import build_sequences, build_tabular, load_weekly
from hw_features import GROUPS, extra_features, load_climate
from hw_metrics import evaluate
from hw_models import (ALL_MODELS, SEQUENCE_MODELS, TABULAR_MODELS, persistence_proba,
                       seasonal_proba)
from hw_threshold import operating_point, sweep

SHOW = ["model", "roc_auc", "pr_auc", "brier", "precision", "recall", "f1",
        "onsets_caught", "onset_false_alarms", "onset_pr_auc"]


def make_folds(target_dates, test_start, retrain_months):
    """[(start, end), ...] covering every target week from test_start on, no overlaps."""
    start = pd.Timestamp(test_start)
    last = pd.DatetimeIndex(target_dates).max()
    if retrain_months <= 0:
        return [(start, last + pd.Timedelta(days=1))]
    folds = []
    while start <= last:
        end = start + pd.DateOffset(months=retrain_months)
        folds.append((start, end))
        start = end
    return folds


def walk_forward(make_model, X, y, dates, folds):
    """For each fold: fit on rows whose TARGET is before the fold, predict the fold."""
    dates = pd.DatetimeIndex(dates)
    prob = np.full(len(dates), np.nan)
    fold_id = np.full(len(dates), -1)
    for k, (start, end) in enumerate(folds):
        train = np.asarray(dates < start)
        test = np.asarray((dates >= start) & (dates < end))
        if not test.any():
            continue
        model = make_model().fit(X[train], y[train].values)
        prob[test] = model.predict_proba(X[test])
        fold_id[test] = k
    return prob, fold_id


def seasonal_walk_forward(dates, y, folds):
    dates = pd.DatetimeIndex(dates)
    prob = np.full(len(dates), np.nan)
    for start, end in folds:
        train = np.asarray(dates < start)
        test = np.asarray((dates >= start) & (dates < end))
        if test.any():
            prob[test] = seasonal_proba(dates[train], y[train].values, dates[test])
    return prob


def run_region(region, path, horizons, models, test_start, threshold, epochs, out_dir,
               retrain_months=12, calibration_end="2023-12-31", feature_group="base",
               all_dfs=None, climate=None):
    df = load_weekly(path)
    extra = None
    if feature_group != "base":
        extra = extra_features(region, all_dfs or {region: df}, feature_group, climate)
    result = {"metrics": [], "sweep": [], "operating": []}

    for h in horizons:
        Xt, yt, ct, dt_t = build_tabular(df, h, extra)
        folds = make_folds(dt_t, test_start, retrain_months)
        first_train = np.asarray(dt_t < folds[0][0])
        if first_train.sum() == 0:
            raise ValueError(f"{region}: no training weeks before test_start={test_start}")
        info = {"region": region, "horizon_weeks": h, "n_folds": len(folds),
                "n_train_first_fold": int(first_train.sum()),
                "train_base_rate": float(yt[first_train].mean())}

        def record(name, prob, y, cur, dates, fold_id):
            keep = ~np.isnan(prob)
            prob, y, cur, dates, fold_id = prob[keep], y[keep], cur[keep], dates[keep], fold_id[keep]
            result["metrics"].append({**info, "model": name, **evaluate(y, prob, cur, threshold)})
            sw = sweep(y, prob, cur)
            for col, val in (("model", name), ("horizon_weeks", h), ("region", region)):
                sw.insert(0, col, val)
            result["sweep"].append(sw)
            result["operating"].append(
                {**info, "model": name, **operating_point(y, prob, cur, dates, calibration_end)})
            pred_dir = os.path.join(out_dir, "predictions")
            os.makedirs(pred_dir, exist_ok=True)
            pd.DataFrame({"target_week": dates, "truth": y, "probability": prob,
                          "fold": fold_id, "heatwave_now": cur}).to_csv(
                os.path.join(pred_dir, f"{region}_h{h}_{name}.csv"), index=False)

        in_test = np.asarray(dt_t >= folds[0][0])
        y_arr, c_arr = yt.values, ct.values
        no_fold = np.full(len(dt_t), -1)

        record("persistence", np.where(in_test, persistence_proba(c_arr), np.nan),
               y_arr, c_arr, dt_t, no_fold)
        record("seasonal", seasonal_walk_forward(dt_t, yt, folds), y_arr, c_arr, dt_t, no_fold)
        # "alarm every week": catches every onset and raises every possible false alarm.
        # A model is only worth having if it does better than this at a similar hit rate.
        record("always_alarm", np.where(in_test, 1.0, np.nan), y_arr, c_arr, dt_t, no_fold)

        for name in [m for m in models if m in TABULAR_MODELS]:
            prob, fid = walk_forward(TABULAR_MODELS[name], Xt, yt, dt_t, folds)
            record(name, prob, y_arr, c_arr, dt_t, fid)

        seq_names = [m for m in models if m in SEQUENCE_MODELS]
        if seq_names:
            Xs, ys, cs, dt_s = build_sequences(df, h)
            folds_s = make_folds(dt_s, test_start, retrain_months)
            for name in seq_names:
                prob, fid = walk_forward(lambda n=name: SEQUENCE_MODELS[n](epochs=epochs),
                                         Xs, ys, dt_s, folds_s)
                record(name, prob, ys.values, cs.values, dt_s, fid)
    return result


def format_metrics(rows):
    t = pd.DataFrame(rows)
    out = t[SHOW].copy()
    out["onsets_caught"] = t["onsets_caught"].astype(str) + "/" + t["onsets"].astype(str)
    return out.to_string(index=False, float_format=lambda v: f"{v:.3f}", na_rep="-")


def format_operating(rows):
    t = pd.DataFrame(rows)
    out = pd.DataFrame({
        "model": t["model"],
        "cutoff": t["chosen_threshold"].where(t["calibrated"], np.nan),
        "calib_f1": t["calib_f1"],
        "caught@cutoff": t["hold_caught"].astype(str) + "/" + t["hold_onsets"].astype(str),
        "false_alarms": t["hold_false_alarms"],
        "caught@0.5": t["hold_caught_at_0.5"].astype(str) + "/" + t["hold_onsets"].astype(str),
        "false_alarms@0.5": t["hold_false_alarms_at_0.5"],
    })
    return out.to_string(index=False, float_format=lambda v: f"{v:.2f}", na_rep="none")


# kept for the earlier tests/scripts that import this name
format_table = format_metrics


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", required=True)
    parser.add_argument("--out", default="results")
    parser.add_argument("--regions", default="all")
    parser.add_argument("--models", default="all")
    parser.add_argument("--horizons", default="1", help="weeks ahead, e.g. 1 or 1,2,4")
    parser.add_argument("--test-start", default="2021-01-01")
    parser.add_argument("--retrain-months", type=int, default=12,
                        help="walk-forward fold length in months; 0 = train once")
    parser.add_argument("--calibration-end", default="2023-12-31",
                        help="cut-offs are chosen on target weeks up to this date")
    parser.add_argument("--threshold", type=float, default=0.5)
    parser.add_argument("--epochs", type=int, default=40)
    parser.add_argument("--features", default="base", choices=GROUPS,
                        help="base = original features; plus = + longer memory and the other "
                             "regions; climate = plus + Nino 3.4 and Dipole Mode Index")
    parser.add_argument("--climate-dir", default=None,
                        help="folder with nina34.anom.data and dmi.had.long.data (for --features climate)")
    args = parser.parse_args()

    files = {os.path.basename(p).replace("_weekly.csv", ""): p
             for p in sorted(glob.glob(os.path.join(args.data_dir, "*_weekly.csv")))}
    if not files:
        sys.exit(f"No *_weekly.csv files in {args.data_dir}")
    regions = list(files) if args.regions == "all" else args.regions.split(",")
    models = ALL_MODELS if args.models == "all" else args.models.split(",")
    horizons = [int(x) for x in args.horizons.split(",")]
    os.makedirs(args.out, exist_ok=True)
    all_dfs = {r: load_weekly(p) for r, p in files.items()}
    climate = None
    if args.features == "climate":
        if not args.climate_dir:
            sys.exit("--features climate needs --climate-dir")
        try:
            climate = load_climate(args.climate_dir)
        except (FileNotFoundError, ValueError) as e:
            sys.exit(f"Error: {e}")
    if args.features != "base" and any(m in SEQUENCE_MODELS for m in models):
        print("Note: LSTM/GRU always use their own 12-week window and ignore the extra features.")
    print(f"Feature set: {args.features}")

    mode = (f"walk-forward, retrained every {args.retrain_months} months"
            if args.retrain_months > 0 else "single split (trained once)")
    print(f"Protocol: {mode}. Cut-offs chosen on weeks up to {args.calibration_end}, "
          f"judged on the weeks after.")

    metrics, sweeps, operating, started = [], [], [], time.time()
    for region in regions:
        t0 = time.time()
        res = run_region(region, files[region], horizons, models, args.test_start, args.threshold,
                         args.epochs, args.out, args.retrain_months, args.calibration_end,
                         args.features, all_dfs, climate)
        metrics += res["metrics"]
        sweeps += res["sweep"]
        operating += res["operating"]
        print(f"\n=== {region}  ({time.time() - t0:.0f}s) ===")
        for h in horizons:
            m = [r for r in res["metrics"] if r["horizon_weeks"] == h]
            o = [r for r in res["operating"] if r["horizon_weeks"] == h]
            r0 = m[0]
            print(f"\nhorizon {h} week(s): {r0['n_folds']} fold(s); first training set "
                  f"{r0['n_train_first_fold']} weeks (heatwave weeks {r0['train_base_rate']:.0%}); "
                  f"test {r0['n_test']} weeks (heatwave weeks {r0['base_rate']:.0%}), "
                  f"{r0['onsets']} onsets")
            print("-- scores over all test weeks, cut-off 0.5 --")
            print(format_metrics(m))
            print(f"-- alert cut-off chosen on weeks up to {args.calibration_end}; "
                  f"results on later weeks ({o[0]['hold_onsets']} onsets) --")
            print(format_operating(o))

    pd.DataFrame(metrics).to_csv(os.path.join(args.out, "metrics.csv"), index=False)
    pd.concat(sweeps).to_csv(os.path.join(args.out, "threshold_sweep.csv"), index=False)
    pd.DataFrame(operating).to_csv(os.path.join(args.out, "operating_points.csv"), index=False)
    print(f"\nDone in {time.time() - started:.0f}s. Wrote metrics.csv, threshold_sweep.csv and "
          f"operating_points.csv in {args.out}")
