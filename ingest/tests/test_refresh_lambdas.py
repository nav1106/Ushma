import datetime as dt
import io
import os
import shutil
import sys
from types import SimpleNamespace
from unittest.mock import patch

import pandas as pd
import pytest
from botocore.exceptions import ClientError

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, "..", "src"))
os.environ.setdefault("BUCKET_NAME", "test-bucket")

import plan_handler as ph  # noqa: E402
import range_handler as rh  # noqa: E402

FAKE_NC = os.path.abspath(os.path.join(HERE, "..", "test_data", "fake_oisst_day.nc"))
D = pd.Timestamp


class FakeBucket:
    """Stands in for the project's own S3 bucket."""

    def __init__(self, keys=()):
        self.store = {k: b"existing" for k in keys}

    def head_object(self, Bucket, Key):
        if Key in self.store:
            return {}
        raise ClientError({"Error": {"Code": "404", "Message": "nf"}}, "HeadObject")

    def upload_file(self, local, bucket, key):
        with open(local, "rb") as f:
            self.store[key] = f.read()

    def get_paginator(self, name):
        store = self.store

        class P:
            def paginate(self, Bucket, Prefix):
                keys = sorted(k for k in store if k.startswith(Prefix))
                return [{"Contents": [{"Key": k} for k in keys]}] if keys else [{}]
        return P()


def noaa(published_through, missing=(), calls=None):
    """Fake NOAA: days up to `published_through` exist, except those in `missing`."""
    last, gone = D(published_through), {D(m) for m in missing}

    def download(date, s3, local_dir):
        if calls is not None:
            calls.append(date)
        if D(date) > last or D(date) in gone:
            raise FileNotFoundError("not published")
        path = os.path.join(local_dir, f"t_{date:%Y%m%d}.nc")
        shutil.copy(FAKE_NC, path)
        return path, bool(D(date) > D(published_through) - pd.Timedelta(days=14))
    return download


def run(event, bucket, today, **noaa_args):
    calls = noaa_args.pop("calls", None)
    context = noaa_args.pop("context", None)
    with patch.object(rh, "download_day", noaa(calls=calls, **noaa_args)), \
         patch.object(rh, "make_anonymous_s3_client", return_value=None), \
         patch.object(rh.boto3, "client", return_value=bucket), \
         patch.object(rh, "_today", return_value=D(today)):
        return rh.handler(event, context)


def csv_of(bucket, month):
    return pd.read_csv(io.BytesIO(bucket.store[f"processed/daily_chunks/{month}.csv"]), parse_dates=["date"])


# ---------- month function: what counts as a problem ----------

def test_gaps_inside_an_old_month_are_tolerated_and_reported():
    b = FakeBucket()
    r = run({"month": "2021-01"}, b, "2026-11-12", published_through="2026-11-12",
            missing=["2021-01-05", "2021-01-12"])
    assert (r["status"], r["days_ok"], r["days_missing"], r["trailing_missing_days"]) == ("written", 29, 2, 0)
    assert len(csv_of(b, "2021-01")) == 29 * 3


def test_newest_days_not_yet_published_are_not_a_failure():
    b = FakeBucket()
    r = run({"month": "2026-11", "force": True}, b, "2026-11-12", published_through="2026-11-05")
    assert r["status"] == "written" and r["last_day"] == "2026-11-05"
    assert r["trailing_missing_days"] == 4                   # Nov 6-9 (today - 3 = Nov 9)
    assert csv_of(b, "2026-11")["date"].max() == D("2026-11-05")


def test_a_noaa_outage_longer_than_a_week_is_an_error_and_writes_nothing():
    b = FakeBucket()
    with pytest.raises(RuntimeError, match="NOAA data stops"):
        run({"month": "2026-11", "force": True}, b, "2026-11-12", published_through="2026-11-01")
    assert b.store == {}


def test_many_gaps_inside_the_month_are_an_error():
    b = FakeBucket()
    with pytest.raises(RuntimeError, match="failed"):
        run({"month": "2021-03"}, b, "2026-11-12", published_through="2026-11-12",
            missing=[f"2021-03-{d:02d}" for d in range(2, 10)])      # 8 of 31 days
    assert b.store == {}


def test_a_month_that_has_only_just_started_is_not_an_error():
    b = FakeBucket()
    r = run({"month": "2026-11", "force": True}, b, "2026-11-05", published_through="2026-10-31")
    assert r["status"] == "no_data_yet" and b.store == {}


def test_an_old_month_with_nothing_readable_is_an_error():
    with pytest.raises(RuntimeError, match="none of"):
        run({"month": "2021-02"}, FakeBucket(), "2026-11-12", published_through="2020-01-01")


def test_skip_force_future_and_timeout():
    existing = FakeBucket(["processed/daily_chunks/2021-01.csv"])
    calls = []
    assert run({"month": "2021-01"}, existing, "2026-11-12", published_through="2026-11-12",
               calls=calls)["status"] == "skipped_already_done" and calls == []
    assert run({"month": "2021-01", "force": True}, existing, "2026-11-12",
               published_through="2026-11-12")["status"] == "written"
    assert run({"month": "2030-01"}, FakeBucket(), "2026-11-12",
               published_through="2026-11-12")["status"] == "skipped_in_future"
    slow = SimpleNamespace(get_remaining_time_in_millis=lambda: 1000)
    with pytest.raises(RuntimeError, match="out of Lambda time"):
        run({"month": "2021-04"}, FakeBucket(), "2026-11-12", published_through="2026-11-12", context=slow)


