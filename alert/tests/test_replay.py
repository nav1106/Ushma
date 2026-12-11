import os
import sys

import numpy as np
import pandas as pd
import pytest

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, "..", "src"))
sys.path.insert(0, os.path.join(HERE, "..", "tools"))
TRAIN_SRC = os.path.join(HERE, "..", "..", "train", "src")
if not os.path.isdir(TRAIN_SRC):
    pytest.skip("train folder not next to alert", allow_module_level=True)

import replay_alerts as rp  # noqa: E402


def make_preds(tmp_path, probability_fn, region="r"):
    """Saved-prediction files like the experiment writes. Heatwave in weeks 60-75 and 120-140 of a 200-week run."""
    weeks = pd.date_range("2022-01-02", periods=220, freq="W-SUN")
    flag = np.zeros(len(weeks))
    flag[60:76] = 1
    flag[120:141] = 1
    folder = tmp_path / "predictions"
    folder.mkdir()
    for h in rp.HORIZONS:
        tw = weeks[h:]
        truth = flag[h:]
        now = flag[:-h]
        prob = np.array([probability_fn(i + h, flag) for i in range(len(tw))])
        pd.DataFrame({"target_week": tw, "truth": truth, "probability": prob,
                      "heatwave_now": now}).to_csv(folder / f"{region}_h{h}_random_forest.csv", index=False)
    return weeks, flag


def good_model(i, flag):
    """Probability rises for the 3 weeks before each heatwave starts, stays high during it."""
    if flag[i] == 1:
        return 0.95
    return 0.9 if (i < len(flag) - 4 and flag[min(i + 1, len(flag) - 1)] == 1) or \
        (i + 3 < len(flag) and flag[i + 3] == 1) else 0.05


def test_replay_sends_one_email_per_heatwave_start(tmp_path):
    weeks, flag = make_preds(tmp_path, good_model)
    out = rp.main(str(tmp_path), None, TRAIN_SRC, "2023-09-30")
    r = out["r"]
    assert r["onsets"] == 1 and r["warned"] == 1            # one heatwave start after the calibration date
    assert r["emails"] == 1                                  # the repeated warnings of one event collapse to one email
    assert r["naive_weeks"] > r["emails"]                    # without the rule there would be several
    assert r["followed"] == 1


def test_a_model_that_always_says_zero_sends_nothing(tmp_path):
    make_preds(tmp_path, lambda i, flag: 0.0)
    out = rp.main(str(tmp_path), None, TRAIN_SRC, "2023-09-30")
    assert out["r"]["emails"] == 0 and out["r"]["warned"] == 0


def test_base_rate_is_reported_so_a_good_looking_hit_rate_can_be_judged(tmp_path):
    make_preds(tmp_path, good_model)
    r = rp.main(str(tmp_path), None, TRAIN_SRC, "2023-09-30")["r"]
    assert 0 < r["base_rate"] < 1


def test_report_has_totals(tmp_path):
    make_preds(tmp_path, good_model)
    text = rp.format_report(rp.main(str(tmp_path), None, TRAIN_SRC, "2023-09-30"))
    assert "Total:" in text and "base rate" in text


def test_no_random_forest_predictions_is_an_error(tmp_path):
    make_preds(tmp_path, good_model)
    for f in (tmp_path / "predictions").iterdir():
        f.rename(f.with_name(f.name.replace("random_forest", "svm")))
    with pytest.raises(SystemExit):
        rp.main(str(tmp_path), None, TRAIN_SRC, "2023-09-30")
