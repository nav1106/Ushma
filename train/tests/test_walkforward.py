import os
import sys

import numpy as np
import pandas as pd
import pytest

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, "..", "src"))
sys.path.insert(0, HERE)

import hw_data as hd  # noqa: E402
import hw_experiment as hx  # noqa: E402
import hw_models as hmod  # noqa: E402
import hw_threshold as ht  # noqa: E402
from test_hw import synthetic_weekly_files  # noqa: E402


# ---------- folds ----------

def test_folds_partition_the_test_period():
    dates = pd.date_range("2019-01-06", "2026-11-01", freq="W-SUN")
    folds = hx.make_folds(dates, "2021-01-01", 12)
    assert folds[0][0] == pd.Timestamp("2021-01-01")
    assert all(folds[i][1] == folds[i + 1][0] for i in range(len(folds) - 1))   # no gaps or overlaps
    test_dates = dates[dates >= "2021-01-01"]
    counts = [sum(s <= d < e for s, e in folds) for d in test_dates]
    assert set(counts) == {1}                                                   # every week in exactly one fold
    assert len(folds) == 6                                                      # 2021 ... 2026
    assert len(hx.make_folds(dates, "2021-01-01", 0)) == 1


# ---------- walk-forward never touches the period it predicts ----------

def _tabular(tmp_path, name, alter_from=None):
    region = synthetic_weekly_files(tmp_path, (name,))[0]
    path = tmp_path / f"{region}_weekly.csv"
    if alter_from:
        t = pd.read_csv(path, parse_dates=["date"])
        late = t["date"] >= alter_from
        t.loc[late, "heatwave_days"] = 7 - t.loc[late, "heatwave_days"]   # invert the future
        t.loc[late, "above_days"] = 7 - t.loc[late, "above_days"]
        t.loc[late, "anomaly"] = t.loc[late, "anomaly"] + 5.0
        t.to_csv(path, index=False)
    return hd.build_tabular(hd.load_weekly(str(path)), 1)


def test_a_fold_is_unaffected_by_changes_made_after_its_start(tmp_path):
    X, y, _, dts = _tabular(tmp_path, "orig")
    folds = hx.make_folds(dts, "2021-01-01", 12)
    base, fid = hx.walk_forward(hmod.RandomForest, X, y, dts, folds)

    # rewrite history from the START of fold 1 (2022) onward
    X2, y2, _, dts2 = _tabular(tmp_path, "changed", alter_from=folds[1][0])
    changed, fid2 = hx.walk_forward(hmod.RandomForest, X2, y2, dts2, folds)

    first = fid == 0
    assert first.sum() > 40
    assert np.allclose(base[first], changed[fid2 == 0], rtol=0, atol=1e-9)      # fold 0: identical (to 1e-9: multi-threaded forests differ at 1e-16)
    later = fid >= 1
    assert not np.allclose(base[later], changed[fid2 >= 1])      # sanity: the change does matter later


def test_a_folds_own_labels_never_influence_its_predictions(tmp_path):
    """The leak the previous test cannot see: a fold training on the very weeks it
    is asked to predict. Flip every label inside fold 1; fold 1's predictions must
    not move at all, while later folds (which legitimately train on fold 1) may."""
    X, y, _, dts = _tabular(tmp_path, "labels")
    folds = hx.make_folds(dts, "2021-01-01", 12)
    base, fid = hx.walk_forward(hmod.RandomForest, X, y, dts, folds)

    flipped = y.copy()
    in_fold1 = (fid == 1)
    flipped[in_fold1] = 1 - flipped[in_fold1]
    again, fid2 = hx.walk_forward(hmod.RandomForest, X, flipped, dts, folds)

    assert in_fold1.sum() > 40
    scored = (fid == 0) | (fid == 1)                              # rows before the test period have no prediction
    assert np.array_equal(fid, fid2) and np.isfinite(base[scored]).all()
    assert np.allclose(base[scored], again[scored], rtol=0, atol=1e-9)           # folds 0 and 1: untouched
    assert not np.allclose(base[fid >= 2], again[fid2 >= 2])      # sanity: later folds do learn from it


def test_single_fold_matches_the_earlier_single_split(tmp_path):
    X, y, _, dts = _tabular(tmp_path, "single")
    prob, fid = hx.walk_forward(hmod.RandomForest, X, y, dts, hx.make_folds(dts, "2021-01-01", 0))
    train, test = hd.split_by_target(dts, "2021-01-01")
    manual = hmod.RandomForest().fit(X[train], y[train].values).predict_proba(X[test])
    assert np.allclose(prob[test], manual, rtol=0, atol=1e-9) and (fid[test] == 0).all() and (fid[train] == -1).all()


# ---------- threshold sweep ----------

Y = np.array([1, 0, 1, 0, 1, 0])
CUR = np.array([0, 0, 0, 0, 1, 1])
P = np.array([0.9, 0.6, 0.4, 0.1, 0.8, 0.7])      # only the first four weeks (cur == 0) are scored


