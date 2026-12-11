import io
import json
import os
import sys
from unittest.mock import patch

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import detection as det  # noqa: E402
import merge_handler  # noqa: E402

D = pd.Timestamp


def build(events=(), end="2025-12-31", prelim_last=0, seed=0):
    """Daily series 1991..end. Seasonal cycle + small uniform noise, so natural
    events essentially never occur and only the injected ones do. Each event is
    (start, end, bump). Days next to an event are made quiet so they cannot
    accidentally extend it."""
    dates = pd.date_range("1991-01-01", end, freq="D")
    rng = np.random.default_rng(seed)
    seasonal = 28 + 2 * np.cos(2 * np.pi * (dates.dayofyear.values - 130) / 365.25)
    noise = rng.uniform(-0.4, 0.4, len(dates))
    bump = np.zeros(len(dates))
    pos = {d: i for i, d in enumerate(dates)}
    for start, stop, amount in events:
        for d in pd.date_range(start, stop):
            bump[pos[d]] = amount
            noise[pos[d]] = 0.0
        for d in (D(start) - pd.Timedelta(days=1), D(stop) + pd.Timedelta(days=1)):
            if d in pos and bump[pos[d]] == 0:
                noise[pos[d]] = -0.3
    sst = seasonal + noise + bump
    prelim = np.zeros(len(dates), dtype=int)
    if prelim_last:
        prelim[-prelim_last:] = 1
    return pd.DataFrame({"date": dates, "sst": sst, "anom": sst - 28.0, "was_preliminary": prelim})


def quiet(df, start, stop):
    mask = (df["date"] >= D(start)) & (df["date"] <= D(stop))
    df.loc[mask, "sst"] = df.loc[mask, "sst"] - 0.9  # clearly below threshold


def events_of(artifact):
    return [(e["start"], e["end"], e["duration_days"]) for e in reversed(artifact["events"])]


# ---------- the definition ----------

def test_known_events_found_joined_and_rejected():
    df = build([
        ("2022-05-10", "2022-05-19", 2.0),   # 10 days -> event
        ("2023-03-01", "2023-03-06", 2.0),   # 6 days  -> event
        ("2023-07-01", "2023-07-04", 2.0),   # 4 days  -> NOT an event
        ("2024-04-01", "2024-04-06", 2.0),   # }
        ("2024-04-09", "2024-04-14", 2.0),   # } 2-day gap -> joined into one event
        ("2024-09-01", "2024-09-06", 2.0),   # }
        ("2024-09-10", "2024-09-15", 2.0),   # } 3-day gap -> two separate events
    ])
    for gap in (("2024-04-07", "2024-04-08"), ("2024-09-07", "2024-09-09")):
        quiet(df, *gap)
    _, _, _, art = det.process_region(df)
    assert events_of(art) == [
        ("2022-05-10", "2022-05-19", 10),
        ("2023-03-01", "2023-03-06", 6),
        ("2024-04-01", "2024-04-14", 14),
        ("2024-09-01", "2024-09-06", 6),
        ("2024-09-10", "2024-09-15", 6),
    ]


def test_threshold_is_the_90th_percentile_above_climatology():
    df = build()
    clim, thresh = det.baseline_stats(df["date"], df["sst"].values)
    gap = thresh - clim
    # uniform noise on +/-0.4: its 90th percentile is +0.32
    assert np.all(np.abs(gap - 0.32) < 0.06)


def test_categories_follow_multiples_of_the_threshold_distance():
    df = build([("2010-03-01", "2010-03-06", 0.5), ("2012-03-01", "2012-03-06", 0.8),
                ("2014-03-01", "2014-03-06", 1.1), ("2016-03-01", "2016-03-06", 1.6)])
    _, _, _, art = det.process_region(df)
    by_start = {e["start"][:4]: e for e in art["events"]}
    assert [by_start[y]["category"] for y in ("2010", "2012", "2014", "2016")] == [1, 2, 3, 4]
    assert by_start["2016"]["category_name"] == "Extreme"
    assert abs(by_start["2012"]["peak_anom"] - 0.8) < 0.1


# ---------- current status ----------

def test_status_heatwave_building_and_normal():
    hot7 = build([("2025-12-25", "2025-12-31", 2.0)], prelim_last=5)
    cur = det.process_region(hot7)[3]["current"]
    assert cur["status"] == "heatwave" and cur["in_heatwave"] is True
    assert cur["days_above_threshold"] == 7 and cur["provisional"] is True
    assert cur["provisional_days_in_run"] == 5
    assert det.process_region(hot7)[3]["events"][0]["ongoing"] is True

    hot3 = build([("2025-12-29", "2025-12-31", 2.0)])
    cur = det.process_region(hot3)[3]["current"]
    assert cur["status"] == "building" and cur["in_heatwave"] is False
    assert cur["days_above_threshold"] == 3

    cur = det.process_region(build())[3]["current"]
    assert cur["status"] == "normal" and cur["days_above_threshold"] == 0


# ---------- weekly table and daily table ----------

