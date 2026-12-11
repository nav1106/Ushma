"""
range_handler.py
----------------
Lambda entry point that processes ONE CALENDAR MONTH of OISST data and
writes the result to S3 as a small CSV:

    s3://BUCKET_NAME/processed/daily_chunks/YYYY-MM.csv
    columns: date, region, sst, anom, was_preliminary

For every day in the month it downloads the file, masks and subsets it, and
averages it per region (ingest.py and spatial.py, unchanged).

Event:
    {"month": "1991-03"}                 normal use
    {"month": "2026-10", "force": true}  recompute even if the file exists
                                         (recent months: preliminary days later become final)

Environment variable: BUCKET_NAME

WHAT COUNTS AS A PROBLEM
A chunk that exists is treated as "done" and skipped, so a half-empty chunk must
never be written silently. Two different situations are told apart:

  * Days at the END of the range that NOAA has not published yet. This is normal
    (the newest few days often lag). Up to MAX_TRAILING_DAYS of them are accepted
    and the chunk simply stops at the last published day; the next refresh fills
    them in. More than that means NOAA has stopped publishing: an error.
  * Days missing INSIDE the range (before the last published day). More than 20%
    of them means something systemic (permissions, network): an error.

If the Lambda runs out of time, or no day at all could be read for a month that is
older than MAX_TRAILING_DAYS, it raises instead of writing. Errors reach Step
Functions as failures, so they are visible instead of silent gaps.
"""

import os
import sys

import boto3
import pandas as pd
from botocore.exceptions import ClientError

sys.path.insert(0, os.path.dirname(__file__))
from ingest import download_day, subset_and_clean, make_anonymous_s3_client
from spatial import regional_daily_means

LAG_DAYS = 3                  # never ask for the very newest days
SAFETY_MS = 30_000            # stop if less than this much Lambda time remains
MAX_MISSING_FRACTION = 0.20   # of the days inside the range
MAX_TRAILING_DAYS = 7         # unpublished days tolerated at the end of the range
TMP_DIR = "/tmp"


def _today() -> pd.Timestamp:
    return pd.Timestamp.now("UTC").tz_localize(None).normalize()


def _month_bounds(month: str):
    start = pd.Timestamp(f"{month}-01")
    end = start + pd.offsets.MonthEnd(0)
    return start, end


def _key_exists(s3, bucket: str, key: str) -> bool:
    """True/False for present/absent. Any other error (e.g. a permissions
    problem) is raised rather than guessed at -- note that without the
    s3:ListBucket permission, S3 answers 'forbidden' instead of 'not found'
    for a missing key, so a wrong IAM policy shows up here as a loud error."""
    try:
        s3.head_object(Bucket=bucket, Key=key)
        return True
    except ClientError as e:
        if e.response["Error"]["Code"] in ("404", "NoSuchKey", "NotFound"):
            return False
        raise


def handler(event, context):
    month = event["month"]
    force = bool(event.get("force", False))
    bucket = os.environ["BUCKET_NAME"]
    key = f"processed/daily_chunks/{month}.csv"

    own_s3 = boto3.client("s3")

    if not force and _key_exists(own_s3, bucket, key):
        return {"month": month, "status": "skipped_already_done", "key": key}

    start, end = _month_bounds(month)
    end = min(end, _today() - pd.Timedelta(days=LAG_DAYS))
    if end < start:
        return {"month": month, "status": "skipped_in_future"}

    all_days = pd.date_range(start, end, freq="D")
    anon_s3 = make_anonymous_s3_client()
    rows, ok_days, missing_days = [], [], []

    for date in all_days:
        if context is not None and context.get_remaining_time_in_millis() < SAFETY_MS:
            raise RuntimeError(
                f"{month}: ran out of Lambda time after {len(ok_days)} days; nothing written."
            )
        try:
            path, was_prelim = download_day(date, anon_s3, TMP_DIR)
            ds = subset_and_clean(path)
            day_rows = regional_daily_means(ds, date)
            ds.close()
            os.remove(path)
            for r in day_rows:
                r["was_preliminary"] = int(was_prelim)
            rows.extend(day_rows)
            ok_days.append(date)
        except Exception as e:
            print(f"SKIPPING {date:%Y-%m-%d}: {e}")
            missing_days.append(date)

    if not ok_days:
        if len(all_days) <= MAX_TRAILING_DAYS:
            # e.g. the 4th of the month: nothing published for this month yet
            return {"month": month, "status": "no_data_yet", "days_requested": len(all_days)}
        raise RuntimeError(f"{month}: none of {len(all_days)} days could be read; nothing written.")

    last_ok = ok_days[-1]
    trailing = [d for d in missing_days if d > last_ok]
    interior = [d for d in missing_days if d < last_ok]

    if len(trailing) > MAX_TRAILING_DAYS:
        raise RuntimeError(
            f"{month}: NOAA data stops at {last_ok:%Y-%m-%d}; the {len(trailing)} days after it "
            f"(up to {end:%Y-%m-%d}) are missing, more than the {MAX_TRAILING_DAYS} tolerated. "
            f"Nothing written."
        )
    span = (last_ok - start).days + 1
    if len(interior) / span > MAX_MISSING_FRACTION:
        raise RuntimeError(
            f"{month}: {len(interior)} of {span} days before {last_ok:%Y-%m-%d} failed; nothing written."
        )

    local_csv = os.path.join(TMP_DIR, f"{month}.csv")
    pd.DataFrame(rows).to_csv(local_csv, index=False)
    own_s3.upload_file(local_csv, bucket, key)
    os.remove(local_csv)

    result = {
        "month": month,
        "status": "written",
        "key": key,
        "days_ok": len(ok_days),
        "last_day": last_ok.strftime("%Y-%m-%d"),
        "days_missing": len(interior),
        "trailing_missing_days": len(trailing),
        "missing_dates": [d.strftime("%Y-%m-%d") for d in interior][:10],
        "preliminary_days": sum(r["was_preliminary"] for r in rows) // 3,
    }
    print(result)
    return result
