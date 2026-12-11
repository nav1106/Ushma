"""
replay_alerts.py
----------------
What would the alert rule have done in the past? Replays the REAL rule (src/alert_rules.py) week by
week over the walk-forward predictions the experiment saved, for Random Forest.

    python tools\\replay_alerts.py --results ..\\train\\results_wf --data-dir <weekly_data> --train-src ..\\train\\src

Cut-offs are chosen on target weeks up to --calibration-end (default 2023-12-31) and the replay covers
the weeks AFTER it, as in the experiments. Each weekly "run" uses, for each horizon h, the prediction
made h weeks before its target week.

For each region it reports
  emails           how many alerts the rule would have sent
  naive_weeks      weeks with an onset alert, i.e. how many emails without the once-per-episode rule
  followed         emails after which a heatwave really occurred within the next 4 weeks
  base_rate        how often a heatwave followed within 4 weeks after ANY heatwave-free week
                   (the bar an email has to beat: if it is high, "followed" proves little)
  onsets, warned   heatwave starts in the replay period, and how many had an email in the 4 weeks before
"""

import argparse
import os
import sys

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))
import alert_rules as ar  # noqa: E402

HORIZONS = (1, 2, 4)
LOOKAHEAD = 4
MODEL = "random_forest"


def _load(train_src):
    sys.path.insert(0, train_src)
    from hw_plots import load_predictions
    from hw_threshold import choose_threshold, sweep
    return load_predictions, choose_threshold, sweep


def build_runs(region_preds: pd.DataFrame, cutoffs: dict, calibration_end: str):
    """One forecast-like dict per base week after calibration_end."""
    by_h = {h: g.set_index("target_week").sort_index() for h, g in region_preds.groupby("horizon")}
    weeks = sorted(set(by_h[1].index) - set(pd.date_range("1900-01-01", calibration_end)))
    runs = []
    for t in weeks:
        horizons = []
        for h in HORIZONS:
            target = t + pd.Timedelta(weeks=h)
            if h not in by_h or target not in by_h[h].index:
                continue
            row = by_h[h].loc[target]
            now = bool(row["heatwave_now"])
            cutoff, calibrated = cutoffs[h]
            above = bool(calibrated and row["probability"] >= cutoff)
            horizons.append({"weeks_ahead": h, "target_week_ending": target.date().isoformat(),
                             "heatwave_now": now, "probability": float(row["probability"]),
                             "cutoff": cutoff, "above_cutoff": above, "onset_alert": bool(above and not now),
                             "all_window": {"onsets": 0, "onsets_caught": 0, "onset_false_alarms": 0}})
        if len(horizons) == len(HORIZONS):
            runs.append((t, {"generated_at": t.date().isoformat(), "horizons": horizons}))
    return runs


def replay_region(region_preds: pd.DataFrame, cutoffs: dict, calibration_end: str) -> dict:
    runs = build_runs(region_preds, cutoffs, calibration_end)
    # the heatwave state of every week, from the 1-week-ahead file's truth
    flag = region_preds[region_preds["horizon"] == 1].set_index("target_week")["truth"].sort_index()

    state, emails, naive = None, [], 0
    for t, forecast in runs:
        naive += bool(ar.alerting_horizons(forecast))
        send, _, state, _ = ar.decide(forecast, state)
        if send:
            emails.append(t)

    def heatwave_within(t):
        w = [t + pd.Timedelta(weeks=k) for k in range(1, LOOKAHEAD + 1)]
        return bool(flag.reindex(w).fillna(0).max() >= 1)

    free_weeks = [t for t, _ in runs if flag.get(t, np.nan) == 0]
    base = float(np.mean([heatwave_within(t) for t in free_weeks])) if free_weeks else float("nan")
    period = [t for t, _ in runs]
    onsets = [t for t in period if flag.get(t, 0) == 1 and flag.get(t - pd.Timedelta(weeks=1), 1) == 0]
    warned = [o for o in onsets if any(o - pd.Timedelta(weeks=LOOKAHEAD) <= e < o for e in emails)]
    return {"weeks": len(runs), "emails": len(emails), "naive_weeks": int(naive),
            "followed": sum(heatwave_within(e) for e in emails), "base_rate": base,
            "onsets": len(onsets), "warned": len(warned),
            "years": (period[-1] - period[0]).days / 365.25 if period else 0.0,
            "email_weeks": [e.date().isoformat() for e in emails]}


def main(results, data_dir, train_src, calibration_end):
    load_predictions, choose_threshold, sweep = _load(train_src)
    preds = load_predictions(results, data_dir)
    preds = preds[preds["model"] == MODEL]
    if preds.empty:
        sys.exit(f"No {MODEL} predictions in {results}")
    out = {}
    for region in sorted(preds["region"].unique()):
        rp = preds[preds["region"] == region]
        cutoffs = {}
        for h in HORIZONS:
            g = rp[rp["horizon"] == h].sort_values("target_week")
            calib = g["target_week"] <= pd.Timestamp(calibration_end)
            c = g[calib]
            thr, _, calibrated = choose_threshold(sweep(c["truth"].values, c["probability"].values,
                                                        c["heatwave_now"].values))
            cutoffs[h] = (thr, bool(calibrated))
        out[region] = replay_region(rp, cutoffs, calibration_end)
    return out


def format_report(out: dict) -> str:
    lines = [f"{'region':14s}{'years':>6s}{'emails':>8s}{'per yr':>8s}{'naive':>7s}{'followed':>10s}"
             f"{'base rate':>11s}{'onsets':>8s}{'warned':>8s}"]
    tot = dict(emails=0, naive=0, followed=0, onsets=0, warned=0)
    for region, r in out.items():
        per_year = r["emails"] / r["years"] if r["years"] else float("nan")
        lines.append(f"{region:14s}{r['years']:>6.1f}{r['emails']:>8d}{per_year:>8.1f}{r['naive_weeks']:>7d}"
                     f"{r['followed']:>6d}/{r['emails']:<3d}{r['base_rate']:>10.0%}{r['onsets']:>8d}{r['warned']:>8d}")
        tot["emails"] += r["emails"]; tot["naive"] += r["naive_weeks"]; tot["followed"] += r["followed"]
        tot["onsets"] += r["onsets"]; tot["warned"] += r["warned"]
    lines += ["", f"Total: {tot['emails']} emails (without the once-per-episode rule it would have been {tot['naive']}); "
                  f"{tot['followed']} followed by a heatwave within {LOOKAHEAD} weeks; "
                  f"{tot['warned']} of {tot['onsets']} heatwave starts had an email in the {LOOKAHEAD} weeks before.",
              "'base rate' is how often a heatwave followed within 4 weeks after ANY heatwave-free week: an email "
              "only says something if 'followed' beats it clearly."]
    return "\n".join(lines)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--results", required=True, help="the experiment folder, e.g. ..\\train\\results_wf")
    parser.add_argument("--data-dir", default=None, help="folder with *_weekly.csv (only if predictions lack heatwave_now)")
    parser.add_argument("--train-src", default=os.path.join(HERE, "..", "..", "train", "src"))
    parser.add_argument("--calibration-end", default="2023-12-31")
    args = parser.parse_args()
    print(format_report(main(args.results, args.data_dir, args.train_src, args.calibration_end)))
