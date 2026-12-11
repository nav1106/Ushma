"""
plan_handler.py
---------------
First step of the daily refresh. Looks at which monthly files already exist in S3
and decides which months the refresh must process:

  1. MISSING months: any month from DATA_START up to now with no file. This is how
     a gap fills itself, whether it is one day or several months of downtime.
  2. The RECENT window: the newest month already stored, the lookback month(s)
     before it, and the current month. They are recomputed every time because their
     newest days are preliminary and NOAA replaces them with final values about two
     weeks later.

Output (read by the Step Functions Map state):
    {"items": [{"month": "2026-10", "force": true}, ...], "max_concurrency": 5, ...}

Environment variable: BUCKET_NAME
Optional event overrides: {"lookback_months": 1, "max_concurrency": 5, "data_start": "1991-01"}
"""

import datetime as dt
import os
import re

import boto3

CHUNK_PREFIX = "processed/daily_chunks/"
KEY = re.compile(r"^processed/daily_chunks/(\d{4}-(?:0[1-9]|1[0-2]))\.csv$")
DATA_START = "1991-01"
DEFAULT_LOOKBACK = 1
DEFAULT_CONCURRENCY = 5       # your account allows 10 concurrent Lambdas; leave room for the others
MAX_CONCURRENCY = 40          # Step Functions limit for an Inline Map


def _fmt(year: int, month: int) -> str:
    return f"{year:04d}-{month:02d}"


def _parse(month: str):
    year, mon = month.split("-")
    return int(year), int(mon)


def months_between(start: str, end: str) -> list[str]:
    (y, m), stop = _parse(start), _parse(end)
    out = []
    while (y, m) <= stop:
        out.append(_fmt(y, m))
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def shift(month: str, delta: int) -> str:
    y, m = _parse(month)
    index = y * 12 + (m - 1) + delta
    return _fmt(index // 12, index % 12 + 1)


def plan_months(existing, today: dt.date, lookback_months: int = DEFAULT_LOOKBACK,
                max_concurrency: int = DEFAULT_CONCURRENCY, data_start: str = DATA_START) -> dict:
    if lookback_months < 0:
        raise ValueError("lookback_months must be 0 or more")
    if not 1 <= max_concurrency <= MAX_CONCURRENCY:
        raise ValueError(f"max_concurrency must be between 1 and {MAX_CONCURRENCY}")

    current = _fmt(today.year, today.month)
    have = {m for m in existing if data_start <= m <= current}
    missing = [m for m in months_between(data_start, current) if m not in have]

    latest = max(have) if have else None
    window_start = shift(latest if latest else current, -lookback_months)
    window = months_between(max(window_start, data_start), current)

    months = sorted(set(missing) | set(window))
    return {
        "items": [{"month": m, "force": True} for m in months],
        "max_concurrency": max_concurrency,
        "latest_existing": latest,
        "missing_months": len(missing),
        "count": len(months),
    }


def list_chunk_months(s3, bucket: str) -> list[str]:
    months = []
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=CHUNK_PREFIX):
        for obj in page.get("Contents", []):
            m = KEY.match(obj["Key"])
            if m:
                months.append(m.group(1))
    return sorted(months)


def handler(event, context):
    event = event or {}
    bucket = os.environ["BUCKET_NAME"]
    existing = list_chunk_months(boto3.client("s3"), bucket)
    today = dt.datetime.now(dt.timezone.utc).date()
    plan = plan_months(
        existing, today,
        lookback_months=int(event.get("lookback_months", DEFAULT_LOOKBACK)),
        max_concurrency=int(event.get("max_concurrency", DEFAULT_CONCURRENCY)),
        data_start=event.get("data_start", DATA_START),
    )
    print({k: v for k, v in plan.items() if k != "items"})
    return plan
