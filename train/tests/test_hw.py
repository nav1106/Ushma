import os
import sys

import numpy as np
import pandas as pd
import pytest

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, "..", "src"))
DETECT_SRC = os.path.abspath(os.path.join(HERE, "..", "..", "detect", "src"))

import hw_data as hd  # noqa: E402
import hw_experiment as hx  # noqa: E402
import hw_metrics as hm  # noqa: E402
import hw_models as hmod  # noqa: E402


def weekly(hw_days, anomaly=None, start="2000-01-02", n_days=None):
    """A small hand-made weekly table in the detect service's format."""
    n = len(hw_days)
    idx = pd.date_range(start, periods=n, freq="W-SUN")
    return pd.DataFrame({
        "date": idx,
        "anomaly": anomaly if anomaly is not None else np.linspace(0, 1, n),
        "sst": 28.0, "heatwave_days": hw_days, "above_days": hw_days,
        "n_days": 7 if n_days is None else n_days, "provisional_days": 0,
    })


def to_df(table, tmp_path, name="r_weekly.csv"):
    path = tmp_path / name
    table.to_csv(path, index=False)
    return hd.load_weekly(str(path))


# ---------- labels and features ----------

def test_label_is_next_weeks_state_and_current_is_this_weeks(tmp_path):
    hw = [0] * 10 + [3, 5, 0, 0, 2] + [0] * 10
    df = to_df(weekly(hw), tmp_path)
    X, y, cur, target_dates = hd.build_tabular(df, horizon=1)
    flags = pd.Series([int(v >= 1) for v in hw], index=df.index)
    assert (cur == flags.loc[cur.index]).all()
    assert (y.values == flags.shift(-1).loc[y.index].astype(int).values).all()
    assert (target_dates == X.index + pd.Timedelta(weeks=1)).all()
    # horizon 3: the label is three weeks ahead
    _, y3, _, _ = hd.build_tabular(df, horizon=3)
    assert (y3.values == flags.shift(-3).loc[y3.index].astype(int).values).all()


def test_features_never_use_future_weeks(tmp_path):
    rng = np.random.default_rng(0)
    hw = list(rng.integers(0, 3, 60))
    base = weekly(hw, anomaly=list(rng.normal(size=60)))
    changed = base.copy()
    changed.loc[40:, ["anomaly", "heatwave_days", "above_days"]] = 9.0   # alter the future
    df_a, df_b = to_df(base, tmp_path, "a.csv"), to_df(changed, tmp_path, "b.csv")
    Xa, _, _, _ = hd.build_tabular(df_a)
    Xb, _, _, _ = hd.build_tabular(df_b)
    cutoff = df_a.index[39]
    same = Xa.index[Xa.index <= cutoff]
    pd.testing.assert_frame_equal(Xa.loc[same], Xb.loc[same])
    # same property for the sequence windows
    Sa, *_ = hd.build_sequences(df_a)
    Sb, *_ = hd.build_sequences(df_b)
    keep = int((df_a.index[hd.SEQ_LEN - 1:] <= cutoff).sum())
    assert np.allclose(Sa[:keep], Sb[:keep])


def test_partial_weeks_are_dropped(tmp_path):
    table = weekly([0] * 20)
    table.loc[0, "n_days"] = 3
    table.loc[19, "n_days"] = 4
    df = to_df(table, tmp_path)
    assert len(df) == 18 and df["n_days"].eq(7).all()


def test_run_length_and_weeks_since():
    flag = pd.Series([0, 1, 1, 1, 0, 0, 1, 0], dtype=float)
    assert hd._run_length(flag).tolist() == [0, 1, 2, 3, 0, 0, 1, 0]
    assert hd._weeks_since(flag).tolist() == [52, 0, 0, 0, 1, 2, 0, 1]


def test_missing_week_blocks_features_that_would_span_it(tmp_path):
    table = weekly([0] * 30).drop(index=15)          # one week missing from the file
    df = to_df(table, tmp_path)
    X, y, _, _ = hd.build_tabular(df)
    gap_week = pd.Timestamp("2000-01-02") + pd.Timedelta(weeks=15)
    assert gap_week not in X.index                    # row for the missing week
    assert (gap_week - pd.Timedelta(weeks=1)) not in X.index   # its label would be unknown
    assert X.notna().all().all()


def test_split_has_no_training_label_from_the_test_period():
    dates = pd.date_range("2019-01-06", "2022-12-25", freq="W-SUN")
    train, test = hd.split_by_target(dates, "2021-01-01")
    assert dates[train].max() < pd.Timestamp("2021-01-01") <= dates[test].min()
    assert train.sum() + test.sum() == len(dates)


# ---------- metrics ----------

def test_metrics_match_a_hand_count():
    y = np.array([0, 0, 1, 1, 0, 1, 0, 0])
    cur = np.array([0, 0, 0, 1, 1, 1, 0, 0])
    p = np.array([0.1, 0.9, 0.8, 0.7, 0.2, 0.3, 0.4, 0.6])   # alarms at index 1,2,3,7
    m = hm.evaluate(y, p, cur, threshold=0.5)
    # overall: TP=2 (idx2,3) FP=2 (idx1,7) FN=1 (idx5) TN=3
    assert (m["precision"], m["recall"]) == (0.5, pytest.approx(2 / 3))
    assert m["f1"] == pytest.approx(4 / 7)
    # onset view = weeks with cur==0 -> idx 0,1,2,6,7 ; onsets: idx2 only
    assert m["onset_weeks"] == 5 and m["onsets"] == 1 and m["onsets_caught"] == 1
    assert m["onset_false_alarms"] == 2          # idx1 and idx7
    assert m["onset_false_alarm_rate"] == pytest.approx(2 / 4)


