"""
hw_plots.py
-----------
ROC curves from the predictions the experiment already saved. Nothing is retrained.

    python src\\hw_plots.py --results results_wf --data-dir C:\\...\\weekly_data

Writes into <results>/plots:
    roc_overall_h<H>.png   every test week; one panel per region, one curve per model
    roc_onset_h<H>.png     only weeks that are heatwave-free NOW: the early-warning question
    roc_summary.csv        the AUC behind every curve

How to read a ROC curve: the horizontal axis is the false alarm rate, the vertical
axis the hit rate, one point per alert cut-off. A curve hugging the top-left corner
is good; the dashed diagonal is a coin toss (AUC 0.5). Two cautions:
  * Persistence ("next week = this week") only outputs 0 or 1, so its "curve" is a
    single point joined by straight lines. On the onset view it never raises an
    alarm, so it sits exactly on the diagonal.
  * The onset curves rest on few events (tens), so they are steppy and noisy.

Predictions saved by older runs do not include the "heatwave_now" column; it is then
rebuilt from the weekly files (--data-dir): the state of the week h weeks earlier.
"""

import argparse
import glob
import os
import re
import sys

import matplotlib

matplotlib.use("Agg")                       # draw to files; no window needed
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from sklearn.metrics import roc_auc_score, roc_curve

ORDER = ["persistence", "seasonal", "always_alarm",
         "random_forest", "xgboost", "rf_xgb_average", "lightgbm", "svm", "lstm", "gru"]
LABEL = {"persistence": "Persistence", "seasonal": "Seasonal", "always_alarm": "Always alarm",
         "random_forest": "Random Forest", "xgboost": "XGBoost", "rf_xgb_average": "RF+XGB average", "lightgbm": "LightGBM",
         "svm": "SVM", "lstm": "LSTM", "gru": "GRU"}
COLOR = {"persistence": "#555555", "seasonal": "#999999", "always_alarm": "#bbbbbb",
         "random_forest": "#1b9e77", "xgboost": "#d95f02", "rf_xgb_average": "#000000", "lightgbm": "#7570b3",
         "svm": "#e7298a", "lstm": "#1f78b4", "gru": "#b15928"}
BASELINES = {"persistence", "seasonal", "always_alarm"}
FILE = re.compile(r"^(?P<region>.+?)_h(?P<h>\d+)_(?P<model>.+)\.csv$")


def _weekly_flags(data_dir: str, region: str) -> pd.Series:
    path = os.path.join(data_dir, f"{region}_weekly.csv")
    if not os.path.exists(path):
        raise FileNotFoundError(f"Need {path} to rebuild the 'heatwave now' flag for {region}")
    w = pd.read_csv(path, parse_dates=["date"])
    w = w[w["n_days"] == 7].set_index("date")
    return (w["heatwave_days"] >= 1).astype(float)


def load_predictions(results_dir: str, data_dir: str | None = None) -> pd.DataFrame:
    frames, flags = [], {}
    for path in sorted(glob.glob(os.path.join(results_dir, "predictions", "*.csv"))):
        m = FILE.match(os.path.basename(path))
        if not m:
            continue
        region, horizon, model = m["region"], int(m["h"]), m["model"]
        df = pd.read_csv(path, parse_dates=["target_week"])
        if "heatwave_now" not in df.columns:
            if data_dir is None:
                raise ValueError("These predictions have no 'heatwave_now' column; "
                                 "pass --data-dir (the folder with the *_weekly.csv files)")
            if region not in flags:
                flags[region] = _weekly_flags(data_dir, region)
            df["heatwave_now"] = flags[region].reindex(
                df["target_week"] - pd.Timedelta(weeks=horizon)).values
        df = df.dropna(subset=["heatwave_now"])
        frames.append(df.assign(region=region, horizon=horizon, model=model))
    if not frames:
        raise FileNotFoundError(f"No prediction files in {os.path.join(results_dir, 'predictions')}")
    return pd.concat(frames, ignore_index=True)


def add_average(preds: pd.DataFrame, members=("random_forest", "xgboost"), name="rf_xgb_average") -> pd.DataFrame:
    """Adds one more 'model': the mean of the members' probabilities, week by week."""
    extra = []
    for (region, horizon), g in preds.groupby(["region", "horizon"]):
        if not all(m in set(g["model"]) for m in members):
            continue
        parts = [g[g["model"] == m].set_index("target_week") for m in members]
        avg = parts[0].copy()
        avg["probability"] = pd.concat([p["probability"] for p in parts], axis=1).mean(axis=1)
        avg = avg.dropna(subset=["probability"]).reset_index()
        extra.append(avg.assign(region=region, horizon=horizon, model=name))
    return pd.concat([preds] + extra, ignore_index=True) if extra else preds


