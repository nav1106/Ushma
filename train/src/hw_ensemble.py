"""
hw_ensemble.py
--------------
Does combining Random Forest and XGBoost beat either one alone? Uses the walk-forward
predictions the experiment already saved. Nothing is retrained.

    python src\\hw_ensemble.py --results results_wf --data-dir C:\\...\\weekly_data

Variants compared (members default to random_forest and xgboost):
    average   the mean of the members' probabilities, one alert cut-off
    and       alert only when BOTH members are above their own cut-offs
    or        alert when EITHER member is above its own cut-off
Cut-offs are always chosen on target weeks up to --calibration-end and judged on the
weeks after, exactly as in the main experiment.

DECISION RULE, fixed before looking at any result: deploy the average only if its
onset ROC-AUC is better than Random Forest alone, with the 90% bootstrap range for the
difference above zero, in MORE THAN HALF of the region-and-horizon cases (5 of 9) and
below zero in none. Otherwise deploy Random Forest alone, which is simpler.

The bootstrap resamples blocks of 8 consecutive weeks (so neighbouring weeks, which
resemble each other, stay together) and recomputes the difference 500 times.
"""

import argparse
import os
import sys

import numpy as np
import pandas as pd
from sklearn.metrics import average_precision_score, brier_score_loss, roc_auc_score

sys.path.insert(0, os.path.dirname(__file__))
from hw_plots import load_predictions
from hw_threshold import apply_threshold, choose_threshold, operating_point, sweep

BLOCK = 8
RESAMPLES = 500
SHORT = {"random_forest": "RF", "xgboost": "XGB", "lightgbm": "LGBM", "svm": "SVM", "lstm": "LSTM", "gru": "GRU"}


def wide(preds: pd.DataFrame, region: str, horizon: int, members) -> pd.DataFrame:
    """One row per target week, one probability column per member, plus truth and heatwave_now."""
    sub = preds[(preds["region"] == region) & (preds["horizon"] == horizon)]
    missing = [m for m in members if m not in set(sub["model"])]
    if missing:
        raise ValueError(f"No saved predictions for {missing} ({region}, {horizon} weeks)")
    base = sub[sub["model"] == members[0]][["target_week", "truth", "heatwave_now"]]
    frame = base.set_index("target_week")
    for m in members:
        frame[m] = sub[sub["model"] == m].set_index("target_week")["probability"]
    return frame.dropna().sort_index().reset_index()


def _auc(y, p):
    return float(roc_auc_score(y, p)) if len(np.unique(y)) == 2 else None


def block_bootstrap_diff(y, cur, p_a, p_b, block=BLOCK, resamples=RESAMPLES, seed=0):
    """Mean and 90% range of AUC(a) - AUC(b) on weeks that are heatwave-free now."""
    y, cur, p_a, p_b = map(np.asarray, (y, cur, p_a, p_b))
    n = len(y)
    rng = np.random.default_rng(seed)
    n_blocks = int(np.ceil(n / block))
    diffs = []
    for _ in range(resamples):
        starts = rng.integers(0, max(n - block, 0) + 1, n_blocks)
        idx = np.concatenate([np.arange(s, min(s + block, n)) for s in starts])[:n]
        keep = cur[idx] == 0
        yy = y[idx][keep]
        if len(np.unique(yy)) < 2:
            continue
        diffs.append(roc_auc_score(yy, p_a[idx][keep]) - roc_auc_score(yy, p_b[idx][keep]))
    if not diffs:
        return None, None, None
    return float(np.mean(diffs)), float(np.percentile(diffs, 5)), float(np.percentile(diffs, 95))


def verdict(lo, hi):
    if lo is None:
        return "n/a"
    return "better" if lo > 0 else "worse" if hi < 0 else "same"


def rule_at_holdout(y, probs: dict, cur, dates, calibration_end, how):
    """'and' / 'or' of members, each at the cut-off it earned on the calibration weeks."""
    dates = pd.DatetimeIndex(dates)
    calib = np.asarray(dates <= pd.Timestamp(calibration_end))
    hold = ~calib
    cutoffs = {m: choose_threshold(sweep(y[calib], p[calib], cur[calib]))[0] for m, p in probs.items()}
    votes = np.column_stack([probs[m] >= cutoffs[m] for m in probs])
    alarm = votes.all(axis=1) if how == "and" else votes.any(axis=1)
    return cutoffs, apply_threshold(y[hold], alarm.astype(float)[hold], cur[hold], 0.5)


