import datetime as dt
import io
import json
import os
import re
import shutil
import sys
from unittest.mock import patch

import numpy as np
import pandas as pd
import pytest
from botocore.exceptions import ClientError

HERE = os.path.dirname(__file__)
ROOT = os.path.abspath(os.path.join(HERE, ".."))
INGEST_SRC = os.path.abspath(os.path.join(ROOT, "..", "ingest", "src"))
DETECT_SRC = os.path.abspath(os.path.join(ROOT, "..", "detect", "src"))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, "tools"))

from test_orchestration import _validate  # noqa: E402

with open(os.path.join(ROOT, "refresh_state_machine.json")) as f:
    MACHINE = json.load(f)

needs_services = pytest.mark.skipif(
    not (os.path.isdir(INGEST_SRC) and os.path.isdir(DETECT_SRC)),
    reason="ingest and detect folders must sit next to orchestration")


# ---------- the definition ----------

def _all_states(states):
    for name, st in states.items():
        yield name, st
        if st["Type"] == "Map":
            yield from _all_states(st["ItemProcessor"]["States"])


def test_refresh_machine_is_structurally_valid():
    _validate(MACHINE["States"], MACHINE["StartAt"])
    assert list(MACHINE["States"]) == ["PlanRefresh", "ProcessMonths", "MergeAndDetect"]
    assert MACHINE["States"]["PlanRefresh"]["Next"] == "ProcessMonths"
    assert MACHINE["States"]["ProcessMonths"]["Next"] == "MergeAndDetect"
    assert MACHINE["States"]["MergeAndDetect"]["End"] is True


def test_each_step_calls_the_intended_lambda():
    arn = r"arn:aws:lambda:us-east-1:\d{12}:function:"
    s = MACHINE["States"]
    inner = s["ProcessMonths"]["ItemProcessor"]["States"]["ProcessOneMonth"]
    assert re.fullmatch(arn + "mhw-plan-refresh", s["PlanRefresh"]["Parameters"]["FunctionName"])
    assert re.fullmatch(arn + "mhw-process-month", inner["Parameters"]["FunctionName"])
    assert re.fullmatch(arn + "mhw-merge-detect", s["MergeAndDetect"]["Parameters"]["FunctionName"])


def test_failures_are_loud_not_swallowed():
    """No Catch anywhere: a failed month must make the whole execution FAILED."""
    assert not [n for n, st in _all_states(MACHINE["States"]) if "Catch" in st]


def test_execution_input_reaches_the_planner_so_settings_can_be_overridden():
    assert MACHINE["States"]["PlanRefresh"]["Parameters"]["Payload.$"] == "$"


@needs_services
def test_planner_output_has_the_keys_the_map_reads():
    sys.path.insert(0, INGEST_SRC)
    import plan_handler
    plan = plan_handler.plan_months(["2026-11"], dt.date(2026, 11, 12))
    mp = MACHINE["States"]["ProcessMonths"]
    assert mp["ItemsPath"] == "$.items" and "items" in plan
    assert mp["MaxConcurrencyPath"] == "$.max_concurrency" and isinstance(plan["max_concurrency"], int)


# ---------- the three services working together on one bucket ----------

class SharedBucket:
    """One fake bucket used by the planner, the month function and the merge step."""

    def __init__(self):
        self.store = {}

    def head_object(self, Bucket, Key):
        if Key in self.store:
            return {}
        raise ClientError({"Error": {"Code": "404", "Message": "nf"}}, "HeadObject")

    def upload_file(self, local, bucket, key):
        with open(local, "rb") as f:
            self.store[key] = f.read()

    def get_object(self, Bucket, Key):
        return {"Body": io.BytesIO(self.store[Key])}

    def put_object(self, Bucket, Key, Body, ContentType=None):
        self.store[Key] = Body

    def get_paginator(self, name):
        store = self.store

        class P:
            def paginate(self, Bucket, Prefix):
                keys = sorted(k for k in store if k.startswith(Prefix))
                return [{"Contents": [{"Key": k} for k in keys]}] if keys else [{}]
        return P()


def seed_history(bucket, last_month="2026-08"):
    dates = pd.date_range("1991-01-01", pd.Timestamp(last_month + "-01") + pd.offsets.MonthEnd(0), freq="D")
    frames = []
    for k, region in enumerate(["arabian_sea", "bay_of_bengal", "indian_coast"]):
        rng = np.random.default_rng(k)
        sst = 28 + 2 * np.cos(2 * np.pi * (dates.dayofyear.values - 130) / 365.25) + rng.uniform(-0.4, 0.4, len(dates))
        frames.append(pd.DataFrame({"date": dates, "region": region, "sst": sst,
                                    "anom": sst - 28, "was_preliminary": 0}))
    data = pd.concat(frames)
    data["month"] = data["date"].dt.strftime("%Y-%m")
    for month, part in data.groupby("month"):
        bucket.store[f"processed/daily_chunks/{month}.csv"] = part.drop(columns="month").to_csv(
            index=False, date_format="%Y-%m-%d").encode()


@needs_services
def test_plan_then_process_then_detect_fills_a_gap_end_to_end():
    sys.path.insert(0, INGEST_SRC)
    sys.path.insert(0, DETECT_SRC)
    import merge_handler
    import plan_handler
    import range_handler

    fake_nc = os.path.join(INGEST_SRC, "..", "test_data", "fake_oisst_day.nc")
    today, published_through = pd.Timestamp("2026-11-12"), pd.Timestamp("2026-11-09")

    def noaa(date, s3, local_dir):
        if pd.Timestamp(date) > published_through:
            raise FileNotFoundError("not published")
        path = os.path.join(local_dir, f"e2e_{date:%Y%m%d}.nc")
        shutil.copy(fake_nc, path)
        return path, False

    bucket = SharedBucket()
    seed_history(bucket, "2026-08")                    # data stops at the end of August

    class Today(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return dt.datetime(2026, 11, 12, 12, 0, tzinfo=tz)

    with patch.object(plan_handler.boto3, "client", return_value=bucket), \
         patch.object(plan_handler.dt, "datetime", Today), \
         patch.object(range_handler.boto3, "client", return_value=bucket), \
         patch.object(range_handler, "download_day", noaa), \
         patch.object(range_handler, "make_anonymous_s3_client", return_value=None), \
         patch.object(range_handler, "_today", return_value=today), \
         patch.object(merge_handler.boto3, "client", return_value=bucket), \
         patch.dict(os.environ, {"BUCKET_NAME": "bucket"}):

        # step 1: plan
        plan = plan_handler.handler({}, None)
        assert [i["month"] for i in plan["items"]] == ["2026-07", "2026-08", "2026-09", "2026-10", "2026-11"]

        # step 2: process every planned month (what the Map state does)
        results = [range_handler.handler(item, None) for item in plan["items"]]
        assert [r["status"] for r in results] == ["written"] * 5

        # step 3: merge and detect
        summary = merge_handler.handler({}, None)

        # the plan is back to normal afterwards
        assert [i["month"] for i in plan_handler.handler({}, None)["items"]] == ["2026-10", "2026-11"]

    # what the state machine reads from the merge step exists
    assert {"chunks_read", "regions"} <= set(summary)
    assert set(summary["regions"]) == {"arabian_sea", "bay_of_bengal", "indian_coast"}
    for region, info in summary["regions"].items():
        assert info["as_of"] == "2026-11-09" and info["missing_days"] == 0
        art = json.loads(bucket.store[f"results/heatwave/{region}.json"])
        assert art["as_of"] == "2026-11-09"