def test_every_outcome_carries_the_fields_step_functions_reads():
    outcomes = [
        run({"month": "2021-01"}, FakeBucket(), "2026-11-12", published_through="2026-11-12"),
        run({"month": "2021-01"}, FakeBucket(["processed/daily_chunks/2021-01.csv"]), "2026-11-12", published_through="2026-11-12"),
        run({"month": "2030-01"}, FakeBucket(), "2026-11-12", published_through="2026-11-12"),
        run({"month": "2026-11", "force": True}, FakeBucket(), "2026-11-05", published_through="2026-10-31"),
    ]
    assert {o["status"] for o in outcomes} == {"written", "skipped_already_done", "skipped_in_future", "no_data_yet"}
    assert all({"month", "status"} <= set(o) for o in outcomes)


# ---------- planner ----------

def all_months(start, end):
    return ph.months_between(start, end)


def test_up_to_date_data_only_replans_the_recent_window():
    p = ph.plan_months(all_months("1991-01", "2026-11"), dt.date(2026, 11, 12))
    assert [i["month"] for i in p["items"]] == ["2026-10", "2026-11"]
    assert all(i["force"] for i in p["items"]) and p["max_concurrency"] == 5
    assert (p["missing_months"], p["latest_existing"]) == (0, "2026-11")


def test_a_gap_of_several_months_fills_itself():
    p = ph.plan_months(all_months("1991-01", "2026-08"), dt.date(2026, 11, 12))
    assert [i["month"] for i in p["items"]] == ["2026-07", "2026-08", "2026-09", "2026-10", "2026-11"]
    assert p["missing_months"] == 3


def test_a_hole_in_the_history_is_found():
    have = [m for m in all_months("1991-01", "2026-11") if m != "2005-03"]
    p = ph.plan_months(have, dt.date(2026, 11, 12))
    assert [i["month"] for i in p["items"]] == ["2005-03", "2026-10", "2026-11"]


def test_starting_from_nothing_plans_the_whole_history():
    p = ph.plan_months([], dt.date(2026, 11, 12))
    assert p["count"] == 431 and p["items"][0]["month"] == "1991-01" and p["latest_existing"] is None


def test_window_crosses_a_year_boundary_and_lookback_can_change():
    p = ph.plan_months(all_months("1991-01", "2025-12"), dt.date(2026, 1, 5))
    assert [i["month"] for i in p["items"]] == ["2025-11", "2025-12", "2026-01"]
    p2 = ph.plan_months(all_months("1991-01", "2026-11"), dt.date(2026, 11, 12), lookback_months=2)
    assert [i["month"] for i in p2["items"]] == ["2026-09", "2026-10", "2026-11"]


@pytest.mark.parametrize("kwargs", [{"max_concurrency": 0}, {"max_concurrency": 41}, {"lookback_months": -1}])
def test_bad_planner_settings_are_refused(kwargs):
    with pytest.raises(ValueError):
        ph.plan_months(["2026-11"], dt.date(2026, 11, 12), **kwargs)


def test_only_real_monthly_files_are_counted():
    keys = ["processed/daily_chunks/2026-10.csv", "processed/daily_chunks/notes.txt",
            "processed/daily_chunks/2026-13.csv", "processed/daily/arabian_sea.csv",
            "processed/daily_chunks/sub/2026-09.csv", "processed/daily_chunks/2026-09.csv"]
    assert ph.list_chunk_months(FakeBucket(keys), "b") == ["2026-09", "2026-10"]


def test_handler_reads_the_bucket_listing():
    today = dt.datetime.now(dt.timezone.utc).date()
    current = f"{today.year:04d}-{today.month:02d}"
    previous = ph.shift(current, -1)
    bucket = FakeBucket(f"processed/daily_chunks/{m}.csv" for m in all_months("1991-01", previous))
    with patch.object(ph.boto3, "client", return_value=bucket):
        plan = ph.handler({}, None)
    # newest stored month is last month, so the window starts one month before it
    assert [i["month"] for i in plan["items"]] == [ph.shift(current, -2), previous, current]


# ---------- planner and month function working together ----------

def test_a_multi_month_gap_is_filled_and_then_the_plan_returns_to_normal():
    today = "2026-11-12"
    bucket = FakeBucket(f"processed/daily_chunks/{m}.csv" for m in all_months("1991-01", "2026-09"))
    existing = lambda: ph.list_chunk_months(bucket, "b")

    plan = ph.plan_months(existing(), D(today).date())
    assert [i["month"] for i in plan["items"]] == ["2026-08", "2026-09", "2026-10", "2026-11"]

    for item in plan["items"]:                            # what the Step Functions Map does
        run(item, bucket, today, published_through="2026-11-09")

    assert {"2026-10", "2026-11"} <= set(existing())
    assert csv_of(bucket, "2026-11")["date"].max() == D("2026-11-09")
    assert len(csv_of(bucket, "2026-10")) == 31 * 3
    again = ph.plan_months(existing(), D(today).date())
    assert [i["month"] for i in again["items"]] == ["2026-10", "2026-11"]   # back to normal
