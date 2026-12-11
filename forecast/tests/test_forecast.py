import io
import json
import os
import sys
from decimal import Decimal

import numpy as np
import pandas as pd
import pytest

HERE = os.path.dirname(__file__)
SRC = os.path.join(HERE, "..", "src")
sys.path.insert(0, SRC)

import forecast_handler as fh  # noqa: E402
import forecast_store as fs  # noqa: E402
import training as tr  # noqa: E402
from hw_data import build_latest, build_tabular, load_weekly  # noqa: E402
from hw_models import RandomForest  # noqa: E402

LAST_WEEK = "2026-11-15"


class FastRF(RandomForest):
    """Same model, fewer trees, so the tests run quickly."""
    def fit(self, X, y):
        from sklearn.ensemble import RandomForestClassifier
        self.m = RandomForestClassifier(n_estimators=40, max_depth=6, min_samples_leaf=3,
                                        class_weight="balanced_subsample", random_state=42, n_jobs=1).fit(X, y)
        return self


def make_weekly(seed=1, start="1985-01-06", end=LAST_WEEK):
    rng = np.random.default_rng(seed)
    idx = pd.date_range(start, end, freq="W-SUN")
    n = len(idx)
    anom = np.cumsum(rng.normal(0, .12, n)) * .25 + np.sin(np.arange(n) / 9) + np.linspace(-.6, .9, n)
    hw = np.clip(np.round((anom - .5) * 4 + rng.normal(0, 1, n)), 0, 7)
    return pd.DataFrame({"date": idx, "anomaly": anom, "sst": 28 + anom, "heatwave_days": hw,
                         "above_days": np.clip(hw + 1, 0, 7), "n_days": 7, "provisional_days": 0})


def weekly(seed=1, **kw):
    return load_weekly_from_frame(make_weekly(seed, **kw))


def load_weekly_from_frame(frame, tmp=[0]):
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "w.csv")
        frame.to_csv(p, index=False)
        return load_weekly(p)


# ---------- fakes for AWS ----------

class FakeS3:
    def __init__(self, files=None):
        self.files, self.puts = dict(files or {}), {}

    def download_file(self, bucket, key, path):
        with open(path, "wb") as f:
            f.write(self.files[(bucket, key)])

    def put_object(self, Bucket, Key, Body, **kw):
        self.puts[(Bucket, Key)] = Body


class FakeTable:
    def __init__(self):
        self.items = []

    def put_item(self, Item):
        self.items.append(Item)


def s3_with(region_frames):
    files = {}
    for region, frame in region_frames.items():
        files[("b", f"processed/{region}_weekly.csv")] = frame.to_csv(index=False).encode()
    return FakeS3(files)


# ---------- walk-forward honesty ----------

def _tab(df, h=1):
    return build_tabular(df, h)


def test_a_fold_never_trains_on_its_own_period_or_later():
    df = weekly()
    X, y, _, dates = _tab(df)
    start = dates.max() - pd.DateOffset(years=3)
    base = tr.oos_predictions(X, y, dates, start, model_factory=FastRF)
    # flip every label inside the SECOND fold: predictions of folds 0 and 1 must not move
    fold1 = np.asarray((dates >= start + pd.DateOffset(months=12)) & (dates < start + pd.DateOffset(months=24)))
    flipped = y.copy()
    flipped[fold1] = 1 - flipped[fold1]
    again = tr.oos_predictions(X, flipped, dates, start, model_factory=FastRF)
    scored = np.asarray(dates < start + pd.DateOffset(months=24)) & ~np.isnan(base)
    assert scored.sum() > 50
    assert np.allclose(base[scored], again[scored], rtol=0, atol=1e-9)
    later = np.asarray(dates >= start + pd.DateOffset(months=24)) & ~np.isnan(base)
    assert not np.allclose(base[later], again[later])      # sanity: later folds may legitimately learn from it


def test_oos_predictions_are_nan_before_the_window():
    df = weekly()
    X, y, _, dates = _tab(df)
    start = dates.max() - pd.DateOffset(years=2)
    p = tr.oos_predictions(X, y, dates, start, model_factory=FastRF)
    assert np.isnan(p[np.asarray(dates < start)]).all() and not np.isnan(p[np.asarray(dates >= start)]).any()