def _auc(y, p):
    return float(roc_auc_score(y, p)) if len(np.unique(y)) == 2 else None


def summarize(preds: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for (region, horizon, model), g in preds.groupby(["region", "horizon", "model"]):
        onset = g[g["heatwave_now"] == 0]
        rows.append({
            "region": region, "horizon_weeks": horizon, "model": model,
            "roc_auc_overall": _auc(g["truth"], g["probability"]),
            "n_weeks": len(g), "positives": int(g["truth"].sum()),
            "roc_auc_onset": _auc(onset["truth"], onset["probability"]),
            "n_heatwave_free_weeks": len(onset), "onsets": int(onset["truth"].sum()),
        })
    return pd.DataFrame(rows)


def _panel(ax, data: pd.DataFrame, title: str):
    for model in [m for m in ORDER if m in set(data["model"])]:
        g = data[data["model"] == model]
        if len(g["truth"].unique()) < 2:
            continue
        fpr, tpr, _ = roc_curve(g["truth"], g["probability"])
        auc = roc_auc_score(g["truth"], g["probability"])
        base = model in BASELINES
        ax.plot(fpr, tpr, color=COLOR[model], lw=1.2 if base else 1.9,
                ls="--" if base else "-", label=f"{LABEL[model]} ({auc:.2f})")
    ax.plot([0, 1], [0, 1], color="black", lw=0.8, ls=":")
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1.01)
    ax.set_xlabel("False alarm rate")
    ax.set_title(title, fontsize=10)
    ax.grid(alpha=0.25)
    ax.legend(loc="lower right", fontsize=7)


def make_plots(results_dir: str, data_dir: str | None = None, out_dir: str | None = None):
    out_dir = out_dir or os.path.join(results_dir, "plots")
    os.makedirs(out_dir, exist_ok=True)
    preds = add_average(load_predictions(results_dir, data_dir))
    summary = summarize(preds)
    summary.to_csv(os.path.join(out_dir, "roc_summary.csv"), index=False)

    files = []
    for horizon in sorted(preds["horizon"].unique()):
        for view in ("overall", "onset"):
            regions = sorted(preds["region"].unique())
            fig, axes = plt.subplots(1, len(regions), figsize=(5.4 * len(regions), 5.2), sharey=True)
            axes = np.atleast_1d(axes)
            for ax, region in zip(axes, regions):
                d = preds[(preds["region"] == region) & (preds["horizon"] == horizon)]
                if view == "onset":
                    d = d[d["heatwave_now"] == 0]
                any_model = d[d["model"] == d["model"].iloc[0]]
                name = region.replace("_", " ").title().replace(" Of ", " of ")
                if view == "overall":
                    title = f"{name}\n{int(any_model['truth'].sum())} heatwave weeks of {len(any_model)}"
                else:
                    title = (f"{name}\n{int(any_model['truth'].sum())} onsets in "
                             f"{len(any_model)} heatwave-free weeks")
                _panel(ax, d, title)
            axes[0].set_ylabel("Hit rate")
            what = ("all test weeks" if view == "overall"
                    else "only weeks that are heatwave-free now (early-warning view)")
            fig.suptitle(f"ROC curves, {horizon} week(s) ahead: {what}. AUC in brackets.", fontsize=11, y=1.04)
            path = os.path.join(out_dir, f"roc_{view}_h{horizon}.png")
            fig.savefig(path, dpi=130, bbox_inches="tight")
            plt.close(fig)
            files.append(path)
    return summary, files


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--results", required=True, help="the experiment's output folder, e.g. results_wf")
    parser.add_argument("--data-dir", default=None, help="folder with the *_weekly.csv files")
    parser.add_argument("--out", default=None)
    args = parser.parse_args()
    try:
        summary, files = make_plots(args.results, args.data_dir, args.out)
    except (FileNotFoundError, ValueError) as e:
        sys.exit(f"Error: {e}")
    print(f"Wrote {len(files)} figures and roc_summary.csv to {os.path.dirname(files[0])}")
    for f in files:
        print("  ", os.path.basename(f))
