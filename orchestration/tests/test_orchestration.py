import datetime as dt
import json
import os
import re
import shutil
import sys
from unittest.mock import MagicMock, patch

import pytest

HERE = os.path.dirname(__file__)
ROOT = os.path.abspath(os.path.join(HERE, ".."))
INGEST_SRC = os.path.abspath(os.path.join(ROOT, "..", "ingest", "src"))
sys.path.insert(0, os.path.join(ROOT, "tools"))

from make_backfill_input import build_input, months_between  # noqa: E402

with open(os.path.join(ROOT, "backfill_state_machine.json")) as f:
    MACHINE = json.load(f)


# ---------- input generator ----------

def test_months_between_crosses_year_end():
    assert months_between("1991-11", "1992-02") == ["1991-11", "1991-12", "1992-01", "1992-02"]


def test_full_backfill_size_and_forced_months():
    data = build_input("1991-01", today=dt.date(2026, 11, 8))
    months = [i["month"] for i in data["items"]]
    assert months[0] == "1991-01" and months[-1] == "2026-11"
    assert len(months) == 431
    assert [i["month"] for i in data["items"] if i["force"]] == ["2026-10", "2026-11"]
    assert data["max_concurrency"] == 10


def test_previous_month_wraps_in_january():
    data = build_input("2025-11", today=dt.date(2026, 1, 5))
    assert [i["month"] for i in data["items"] if i["force"]] == ["2025-12", "2026-01"]


def test_force_all_for_timing_experiments():
    data = build_input("2021-01", "2021-06", concurrency=5, force_all=True, today=dt.date(2026, 11, 8))
    assert all(i["force"] for i in data["items"]) and len(data["items"]) == 6


@pytest.mark.parametrize("kwargs", [
    {"start": "1980-12"},                 # before NOAA's record begins
    {"start": "1991-13"},                 # not a month
    {"start": "1991-1"},                  # wrong format
    {"start": "2022-05", "end": "2022-01"},
    {"concurrency": 0},
    {"concurrency": 41},
])
def test_bad_arguments_rejected(kwargs):
    with pytest.raises(ValueError):
        build_input(today=dt.date(2026, 11, 8), **kwargs)


# ---------- state machine definition ----------

def _validate(states: dict, start_at: str, path="root"):
    assert start_at in states, f"{path}: StartAt '{start_at}' is not a state"
    for name, st in states.items():
        where = f"{path}/{name}"
        assert st["Type"] in {"Task", "Pass", "Map", "Succeed", "Fail"}, where
        if st["Type"] in {"Task", "Pass", "Map"}:
            assert st.get("End") is True or st.get("Next") in states, f"{where}: needs End or a valid Next"
        for c in st.get("Catch", []):
            assert c["Next"] in states, f"{where}: Catch goes to unknown state"
            assert c["ErrorEquals"], where
        for r in st.get("Retry", []):
            assert r["ErrorEquals"] and r["MaxAttempts"] >= 1, where
        if st["Type"] == "Map":
            inner = st["ItemProcessor"]
            _validate(inner["States"], inner["StartAt"], where)


def test_state_machine_is_structurally_valid():
    _validate(MACHINE["States"], MACHINE["StartAt"])


def test_state_machine_matches_generator_output():
    data = build_input("2021-01", "2021-03", today=dt.date(2026, 11, 8))
    mp = MACHINE["States"]["ProcessMonths"]
    # the paths the state machine reads must be keys the generator writes
    assert mp["ItemsPath"] == "$.items" and "items" in data
    assert mp["MaxConcurrencyPath"] == "$.max_concurrency" and "max_concurrency" in data


def test_state_machine_targets_the_month_lambda():
    task = MACHINE["States"]["ProcessMonths"]["ItemProcessor"]["States"]["ProcessOneMonth"]
    assert re.fullmatch(r"arn:aws:lambda:us-east-1:\d{12}:function:mhw-process-month",
                        task["Parameters"]["FunctionName"])
    assert task["Parameters"]["Payload.$"] == "$"   # each item goes to the Lambda as its event


# ---------- compatibility with the real month Lambda ----------

@pytest.mark.skipif(not os.path.isdir(INGEST_SRC), reason="ingest folder not next to orchestration")
def test_month_lambda_results_contain_fields_the_state_machine_reads():
    """ResultSelector reads $.Payload.month and $.Payload.status. If any return
    path of the Lambda lacked either field, that month would fail in AWS."""
    sys.path.insert(0, INGEST_SRC)
    os.environ["BUCKET_NAME"] = "test-bucket"
    from botocore.exceptions import ClientError
    import range_handler

    fake = os.path.join(INGEST_SRC, "..", "test_data", "fake_oisst_day.nc")
    selector = MACHINE["States"]["ProcessMonths"]["ItemProcessor"]["States"]["ProcessOneMonth"]["ResultSelector"]
    needed = {v.split(".")[-1] for v in selector.values()}
    assert needed == {"month", "status"}

    def download(date, s3, local_dir):
        p = os.path.join(local_dir, f"orch_{date:%Y%m%d}.nc")
        shutil.copy(fake, p)
        return p, False

    def run(item, exists):
        s3 = MagicMock()
        if exists:
            s3.head_object.return_value = {}
        else:
            s3.head_object.side_effect = ClientError({"Error": {"Code": "404", "Message": "x"}}, "HeadObject")
        s3.upload_file.side_effect = lambda *a, **k: None
        with patch.object(range_handler, "download_day", download), \
             patch.object(range_handler, "make_anonymous_s3_client", return_value=None), \
             patch.object(range_handler.boto3, "client", return_value=s3):
            return range_handler.handler(item, None)

    items = build_input("2021-02", "2021-02", today=dt.date(2026, 11, 8))["items"]
    outcomes = {
        "written": run(items[0], exists=False),
        "skipped_already_done": run(items[0], exists=True),
        "skipped_in_future": run({"month": "2030-01", "force": False}, exists=False),
    }
    for expected_status, result in outcomes.items():
        assert result["status"] == expected_status
        assert needed <= set(result), f"{expected_status} result is missing {needed - set(result)}"