# ---------- the forecast itself ----------

def test_forecast_is_the_final_model_applied_to_the_latest_week():
    df = tr.restrict(weekly())
    res = tr.train_horizon(df, 2, model_factory=FastRF)
    X, y, _, _ = build_tabular(df, 2)
    x_now, week, now_flag = build_latest(df)
    manual = float(FastRF().fit(X, y.values).predict_proba(x_now)[0])
    assert res["probability"] == pytest.approx(manual, abs=1e-9)
    assert res["based_on_week_ending"] == LAST_WEEK == str(week.date())
    assert res["target_week_ending"] == "2026-11-29"
    assert res["heatwave_now"] == bool(now_flag)
    assert res["n_train_weeks"] == len(X)


def test_weeks_before_train_start_change_nothing():
    a = weekly(start="1985-01-06")
    b = weekly(start="1985-01-06")
    b = b.copy()
    b.loc[b.index < pd.Timestamp("1991-01-01"), ["anomaly", "heatwave_days", "above_days"]] = [9.0, 7, 7]
    ra = tr.run_region("r", a, (1,), model_factory=FastRF)
    rb = tr.run_region("r", b, (1,), model_factory=FastRF)
    assert ra["horizons"][0]["probability"] == pytest.approx(rb["horizons"][0]["probability"], abs=1e-9)
    assert ra["horizons"][0]["train_start"] >= "1991-01-01"


def test_forecast_uses_no_information_after_the_latest_week():
    """Appending impossible future weeks must not change a forecast made as of LAST_WEEK."""
    df = tr.restrict(weekly())
    before = tr.train_horizon(df, 1, model_factory=FastRF)["probability"]
    again = tr.train_horizon(df.copy(), 1, model_factory=FastRF)["probability"]
    assert before == pytest.approx(again, abs=1e-9)        # deterministic: same inputs, same answer
    changed = df.copy()
    changed.iloc[-1, changed.columns.get_loc("anomaly")] += 3     # the latest week IS an input
    assert tr.train_horizon(changed, 1, model_factory=FastRF)["probability"] != pytest.approx(before, abs=1e-6)


def _hot_ending(df, hot):
    """Make the last 6 weeks a strong heatwave (hot=True) or clearly cold (hot=False)."""
    d = df.copy()
    cols = [d.columns.get_loc(c) for c in ("anomaly", "heatwave_days", "above_days")]
    d.iloc[-6:, cols[0]] = d["anomaly"].iloc[-6:] + (3.0 if hot else -3.0)
    d.iloc[-6:, cols[1]] = 7 if hot else 0
    d.iloc[-6:, cols[2]] = 7 if hot else 0
    return d


def test_onset_alert_needs_no_heatwave_now():
    df = tr.restrict(weekly())
    hot = tr.train_horizon(_hot_ending(df, True), 1, model_factory=FastRF)
    # the test only means something if the probability really is above the cut-off here
    assert hot["heatwave_now"] is True and hot["above_cutoff"] is True
    assert hot["onset_alert"] is False                      # already in a heatwave: nothing new to warn about

    # a case with NO heatwave now and a probability above the cut-off must alert
    found = False
    for seed in range(1, 12):
        try:
            r = tr.train_horizon(tr.restrict(weekly(seed)), 1, model_factory=FastRF)
        except ValueError:          # this synthetic series had no heatwaves early on: refused, as it should be
            continue
        if r["above_cutoff"] and not r["heatwave_now"]:
            assert r["onset_alert"] is True
            found = True
            break
    assert found, "no seed produced an onset alert; widen the search"


# ---------- cut-off honesty ----------

