"""
merge_handler.py
----------------
Lambda entry point for the merge-and-detect service.

Reads every monthly file the month-processing Lambda wrote:
    processed/daily_chunks/YYYY-MM.csv      (date, region, sst, anom, was_preliminary)
and for each region writes:
    processed/daily/{region}.csv            every day, with climatology, threshold, flags
    processed/{region}_weekly.csv           weekly table (what training reads)
    processed/thresholds/{region}.csv       climatology and threshold per calendar day
    results/heatwave/{region}.json          current status and events (served by the API)

It recomputes everything from the chunks on each run (the data is a few MB),
so there is no state to keep in sync: the outputs always match the chunks.

Environment variable: BUCKET_NAME
Event: ignored (this is safe to trigger from a schedule or Step Functions).
"""

import io
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor

import boto3
import pandas as pd

sys.path.insert(0, os.path.dirname(__file__))
from detection import process_region

CHUNK_PREFIX = "processed/daily_chunks/"
COLUMNS = ["date", "region", "sst", "anom", "was_preliminary"]


def list_chunk_keys(s3, bucket: str) -> list[str]:
    keys = []
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=CHUNK_PREFIX):
        keys.extend(o["Key"] for o in page.get("Contents", []))
    return sorted(k for k in keys if k.endswith(".csv"))


def read_chunk(s3, bucket: str, key: str) -> pd.DataFrame:
    body = s3.get_object(Bucket=bucket, Key=key)["Body"].read()
    df = pd.read_csv(io.BytesIO(body))
    if "was_preliminary" not in df.columns:
        df["was_preliminary"] = 0
    return df[COLUMNS]


def put(s3, bucket: str, key: str, text: str, content_type: str) -> None:
    s3.put_object(Bucket=bucket, Key=key, Body=text.encode("utf-8"), ContentType=content_type)


def csv_text(df: pd.DataFrame) -> str:
    return df.to_csv(index=False, float_format="%.4f", date_format="%Y-%m-%d")


def handler(event, context):
    bucket = os.environ["BUCKET_NAME"]
    s3 = boto3.client("s3")

    keys = list_chunk_keys(s3, bucket)
    if not keys:
        raise RuntimeError(f"No monthly files found under s3://{bucket}/{CHUNK_PREFIX}")

    with ThreadPoolExecutor(max_workers=8) as pool:
        frames = list(pool.map(lambda k: read_chunk(s3, bucket, k), keys))
    data = pd.concat(frames, ignore_index=True)
    data["date"] = pd.to_datetime(data["date"])
    data = data.drop_duplicates(["date", "region"], keep="last")

    summary = {"chunks_read": len(keys), "rows": int(len(data)), "regions": {}}
    for region in sorted(data["region"].unique()):
        part = data[data["region"] == region][["date", "sst", "anom", "was_preliminary"]]
        daily, weekly, thresholds, artifact = process_region(part)
        artifact["region"] = region

        put(s3, bucket, f"processed/daily/{region}.csv", csv_text(daily), "text/csv")
        put(s3, bucket, f"processed/{region}_weekly.csv", csv_text(weekly), "text/csv")
        put(s3, bucket, f"processed/thresholds/{region}.csv", csv_text(thresholds), "text/csv")
        put(s3, bucket, f"results/heatwave/{region}.json",
            json.dumps(artifact, allow_nan=False), "application/json")

        summary["regions"][region] = {
            "as_of": artifact["as_of"],
            "status": artifact["current"]["status"],
            "events": len(artifact["events"]),
            "missing_days": artifact["data_quality"]["missing_days"],
            "interpolated_days": artifact["data_quality"]["interpolated_days"],
        }

    print(json.dumps(summary))
    return summary
