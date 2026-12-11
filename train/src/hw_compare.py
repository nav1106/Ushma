"""
hw_compare.py
-------------
Did the new features help? Compares two walk-forward runs on the same test weeks.

    python src\\hw_compare.py --old results_wf --new results_plus --data-dir <weekly_data>

For each model, region and horizon: ROC-AUC on weeks that are heatwave-free NOW (the
early-warning question) for old and new, and the difference with a 90% block-bootstrap
range (same method as hw_ensemble.py).

DECISION RULE, fixed before any run: the new features are adopted for the deployed
model (Random Forest) only if they are better in MORE THAN HALF of the 9 region-and-
horizon cases (5 of 9) and worse in NONE. Otherwise the original features stay.
Other models are shown for information and do not decide.
"""

import argparse
import os
import sys

import numpy as np
import pandas as pd
from sklearn.metrics import roc_auc_score

sys.path.insert(0, os.path.dirname(__file__))
from hw_ensemble import block_bootstrap_diff, verdict
from hw_plots import load_predictions

DEPLOYED = "random_forest"


def _auc(y, p):
    return float(roc_auc_score(y, p)) if len(np.unique(y)) == 2 else float("nan")


def compare(old_dir, new_dir, data_dir=None, models=("random_forest", "xgboost", "lightgbm"),
            resamples=500):
    old = load_predictions(old_dir, data_dir)
    new = load_predictions(new_dir, data_dir)
    rows = []
    for model in models:
        for region in sorted(old["region"].unique()):
            for h in sorted(old["horizon"].unique()):
                sel = lambda d: d[(d["model"] == model) & (d["region"] == region) & (d["horizon"] == h)]
                a, b = sel(old), sel(new)
                if a.empty or b.empty:
                    continue
                m = a.merge(b, on="target_week", suffixes=("_o", "_n")).sort_values("target_week")
                y, cur = m["truth_o"].values, m["heatwave_now_o"].values
                mean, lo, hi = block_bootstrap_diff(y, cur, m["probability_n"].values,
                                                    m["probability_o"].values, resamples=resamples)
                on = cur == 0
                rows.append({"model": model, "region": region, "horizon_weeks": h,
                             "onset_auc_old": _auc(y[on], m["probability_o"].values[on]),
                             "onset_auc_new": _auc(y[on], m["probability_n"].values[on]),
                             "diff": mean, "lo": lo, "hi": hi, "verdict": verdict(lo, hi),
                             "n_weeks": len(m)})
    return pd.DataFrame(rows)


def decision(cases: pd.DataFrame, model=DEPLOYED):
    v = cases[cases["model"] == model]["verdict"]
    better, worse = int((v == "better").sum()), int((v == "worse").sum())
    return {"better": better, "same": int((v == "same").sum()), "worse": worse, "cases": len(v),
            "adopt": len(v) > 0 and better >= len(v) // 2 + 1 and worse == 0}


def format_report(cases: pd.DataFrame, what: str = "features") -> str:
    out = []
    for model, part in cases.groupby("model", sort=False):
        out += ["", f"{model}: onset ROC-AUC, old {what} vs new {what}",
                f"{'region':14s}{'wk':>3s}  {'old':>6s} {'new':>6s}   new - old [90% range]"]
        for _, r in part.iterrows():
            rng = f"{r['diff']:+.3f} [{r['lo']:+.3f},{r['hi']:+.3f}] {r['verdict']}" if not pd.isna(r["diff"]) else "n/a"
            out.append(f"{r['region']:14s}{r['horizon_weeks']:>3d}  {r['onset_auc_old']:>6.3f} {r['onset_auc_new']:>6.3f}   {rng}")
        out.append(f"   mean change: {(part['onset_auc_new'] - part['onset_auc_old']).mean():+.3f}")
    d = decision(cases)
    out += ["", f"DECISION RULE (set before running): adopt the new {what} only if they beat the old ones "
            f"for {DEPLOYED} in more than half of the cases and are worse in none.",
            f"{DEPLOYED}: better in {d['better']}, same in {d['same']}, worse in {d['worse']} of {d['cases']} cases.",
            "=> " + (f"the new {what} PASS the rule." if d["adopt"]
                     else f"the new {what} do NOT pass the rule: keep the old {what}.")]
    return "\n".join(out)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--old", required=True)
    parser.add_argument("--new", required=True)
    parser.add_argument("--data-dir", default=None)
    parser.add_argument("--models", default="random_forest,xgboost,lightgbm")
    parser.add_argument("--what", default="features", help="what changed, for the wording: features, data ...")
    args = parser.parse_args()
    try:
        cases = compare(args.old, args.new, args.data_dir, args.models.split(","))
    except (FileNotFoundError, ValueError) as e:
        sys.exit(f"Error: {e}")
    print(format_report(cases, args.what))
    cases.to_csv(os.path.join(args.new, "feature_comparison.csv"), index=False)
    print(f"\nWrote feature_comparison.csv in {args.new}")