def test_persistence_can_never_catch_an_onset():
    rng = np.random.default_rng(1)
    cur = rng.integers(0, 2, 200)
    y = rng.integers(0, 2, 200)
    m = hm.evaluate(y, hmod.persistence_proba(cur), cur)
    assert m["onsets_caught"] == 0 and m["onset_hit_rate"] == 0.0


def test_single_class_gives_none_not_a_crash():
    m = hm.evaluate([0, 0, 0, 0], [0.1, 0.2, 0.3, 0.4], [0, 0, 0, 0])
    assert m["roc_auc"] is None and m["onset_hit_rate"] is None


def test_seasonal_baseline_reflects_time_of_year():
    train_dates = pd.date_range("1995-01-01", "2010-12-31", freq="W-SUN")
    y = (train_dates.month.isin([4, 5])).astype(int)          # heatwaves every April-May
    test_dates = pd.DatetimeIndex(["2015-04-26", "2015-11-01"])
    p = hmod.seasonal_proba(train_dates, y, test_dates)
    assert p[0] > 0.8 and p[1] < 0.05 and ((p >= 0) & (p <= 1)).all()


# ---------- models and the full experiment (synthetic weekly files from the real detection code) ----------

def synthetic_weekly_files(tmp_path, regions=("region_a", "region_b")):
    if not os.path.isdir(DETECT_SRC):
        pytest.skip("detect folder not next to train")
    sys.path.insert(0, DETECT_SRC)
    import detection

    dates = pd.date_range("1991-01-01", "2025-12-31", freq="D")
    for k, region in enumerate(regions):
        rng = np.random.default_rng(10 + k)
        ar = np.zeros(len(dates))
        for i in range(1, len(dates)):
            ar[i] = 0.92 * ar[i - 1] + rng.normal(0, 0.15)
        seasonal = 28 + 2 * np.cos(2 * np.pi * (dates.dayofyear.values - 130) / 365.25)
        sst = seasonal + ar + 0.05 / 365.25 * np.arange(len(dates))
        frame = pd.DataFrame({"date": dates, "sst": sst, "anom": sst - 28, "was_preliminary": 0})
        _, week, _, _ = detection.process_region(frame)
        week.to_csv(tmp_path / f"{region}_weekly.csv", index=False)
    return list(regions)


def test_all_six_models_return_valid_probabilities(tmp_path):
    region = synthetic_weekly_files(tmp_path, ("only",))[0]
    df = hd.load_weekly(str(tmp_path / f"{region}_weekly.csv"))
    X, y, _, dts = hd.build_tabular(df)
    tr, te = hd.split_by_target(dts, "2021-01-01")
    assert y[tr].nunique() == 2
    for name, cls in hmod.TABULAR_MODELS.items():
        p = cls().fit(X[tr], y[tr].values).predict_proba(X[te])
        assert p.shape == (te.sum(),) and np.all((p >= 0) & (p <= 1)), name
    Xs, ys, _, ds = hd.build_sequences(df)
    trs, tes = hd.split_by_target(ds, "2021-01-01")
    for name, cls in hmod.SEQUENCE_MODELS.items():
        p = cls(epochs=2).fit(Xs[trs], ys[trs].values).predict_proba(Xs[tes])
        assert p.shape == (tes.sum(),) and np.all((p >= 0) & (p <= 1)), name


def test_classifier_refuses_single_class_training():
    X = pd.DataFrame({"a": [1.0, 2.0, 3.0]})
    with pytest.raises(ValueError, match="only one class"):
        hmod.RandomForest().fit(X, [0, 0, 0])


def test_experiment_end_to_end(tmp_path):
    regions = synthetic_weekly_files(tmp_path)
    out = tmp_path / "results"
    rows = []
    for region in regions:
        res = hx.run_region(region, str(tmp_path / f"{region}_weekly.csv"), [1, 4],
                            ["random_forest", "lightgbm", "gru"], "2021-01-01", 0.5, 2, str(out),
                            retrain_months=0)
        rows += res["metrics"]
    t = pd.DataFrame(rows)
    # 2 regions x 2 horizons x (3 baselines + 3 models)
    assert len(t) == 2 * 2 * 6 and set(t["model"]) == {"persistence", "seasonal", "always_alarm", "random_forest", "lightgbm", "gru"}
    assert (t[t["model"] == "persistence"]["onsets_caught"] == 0).all()
    assert t["roc_auc"].dropna().between(0, 1).all()
    assert t["base_rate"].between(0, 1).all()
    assert len(os.listdir(out / "predictions")) == 2 * 2 * 6
    text = hx.format_metrics(rows[:5])
    assert "persistence" in text and "/" in text   # onsets_caught shown as caught/total
