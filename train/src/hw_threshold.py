"""
hw_threshold.py
---------------
Choosing when to raise an alert.

A model outputs the probability that a heatwave is coming. Where you set the
cut-off is a trade-off: a low cut-off catches more heatwave starts but raises
more false alarms. `sweep` shows that trade-off at every cut-off.

The cut-off only matters when no heatwave is happening yet, because that is when
an alert tells you something new. So everything here is scored on the weeks that
are heatwave-free NOW (the "onset" weeks). For horizons beyond one week, a
positive there is a week that is heatwave-free now and has a heatwave h weeks
later; the heatwave may have begun in between.

HONEST CHOICE OF A CUT-OFF: picking it on the same weeks you then report would
flatter the result. `operating_point` therefore picks the cut-off using only the
predictions up to `calibration_end` and reports performance on the weeks after it.
(With walk-forward retraining, every prediction already comes from a model that
had not seen that week, so both periods are genuinely out-of-sample.)
"""

import numpy as np
import pandas as pd

GRID = np.round(np.arange(0.05, 0.96, 0.05), 2)


def _ratio(a, b):
    return float(a / b) if b else None


def sweep(y, prob, cur, thresholds=GRID) -> pd.DataFrame:
    """One row per cut-off, on the weeks that are heatwave-free now."""
    y, p, cur = np.asarray(y), np.asarray(prob, dtype=float), np.asarray(cur)
    s = cur == 0
    ys, ps = y[s], p[s]
    rows = []
    for t in thresholds:
        alarm = ps >= t
        tp = int((alarm & (ys == 1)).sum())
        fp = int((alarm & (ys == 0)).sum())
        fn = int((~alarm & (ys == 1)).sum())
        tn = int((~alarm & (ys == 0)).sum())
        rows.append({
            "threshold": float(t), "onsets": int(ys.sum()),
            "onsets_caught": tp, "onset_false_alarms": fp,
            "onset_hit_rate": _ratio(tp, tp + fn),
            "onset_false_alarm_rate": _ratio(fp, fp + tn),
            "onset_precision": _ratio(tp, tp + fp),
            "onset_f1": _ratio(2 * tp, 2 * tp + fp + fn),
        })
    return pd.DataFrame(rows)


def choose_threshold(sw: pd.DataFrame):
    """Cut-off with the best onset F1. Ties go to the HIGHER cut-off (fewer
    alarms). If no cut-off scores above zero the model has no usable skill:
    returns (0.5, 0.0, False) instead of an arbitrary extreme."""
    valid = sw.dropna(subset=["onset_f1"])
    if valid.empty or valid["onset_f1"].max() <= 0:
        return 0.5, 0.0, False
    best = valid["onset_f1"].max()
    return float(valid[valid["onset_f1"] >= best - 1e-12]["threshold"].max()), float(best), True


def apply_threshold(y, prob, cur, threshold: float) -> dict:
    return sweep(y, prob, cur, [threshold]).iloc[0].to_dict()


def operating_point(y, prob, cur, dates, calibration_end: str) -> dict:
    """Pick the cut-off on weeks up to calibration_end; report on the weeks after."""
    y, p, cur = np.asarray(y), np.asarray(prob, dtype=float), np.asarray(cur)
    calib = np.asarray(pd.DatetimeIndex(dates) <= pd.Timestamp(calibration_end))
    hold = ~calib
    if calib.sum() == 0 or hold.sum() == 0:
        raise ValueError("calibration_end leaves no weeks on one side; choose a date inside the test period")

    sw_calib = sweep(y[calib], p[calib], cur[calib])
    thr, calib_f1, calibrated = choose_threshold(sw_calib)
    at_thr = apply_threshold(y[hold], p[hold], cur[hold], thr)
    at_half = apply_threshold(y[hold], p[hold], cur[hold], 0.5)
    return {
        "chosen_threshold": thr, "calibrated": calibrated,
        "calib_onsets": int(sw_calib["onsets"].iloc[0]), "calib_f1": calib_f1,
        "hold_onsets": int(at_thr["onsets"]),
        "hold_caught": int(at_thr["onsets_caught"]),
        "hold_false_alarms": int(at_thr["onset_false_alarms"]),
        "hold_precision": at_thr["onset_precision"], "hold_f1": at_thr["onset_f1"],
        "hold_caught_at_0.5": int(at_half["onsets_caught"]),
        "hold_false_alarms_at_0.5": int(at_half["onset_false_alarms"]),
    }