def analyse(results_dir, data_dir=None, members=("random_forest", "xgboost"),
            calibration_end="2023-12-31", resamples=RESAMPLES):
    members = list(members)
    preds = load_predictions(results_dir, data_dir)
    cases, alerts = [], []
    for region in sorted(preds["region"].unique()):
        for horizon in sorted(preds["horizon"].unique()):
            w = wide(preds, region, horizon, members)
            y, cur, dates = w["truth"].values, w["heatwave_now"].values, w["target_week"]
            probs = {m: w[m].values for m in members}
            probs["average"] = w[members].mean(axis=1).values
            onset = cur == 0

            row = {"region": region, "horizon_weeks": horizon}
            for name, p in probs.items():
                row[f"onset_auc_{name}"] = _auc(y[onset], p[onset])
                row[f"auc_{name}"] = _auc(y, p)
                row[f"pr_auc_{name}"] = float(average_precision_score(y, p))
                row[f"brier_{name}"] = float(brier_score_loss(y, p))
            for m in members:
                mean, lo, hi = block_bootstrap_diff(y, cur, probs["average"], probs[m], resamples=resamples)
                row.update({f"diff_vs_{m}": mean, f"diff_vs_{m}_lo": lo, f"diff_vs_{m}_hi": hi,
                            f"verdict_vs_{m}": verdict(lo, hi)})
            cases.append(row)

            base = {"region": region, "horizon_weeks": horizon}
            for name, p in probs.items():
                op = operating_point(y, p, cur, dates, calibration_end)
                alerts.append({**base, "variant": name, "cutoff": op["chosen_threshold"],
                               "onsets": op["hold_onsets"], "caught": op["hold_caught"],
                               "false_alarms": op["hold_false_alarms"]})
            for how in ("and", "or"):
                cutoffs, res = rule_at_holdout(y, {m: probs[m] for m in members}, cur, dates,
                                               calibration_end, how)
                alerts.append({**base, "variant": how, "cutoff": "/".join(f"{c:.2f}" for c in cutoffs.values()),
                               "onsets": int(res["onsets"]), "caught": int(res["onsets_caught"]),
                               "false_alarms": int(res["onset_false_alarms"])})
            hold = np.asarray(pd.DatetimeIndex(dates) > pd.Timestamp(calibration_end))
            always = apply_threshold(y[hold], np.ones(int(hold.sum())), cur[hold], 0.5)
            alerts.append({**base, "variant": "always_alarm", "cutoff": "-", "onsets": int(always["onsets"]),
                           "caught": int(always["onsets_caught"]), "false_alarms": int(always["onset_false_alarms"])})
    cases, alerts = pd.DataFrame(cases), pd.DataFrame(alerts)
    return cases, alerts


def pooled(alerts: pd.DataFrame) -> pd.DataFrame:
    g = alerts.groupby(["horizon_weeks", "variant"], sort=False)[["onsets", "caught", "false_alarms"]].sum()
    g["precision"] = g["caught"] / (g["caught"] + g["false_alarms"]).replace(0, np.nan)
    return g.reset_index()


def decision(cases: pd.DataFrame, reference="random_forest", min_better=None):
    v = cases[f"verdict_vs_{reference}"]
    min_better = len(v) // 2 + 1 if min_better is None else min_better      # more than half
    better, worse = int((v == "better").sum()), int((v == "worse").sum())
    return {"better": better, "same": int((v == "same").sum()), "worse": worse,
            "cases": len(v), "deploy_average": better >= min_better and worse == 0}


def format_report(cases, alerts, members) -> str:
    a, b = members[0], members[1]
    la, lb = SHORT.get(a, a[:8]), SHORT.get(b, b[:8])
    out = ["", "THRESHOLD-FREE (all 2021+ test weeks, heatwave-free-now weeks only): onset ROC-AUC",
           f"{'region':14s}{'wk':>3s}  {la:>8s} {lb:>8s} {'average':>8s}   {'average - ' + la + ' [90% range]':<34s}{'average - ' + lb + ' [90% range]'}"]
    for _, r in cases.iterrows():
        def d(m):
            k = f"diff_vs_{m}"
            return (f"{r[k]:+.3f} [{r[k + '_lo']:+.3f},{r[k + '_hi']:+.3f}] {r['verdict_vs_' + m]:>6s}"
                    if r[k] is not None and not pd.isna(r[k]) else "n/a")
        out.append(f"{r['region']:14s}{r['horizon_weeks']:>3d}  {r['onset_auc_' + a]:>8.3f} {r['onset_auc_' + b]:>8.3f} "
                   f"{r['onset_auc_average']:>8.3f}   {d(a):<34s}{d(b)}")
    out += ["", "ALERT LEVEL (cut-offs chosen on weeks up to the calibration date; later weeks, pooled over regions)",
            "caught = heatwave onsets warned about, FA = false alarms, share = alarms that were real"]
    for h, part in pooled(alerts).groupby("horizon_weeks", sort=True):
        out.append(f"-- {h} week(s) ahead --")
        for _, r in part.iterrows():
            share = f"{r['precision']:.0%}" if not pd.isna(r["precision"]) else "-"
            out.append(f"  {r['variant']:13s} caught {int(r['caught']):3d}/{int(r['onsets']):3d}   "
                       f"FA {int(r['false_alarms']):3d}   share {share}")
    d = decision(cases, a)
    out += ["", "DECISION RULE (set before seeing results): deploy the average only if it beats "
            f"{a} in more than half of the cases and is worse in none.",
            f"Average vs {a}: better in {d['better']}, same in {d['same']}, worse in {d['worse']} of {d['cases']} cases.",
            "=> " + (f"the average passes the rule." if d["deploy_average"]
                     else f"the average does NOT pass the rule: deploy {a} alone.")]
    return "\n".join(out)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--results", required=True)
    parser.add_argument("--data-dir", default=None)
    parser.add_argument("--members", default="random_forest,xgboost")
    parser.add_argument("--calibration-end", default="2023-12-31")
    args = parser.parse_args()
    members = args.members.split(",")
    try:
        cases, alerts = analyse(args.results, args.data_dir, members, args.calibration_end)
    except (FileNotFoundError, ValueError) as e:
        sys.exit(f"Error: {e}")
    print(format_report(cases, alerts, members))
    cases.to_csv(os.path.join(args.results, "ensemble_cases.csv"), index=False)
    alerts.to_csv(os.path.join(args.results, "ensemble_alerts.csv"), index=False)
    print(f"\nWrote ensemble_cases.csv and ensemble_alerts.csv in {args.results}")