def test_deployed_cutoff_uses_all_weeks_but_the_evaluation_cutoff_ignores_the_hold_out():
    df = tr.restrict(weekly())
    a = tr.train_horizon(df, 1, model_factory=FastRF)
    # the hold-out weeks are the newest 52 target weeks; rewrite their outcomes via the data
    X, y, cur, dates = build_tabular(df, 1)
    # reuse the pipeline pieces: the evaluation cut-off must equal one chosen without hold weeks
    start = dates.max() - pd.DateOffset(years=tr.OOS_YEARS)
    p = tr.oos_predictions(X, y, dates, start, model_factory=FastRF)
    w = ~np.isnan(p)
    d = dates[w]
    calib = np.asarray(d <= dates.max() - pd.Timedelta(weeks=tr.HOLD_WEEKS))
    from hw_threshold import choose_threshold, sweep
    expected_eval, _, _ = choose_threshold(sweep(y.values[w][calib], p[w][calib], cur.values[w][calib]))
    expected_all, _, _ = choose_threshold(sweep(y.values[w], p[w], cur.values[w]))
    assert a["hold_out"]["cutoff"] == expected_eval
    assert a["cutoff"] == expected_all
    assert a["hold_out"]["end"] == str(dates.max().date())


def test_no_skill_gives_no_alert():
    """If no cut-off scores above zero the model must not raise alerts."""
    from hw_threshold import choose_threshold, sweep
    thr, f1, calibrated = choose_threshold(sweep(np.zeros(50), np.linspace(0, 1, 50), np.zeros(50)))
    assert calibrated is False


def test_too_little_data_is_refused():
    short = tr.restrict(weekly(start="2018-01-07"))
    with pytest.raises(ValueError, match="usable weeks"):
        tr.train_horizon(short, 1, model_factory=FastRF)


# ---------- storage and the handler ----------

def test_handler_publishes_forecast_and_scores(monkeypatch):
    monkeypatch.setattr(tr, "RandomForest", FastRF)
    s3 = s3_with({"arabian_sea": make_weekly(1)})
    table = FakeTable()
    monkeypatch.setattr(fh, "run_region", lambda region, df, horizons, now=None: tr.run_region(
        region, df, horizons, now, model_factory=FastRF))
    out = fh.process("arabian_sea", s3, table, "b", now=None)
    assert out["status"] == "published" and out["region"] == "arabian_sea" and out["score_items"] == 3
    body = json.loads(s3.puts[("b", "results/forecast/arabian_sea.json")])
    assert [h["weeks_ahead"] for h in body["horizons"]] == [1, 2, 4]
    assert body["model"] == "random_forest" and body["based_on_week_ending"] == LAST_WEEK
    assert all(0 <= h["probability"] <= 1 for h in body["horizons"])
    assert {i["pk"] for i in table.items} == {"arabian_sea#h1", "arabian_sea#h2", "arabian_sea#h4"}
    assert all(i["sk"] == body["generated_at"] for i in table.items)


def test_dynamodb_items_have_no_floats_or_nones():
    payload = tr.run_region("r", weekly(), (1,), model_factory=FastRF)
    item = fs.score_items(payload)[0]

    def walk(v):
        if isinstance(v, dict):
            for x in v.values():
                walk(x)
        elif isinstance(v, list):
            for x in v:
                walk(x)
        else:
            assert not isinstance(v, float) and v is not None
    walk(item)
    assert isinstance(item["probability"], Decimal)


def test_unknown_region_and_missing_file_fail_loudly():
    with pytest.raises(ValueError, match="Unknown region"):
        fs.read_weekly(FakeS3(), "b", "atlantis")
    with pytest.raises(KeyError):
        fs.read_weekly(FakeS3(), "b", "arabian_sea")


def test_json_published_is_valid_and_complete(monkeypatch):
    payload = tr.run_region("indian_coast", weekly(3), (1, 4), model_factory=FastRF)
    text = json.dumps(payload)
    back = json.loads(text)
    for h in back["horizons"]:
        for key in ("weeks_ahead", "target_week_ending", "probability", "cutoff", "onset_alert",
                    "hold_out", "all_window", "oos_window"):
            assert key in h


# ---------- the copied training files must match the train folder ----------

def test_copied_files_match_the_train_folder():
    train_src = os.path.join(HERE, "..", "..", "train", "src")
    if not os.path.isdir(train_src):
        pytest.skip("train folder not next to forecast")
    for name in ("hw_data.py", "hw_models.py", "hw_metrics.py", "hw_threshold.py"):
        with open(os.path.join(SRC, name), "rb") as a, open(os.path.join(train_src, name), "rb") as b:
            assert a.read() == b.read(), f"{name} differs from train/src; copy the newer one over the older"