def test_sweep_matches_a_hand_count():
    sw = ht.sweep(Y, P, CUR, [0.25, 0.5, 0.75]).set_index("threshold")
    assert sw.loc[0.25, ["onsets_caught", "onset_false_alarms"]].tolist() == [2, 1]
    assert sw.loc[0.25, "onset_f1"] == pytest.approx(0.8)
    assert sw.loc[0.5, ["onsets_caught", "onset_false_alarms"]].tolist() == [1, 1]
    assert sw.loc[0.5, "onset_f1"] == pytest.approx(0.5)
    assert sw.loc[0.75, ["onsets_caught", "onset_false_alarms"]].tolist() == [1, 0]
    assert sw.loc[0.75, "onset_f1"] == pytest.approx(2 / 3)
    assert sw.loc[0.25, "onset_false_alarm_rate"] == pytest.approx(0.5)
    assert ht.choose_threshold(ht.sweep(Y, P, CUR, [0.25, 0.5, 0.75]))[0] == 0.25


def test_alarms_never_increase_with_a_higher_cutoff():
    rng = np.random.default_rng(3)
    y, cur, p = rng.integers(0, 2, 400), rng.integers(0, 2, 400), rng.random(400)
    sw = ht.sweep(y, p, cur)
    assert sw["onsets_caught"].is_monotonic_decreasing and sw["onset_false_alarms"].is_monotonic_decreasing
    low, high = ht.apply_threshold(y, p, cur, 0.0), ht.apply_threshold(y, p, cur, 1.01)
    assert low["onset_hit_rate"] == 1.0 and high["onsets_caught"] == 0 and high["onset_false_alarms"] == 0


def test_ties_go_to_the_higher_cutoff_and_no_skill_falls_back():
    tie = pd.DataFrame({"threshold": [0.2, 0.4, 0.6], "onset_f1": [0.5, 0.5, 0.3]})
    assert ht.choose_threshold(tie) == (0.4, 0.5, True)
    no_skill = ht.sweep(Y, np.zeros(6), CUR)           # never raises an alarm
    assert ht.choose_threshold(no_skill) == (0.5, 0.0, False)


# ---------- the cut-off is chosen without seeing the weeks it is judged on ----------

def test_cutoff_ignores_everything_after_calibration_end():
    rng = np.random.default_rng(5)
    dates = pd.date_range("2021-01-03", periods=260, freq="W-SUN")
    cur = rng.integers(0, 2, 260)
    y = np.where(rng.random(260) < 0.3, 1, 0)
    p = np.clip(y * 0.4 + rng.random(260) * 0.6, 0, 1)
    a = ht.operating_point(y, p, cur, dates, "2023-12-31")

    hold = np.asarray(dates > pd.Timestamp("2023-12-31"))
    p2, y2 = p.copy(), y.copy()
    p2[hold] = 1.0 - p2[hold]               # wreck the held-out predictions...
    y2[hold] = 1 - y2[hold]                 # ...and flip the held-out truth
    b = ht.operating_point(y2, p2, cur, dates, "2023-12-31")

    assert a["chosen_threshold"] == b["chosen_threshold"] and a["calib_f1"] == b["calib_f1"]
    assert a["hold_caught"] != b["hold_caught"] or a["hold_false_alarms"] != b["hold_false_alarms"]
    with pytest.raises(ValueError):
        ht.operating_point(y, p, cur, dates, "2030-01-01")      # nothing left to judge on


# ---------- the full run with walk-forward folds ----------

def test_full_run_with_folds_writes_everything(tmp_path):
    region = synthetic_weekly_files(tmp_path, ("r1",))[0]
    out = tmp_path / "res"
    res = hx.run_region(region, str(tmp_path / f"{region}_weekly.csv"), [1, 4],
                        ["random_forest", "gru"], "2021-01-01", 0.5, 2, str(out),
                        retrain_months=12, calibration_end="2023-12-31")
    models = {"persistence", "seasonal", "always_alarm", "random_forest", "gru"}
    m, o = pd.DataFrame(res["metrics"]), pd.DataFrame(res["operating"])
    assert set(m["model"]) == models and len(m) == 2 * 5 and (m["n_folds"] == 5).all()   # 2021-2025
    sw = pd.concat(res["sweep"])
    assert len(sw) == 2 * 5 * len(ht.GRID) and {"threshold", "model", "horizon_weeks"} <= set(sw.columns)
    assert {"chosen_threshold", "hold_caught", "hold_false_alarms", "hold_caught_at_0.5"} <= set(o.columns)
    assert o["chosen_threshold"].between(0.05, 0.95).all()
    rf = pd.read_csv(out / "predictions" / "r1_h1_random_forest.csv")
    assert sorted(rf["fold"].unique()) == [0, 1, 2, 3, 4] and rf["probability"].between(0, 1).all()
    persistence = m[m["model"] == "persistence"]
    assert (persistence["onsets_caught"] == 0).all()
    # "alarm every week" catches every onset and raises every possible false alarm
    always = m[m["model"] == "always_alarm"]
    assert (always["onsets_caught"] == always["onsets"]).all()
    assert (always["onset_false_alarms"] == always["onset_weeks"] - always["onsets"]).all()
    assert o["hold_caught"].map(type).eq(int).all() and o["hold_false_alarms"].map(type).eq(int).all()
    assert "caught@cutoff" in hx.format_operating(res["operating"][:4])
