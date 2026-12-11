"""
hw_metrics.py
-------------
Two views of how well a model predicts "heatwave week next":

OVERALL        every test week. Persistence looks strong here, because
               heatwaves last for weeks and "same as now" is usually right.

ONSET          only test weeks that are heatwave-free NOW. A heatwave week among
               them is a heatwave that is not yet happening, which is what an
               early-warning system is for. At a horizon of 1 week that is exactly a
               heatwave START. At longer horizons it is a week that is heatwave-free
               now and has a heatwave h weeks later; the heatwave may have begun in
               between. Persistence scores zero here by construction.
    onsets             starts that happened
    onsets_caught      starts the model warned about one horizon ahead
    onset_hit_rate     caught / onsets
    onset_false_alarms weeks the model warned although no heatwave followed
    onset_false_alarm_rate  false alarms / heatwave-free weeks that stayed free
"""

import numpy as np
from sklearn.metrics import average_precision_score, brier_score_loss, roc_auc_score


def _auc(y, p, fn):
    y = np.asarray(y)
    return float(fn(y, p)) if len(np.unique(y)) == 2 else None


def _ratio(a, b):
    return float(a / b) if b else None


def evaluate(y_true, prob, cur, threshold: float = 0.5) -> dict:
    y, p, cur = np.asarray(y_true), np.asarray(prob, dtype=float), np.asarray(cur)
    pred = p >= threshold

    tp, fp = int(((pred == 1) & (y == 1)).sum()), int(((pred == 1) & (y == 0)).sum())
    fn, tn = int(((pred == 0) & (y == 1)).sum()), int(((pred == 0) & (y == 0)).sum())
    precision, recall = _ratio(tp, tp + fp), _ratio(tp, tp + fn)
    f1 = _ratio(2 * tp, 2 * tp + fp + fn)

    out = {
        "n_test": int(len(y)), "positives": int(y.sum()), "base_rate": float(y.mean()),
        "accuracy": float((pred == y).mean()), "precision": precision, "recall": recall, "f1": f1,
        "roc_auc": _auc(y, p, roc_auc_score), "pr_auc": _auc(y, p, average_precision_score),
        "brier": float(brier_score_loss(y, np.clip(p, 0, 1))),
    }

    s = cur == 0                                   # weeks that are heatwave-free now
    ys, ps = y[s], pred[s]
    onsets = int(ys.sum())
    caught = int(((ps == 1) & (ys == 1)).sum())
    false_alarms = int(((ps == 1) & (ys == 0)).sum())
    out.update({
        "onset_weeks": int(s.sum()), "onsets": onsets, "onsets_caught": caught,
        "onset_hit_rate": _ratio(caught, onsets),
        "onset_false_alarms": false_alarms,
        "onset_false_alarm_rate": _ratio(false_alarms, int((ys == 0).sum())),
        "onset_pr_auc": _auc(ys, p[s], average_precision_score),
        "onset_roc_auc": _auc(ys, p[s], roc_auc_score),
    })
    return out
