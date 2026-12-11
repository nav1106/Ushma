import csv
import datetime as dt
import json
import os
import sys
from unittest.mock import MagicMock, patch

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, "..", "tools"))

import summarize_execution as se  # noqa: E402

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
START = dt.datetime(2026, 11, 8, 15, 35, 7, tzinfo=IST)


def desc(status="SUCCEEDED", seconds=540, results=None, concurrency=5, name="full-conc10"):
    items = [{"month": "2021-01", "force": False}, {"month": "2026-10", "force": True},
             {"month": "2026-11", "force": True}, {"month": "2021-02", "force": False}]
    d = {
        "name": name, "status": status, "startDate": START,
        "input": json.dumps({"max_concurrency": concurrency, "items": items}),
    }
    if status != "RUNNING":
        d["stopDate"] = START + dt.timedelta(seconds=seconds)
    if results is not None:
        d["output"] = json.dumps(results)
    return d


RESULTS = [
    {"month": "2021-01", "status": "skipped_already_done"},
    {"month": "2021-02", "status": "written"},
    {"month": "2026-10", "status": "written"},
    {"month": "2026-11", "status": "failed", "error": "RuntimeError"},
]


def test_mixed_results_are_counted_and_concurrency_comes_from_input():
    info = se.summarize(desc(results=RESULTS, concurrency=5))
    assert info["concurrency"] == 5            # NOT taken from the execution name
    assert (info["written"], info["skipped"], info["failed"]) == (2, 1, 1)
    assert info["failed_months"] == [{"month": "2026-11", "error": "RuntimeError"}]
    assert info["duration_s"] == 540.0 and info["months_per_second"] == 0.01
    assert info["months_requested"] == 4 and info["months_forced"] == 2


def test_running_execution_reports_progress_without_results():
    info = se.summarize(desc(status="RUNNING"))
    assert info["finished"] is False and "written" not in info
    assert "Still running" in se.format_report(info)


def test_failed_execution_has_no_counts():
    info = se.summarize(desc(status="FAILED", seconds=30))
    assert info["finished"] is True and "written" not in info
    assert "FAILED" in se.format_report(info)


def test_report_lists_failed_months():
    text = se.format_report(se.summarize(desc(results=RESULTS)))
    assert "1 failed" in text and "FAILED 2026-11: RuntimeError" in text
    assert "Concurrency: 5" in text


def test_csv_header_written_once(tmp_path):
    path = str(tmp_path / "timings.csv")
    se.append_csv(path, se.summarize(desc(results=RESULTS, concurrency=5)))
    se.append_csv(path, se.summarize(desc(results=RESULTS, concurrency=10, name="second")))
    rows = list(csv.DictReader(open(path)))
    assert [r["concurrency"] for r in rows] == ["5", "10"]
    assert open(path).read().count("name,status") == 1


def test_command_line_path_with_mocked_aws(tmp_path, monkeypatch, capsys):
    client = MagicMock()
    client.describe_execution.return_value = desc(results=RESULTS)
    out_csv = str(tmp_path / "t.csv")
    monkeypatch.setattr(sys, "argv", ["x", "--execution-arn", "arn:test", "--csv", out_csv])
    with patch("boto3.client", return_value=client):
        import runpy
        runpy.run_path(os.path.join(HERE, "..", "tools", "summarize_execution.py"), run_name="__main__")
    client.describe_execution.assert_called_once_with(executionArn="arn:test")
    printed = capsys.readouterr().out
    assert "Status:      SUCCEEDED" in printed and "Row added" in printed
    assert os.path.exists(out_csv)


REFRESH_OUTPUT = {
    "items": [{"month": "2026-10", "force": True}, {"month": "2026-11", "force": True}],
    "max_concurrency": 5,
    "results": [{"month": "2026-10", "status": "written"}, {"month": "2026-11", "status": "written"}],
    "merge": {"chunks_read": 431, "regions": {
        "arabian_sea": {"as_of": "2026-11-09", "status": "heatwave", "events": 81,
                        "missing_days": 0, "interpolated_days": 0}}},
}


def test_daily_refresh_output_is_understood():
    d = desc(results=REFRESH_OUTPUT, seconds=95)
    d["input"] = "{}"                                   # the schedule starts it with no input
    info = se.summarize(d)
    assert (info["written"], info["failed"], info["months_requested"]) == (2, 0, 2)
    text = se.format_report(info)
    assert "read 431 monthly files" in text and "arabian_sea: heatwave as of 2026-11-09" in text