def test_weekly_table_totals_match_daily():
    df = build([("2024-04-01", "2024-04-14", 2.0)])
    daily, weekly, thresholds, art = det.process_region(df)
    assert weekly["heatwave_days"].sum() == daily["in_event"].sum() == 14
    assert list(weekly.columns[:2]) == ["date", "anomaly"]
    assert (weekly["date"].dt.dayofweek == 6).all()           # weeks end on Sunday
    full = weekly[weekly["date"] < weekly["date"].iloc[-1]]
    assert (full["n_days"].iloc[1:] == 7).all()
    assert len(thresholds) == 366
    assert set(daily["event_id"].unique()) == {0, 1}


# ---------- missing data ----------

def test_short_gaps_are_filled_long_gaps_are_not():
    s = pd.Series([1.0, np.nan, np.nan, np.nan, 5.0, np.nan, np.nan, np.nan, np.nan, 10.0])
    out = det.fill_short_gaps(s, max_pad=3)
    assert out.iloc[1:4].tolist() == pytest.approx([2.0, 3.0, 4.0])
    assert out.iloc[5:9].isna().all()


def test_missing_days_are_reported_and_output_stays_valid_json():
    df = build()
    df = df[~df["date"].between("2015-06-10", "2015-06-12")]   # 3 days -> interpolated
    df = df[~df["date"].between("2016-08-01", "2016-08-05")]   # 5 days -> left missing
    daily, _, _, art = det.process_region(df)
    assert art["data_quality"]["missing_days"] == 8
    assert art["data_quality"]["interpolated_days"] == 3
    assert daily["sst"].isna().sum() == 5
    json.dumps(art, allow_nan=False)   # no NaN anywhere in what the API will serve


def test_short_history_is_refused_not_guessed():
    df = build()
    with pytest.raises(ValueError, match="Baseline"):
        det.process_region(df[df["date"] >= "2008-01-01"])


def test_api_contract_keys_are_present():
    art = det.process_region(build([("2022-05-10", "2022-05-19", 2.0)]))[3]
    assert {"in_heatwave", "anom", "threshold"} <= set(art["current"])
    assert {"start", "end", "duration_days", "peak_anom", "mean_anom"} <= set(art["events"][0])
    assert art["baseline"] == "1991-2020" and art["events_per_year"] == {"2022": 1}


# ---------- the Lambda, against a fake S3 ----------

class FakeS3:
    def __init__(self):
        self.store = {}

    def get_paginator(self, name):
        outer = self

        class P:
            def paginate(self, Bucket, Prefix):
                keys = [k for k in outer.store if k.startswith(Prefix)]
                return [{"Contents": [{"Key": k} for k in keys]}] if keys else [{}]
        return P()

    def get_object(self, Bucket, Key):
        return {"Body": io.BytesIO(self.store[Key])}

    def put_object(self, Bucket, Key, Body, ContentType):
        self.store[Key] = Body


def load_chunks(fake, frames_by_region):
    rows = pd.concat([f.assign(region=r) for r, f in frames_by_region.items()])
    rows["month"] = rows["date"].dt.strftime("%Y-%m")
    for month, part in rows.groupby("month"):
        fake.store[f"processed/daily_chunks/{month}.csv"] = part[
            ["date", "region", "sst", "anom", "was_preliminary"]
        ].to_csv(index=False, date_format="%Y-%m-%d").encode()


def test_lambda_writes_all_outputs_for_every_region(monkeypatch):
    monkeypatch.setenv("BUCKET_NAME", "bucket")
    fake = FakeS3()
    load_chunks(fake, {
        "bay_of_bengal": build([("2024-04-01", "2024-04-14", 2.0)], prelim_last=5),
        "arabian_sea": build([("2023-03-01", "2023-03-08", 2.0)], seed=1),
    })
    with patch("boto3.client", return_value=fake):
        summary = merge_handler.handler({}, None)

    assert summary["chunks_read"] == 420 and set(summary["regions"]) == {"arabian_sea", "bay_of_bengal"}
    for region in summary["regions"]:
        for key in (f"processed/daily/{region}.csv", f"processed/{region}_weekly.csv",
                    f"processed/thresholds/{region}.csv", f"results/heatwave/{region}.json"):
            assert key in fake.store, key
    art = json.loads(fake.store["results/heatwave/bay_of_bengal.json"])
    assert art["region"] == "bay_of_bengal" and art["events"][0]["duration_days"] == 14
    weekly = pd.read_csv(io.BytesIO(fake.store["processed/bay_of_bengal_weekly.csv"]))
    assert list(weekly.columns[:2]) == ["date", "anomaly"] and weekly["heatwave_days"].sum() == 14
    # same answer as running the detection directly
    direct = det.process_region(build([("2024-04-01", "2024-04-14", 2.0)], prelim_last=5))[3]
    assert [e["start"] for e in art["events"]] == [e["start"] for e in direct["events"]]


def test_lambda_refuses_when_there_are_no_chunks(monkeypatch):
    monkeypatch.setenv("BUCKET_NAME", "bucket")
    with patch("boto3.client", return_value=FakeS3()):
        with pytest.raises(RuntimeError, match="No monthly files"):
            merge_handler.handler({}, None)
